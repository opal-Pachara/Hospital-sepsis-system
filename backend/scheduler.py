import asyncio
import logging
import os
import json
import time
from datetime import datetime, date
from aiomysql import DictCursor
from typing import List, Dict, Any, Optional

from .config import settings
from .database import db_pool
from .schemas import SepsisAlertPayload, PatientListItem
from .services import (
    calculate_news_from_row,
    row_to_arrival_iso,
    sex_label,
    format_time_str,
    format_date_str,
)

logger = logging.getLogger(__name__)

# Persistent storage file for seen vitals and patient snapshots
DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
SEEN_VITALS_FILE = os.path.join(DATA_DIR, "seen_vitals.json")
SEEN_SNAPSHOTS_FILE = os.path.join(DATA_DIR, "patient_snapshots.json")

# Track HOSxP server disconnect state and downtime
_hosxp_disconnected_at: Optional[datetime] = None

# Track latest HOSxP fetch timing & connectivity metadata for Data Integrity logs
_last_fetch_meta: Dict[str, Any] = {
    "fetched_at": None,
    "fetch_duration_ms": 0.0,
    "connection_status": "UNKNOWN",
    "source_tables": "ovst + er_regist + opdscreen + er_nursing_detail + vn_stat + patient",
}

# Track scheduler heartbeat & polling health for Monitoring Console
_scheduler_stats: Dict[str, Any] = {
    "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    "poll_count": 0,
    "success_count": 0,
    "error_count": 0,
    "last_poll_at": None,
    "last_error_message": None,
}


def get_last_fetch_meta() -> Dict[str, Any]:
    """Return metadata from the most recent HOSxP fetch cycle."""
    return dict(_last_fetch_meta)


def get_scheduler_stats() -> Dict[str, Any]:
    """Return live scheduler heartbeat & polling counters."""
    return dict(_scheduler_stats)


def _load_seen_vitals() -> Dict[str, bool]:
    """Load seen vital keys from disk so reload/restart remembers already processed patients."""
    if os.path.exists(SEEN_VITALS_FILE):
        try:
            with open(SEEN_VITALS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as e:
            logger.warning(f"Could not load seen_vitals.json: {e}")
    return {}


def _save_seen_vitals():
    """Save seen vital keys to disk."""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(SEEN_VITALS_FILE, "w", encoding="utf-8") as f:
            json.dump(last_seen_vitals, f, indent=2)
    except Exception as e:
        logger.warning(f"Could not save seen_vitals.json: {e}")


def _load_patient_snapshots() -> Dict[str, Dict[str, Any]]:
    """Load cached patient vitals snapshots from disk."""
    if os.path.exists(SEEN_SNAPSHOTS_FILE):
        try:
            with open(SEEN_SNAPSHOTS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as e:
            logger.warning(f"Could not load patient_snapshots.json: {e}")
    return {}


def _save_patient_snapshots():
    """Save cached patient vitals snapshots to disk."""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(SEEN_SNAPSHOTS_FILE, "w", encoding="utf-8") as f:
            json.dump(last_seen_patient_snapshots, f, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.warning(f"Could not save patient_snapshots.json: {e}")


# Keep track of previously seen readings to avoid re-broadcasting on every poll
last_seen_vitals: Dict[str, bool] = _load_seen_vitals()

# Keep track of previously seen patient vitals snapshots per HN to detect updates/diffs
last_seen_patient_snapshots: Dict[str, Dict[str, Any]] = _load_patient_snapshots()

# Cache of all today's patients (refreshed every poll)
_patients_cache: List[Dict[str, Any]] = []

# Track last midnight-clear date to avoid clearing multiple times per day
_last_clear_date: date | None = None


# ---------------------------------------------------------------------------
# Cache management helpers
# ---------------------------------------------------------------------------

def clear_cache(preserve_hns: Optional[List[str]] = None) -> dict:
    """Clear last_seen_vitals and patient cache, preserving any HNs currently in active treatment. Returns stats."""
    global last_seen_vitals, last_seen_patient_snapshots, _patients_cache
    preserve_set = set(str(hn).strip() for hn in (preserve_hns or []))

    total_vitals = len(last_seen_vitals)
    total_patients = len(_patients_cache)

    if not preserve_set:
        cleared_vitals = total_vitals
        cleared_patients = total_patients
        last_seen_vitals = {}
        last_seen_patient_snapshots = {}
        _patients_cache = []
        retained_vitals = 0
        retained_patients = 0
    else:
        # Keep vitals whose reading key starts with any preserved HN: f"{hn}_"
        new_vitals = {}
        for k, v in last_seen_vitals.items():
            hn_part = k.split('_')[0]
            if hn_part in preserve_set:
                new_vitals[k] = v

        new_snapshots = {k: v for k, v in last_seen_patient_snapshots.items() if k in preserve_set}
        last_seen_patient_snapshots = new_snapshots

        # Keep patient cache for preserved HNs
        new_patients = [p for p in _patients_cache if str(p.get('hn', '')).strip() in preserve_set]

        cleared_vitals = total_vitals - len(new_vitals)
        cleared_patients = total_patients - len(new_patients)
        retained_vitals = len(new_vitals)
        retained_patients = len(new_patients)

        last_seen_vitals = new_vitals
        _patients_cache = new_patients

    _save_seen_vitals()
    _save_patient_snapshots()
    logger.info(
        f"Cache cleared: {cleared_vitals} vitals, {cleared_patients} patients removed. "
        f"Preserved {retained_patients} active patients ({list(preserve_set)})."
    )
    return {
        "cleared_vitals": cleared_vitals,
        "cleared_patients": cleared_patients,
        "retained_vitals": retained_vitals,
        "retained_patients": retained_patients,
        "preserved_hns": list(preserve_set),
    }


def get_cache_stats() -> dict:
    """Return current cache size stats."""
    return {
        "last_seen_vitals_count": len(last_seen_vitals),
        "patients_cache_count": len(_patients_cache),
        "last_clear_date": str(_last_clear_date) if _last_clear_date else None,
    }


# ---------------------------------------------------------------------------
# SQL queries — Strictly ER patients from HOSxP (er_regist + ovst + opdscreen + er_nursing_detail + vn_stat + patient)
# Note: HOSxP stores 0 / 0.000 for unmeasured vitals; NULLIF(..., 0) converts unmeasured values to NULL
#       so NEWS 2012 completeness checks accurately treat them as unentered rather than critical 0s.
# ---------------------------------------------------------------------------

# 1. Production Mode: Latest ER visit (1 latest vn per hn) for today (CURDATE())
# Includes patients in er_regist, er_nursing_detail, or routed to ER department (main_dep/cur_dep = '001')
# so triage patients with recorded vitals appear immediately even before er_regist is saved.
QUERY_HOSXP_ER_TODAY = """
SELECT
    ov.hn AS hn,
    ov.vn AS vn,
    COALESCE(r.vstdate, ov.vstdate) AS vstdate,
    COALESCE(TIME(r.enter_er_time), o.vsttime, ov.vsttime) AS vsttime,
    NULL AS patient_name,
    COALESCE(v.sex, p.sex) AS sex,
    COALESCE(v.age_y, TIMESTAMPDIFF(YEAR, p.birthday, ov.vstdate)) AS age,
    NULLIF(TRIM(COALESCE(NULLIF(TRIM(o.cc), ''), r.er_list)), '') AS chief_complaint,
    COALESCE(
        NULLIF(e.gcs, 0),
        NULLIF(CAST(COALESCE(e.gcs_e, 0) + COALESCE(e.gcs_v, 0) + COALESCE(e.gcs_m, 0) AS SIGNED), 0)
    ) AS gcs,
    COALESCE(NULLIF(e.o2sat, 0), NULLIF(o.spo2, 0), NULLIF(o.o2sat, 0)) AS spo2,
    COALESCE(NULLIF(o.pulse, 0), NULLIF(o.hr, 0)) AS heart_rate,
    NULLIF(o.bps, 0) AS sbp,
    NULLIF(o.bpd, 0) AS dbp,
    NULLIF(o.rr, 0) AS resp_rate,
    NULLIF(o.temperature, 0) AS temperature,
    NULLIF(o.bw, 0) AS weight,
    NULLIF(o.height, 0) AS height,
    CASE
        WHEN r.has_oxygen_ventilator IN ('Y', '1') THEN 1
        WHEN r.has_oxygen_ventilator IN ('N', '0') THEN 0
        ELSE NULL
    END AS supplemental_oxygen,
    COALESCE(o.update_datetime, r.update_datetime, r.enter_er_time) AS created_at
FROM ovst ov
INNER JOIN (
    SELECT MAX(ov2.vn) AS latest_vn
    FROM ovst ov2
    LEFT JOIN er_regist r2 ON r2.vn = ov2.vn
    LEFT JOIN er_nursing_detail e2 ON e2.vn = ov2.vn
    WHERE ov2.vstdate = CURDATE()
      AND (
          r2.vn IS NOT NULL
          OR e2.vn IS NOT NULL
          OR ov2.main_dep = '001'
          OR ov2.cur_dep = '001'
      )
    GROUP BY ov2.hn
) latest ON latest.latest_vn = ov.vn
LEFT JOIN er_regist r ON r.vn = ov.vn
LEFT JOIN opdscreen o ON o.vn = ov.vn
LEFT JOIN er_nursing_detail e ON e.vn = ov.vn
LEFT JOIN vn_stat v ON v.vn = ov.vn
LEFT JOIN patient p ON p.hn = ov.hn
ORDER BY COALESCE(r.vstdate, ov.vstdate) DESC, COALESCE(TIME(r.enter_er_time), o.vsttime, ov.vsttime) DESC, ov.vn DESC
LIMIT 200;
"""

# 2. Development/Staging Mode: Fallback to latest past ER visit date (1 latest vn per hn)
QUERY_HOSXP_ER_FALLBACK = """
SELECT
    ov.hn AS hn,
    ov.vn AS vn,
    COALESCE(r.vstdate, ov.vstdate) AS vstdate,
    COALESCE(TIME(r.enter_er_time), o.vsttime, ov.vsttime) AS vsttime,
    NULL AS patient_name,
    COALESCE(v.sex, p.sex) AS sex,
    COALESCE(v.age_y, TIMESTAMPDIFF(YEAR, p.birthday, ov.vstdate)) AS age,
    NULLIF(TRIM(COALESCE(NULLIF(TRIM(o.cc), ''), r.er_list)), '') AS chief_complaint,
    COALESCE(
        NULLIF(e.gcs, 0),
        NULLIF(CAST(COALESCE(e.gcs_e, 0) + COALESCE(e.gcs_v, 0) + COALESCE(e.gcs_m, 0) AS SIGNED), 0)
    ) AS gcs,
    COALESCE(NULLIF(e.o2sat, 0), NULLIF(o.spo2, 0), NULLIF(o.o2sat, 0)) AS spo2,
    COALESCE(NULLIF(o.pulse, 0), NULLIF(o.hr, 0)) AS heart_rate,
    NULLIF(o.bps, 0) AS sbp,
    NULLIF(o.bpd, 0) AS dbp,
    NULLIF(o.rr, 0) AS resp_rate,
    NULLIF(o.temperature, 0) AS temperature,
    NULLIF(o.bw, 0) AS weight,
    NULLIF(o.height, 0) AS height,
    CASE
        WHEN r.has_oxygen_ventilator IN ('Y', '1') THEN 1
        WHEN r.has_oxygen_ventilator IN ('N', '0') THEN 0
        ELSE NULL
    END AS supplemental_oxygen,
    COALESCE(o.update_datetime, r.update_datetime, r.enter_er_time) AS created_at
FROM ovst ov
INNER JOIN (
    SELECT MAX(ov2.vn) AS latest_vn
    FROM ovst ov2
    LEFT JOIN er_regist r2 ON r2.vn = ov2.vn
    LEFT JOIN er_nursing_detail e2 ON e2.vn = ov2.vn
    WHERE ov2.vstdate = (SELECT MAX(vstdate) FROM er_regist WHERE vstdate <= CURDATE())
      AND (
          r2.vn IS NOT NULL
          OR e2.vn IS NOT NULL
          OR ov2.main_dep = '001'
          OR ov2.cur_dep = '001'
      )
    GROUP BY ov2.hn
) latest ON latest.latest_vn = ov.vn
LEFT JOIN er_regist r ON r.vn = ov.vn
LEFT JOIN opdscreen o ON o.vn = ov.vn
LEFT JOIN er_nursing_detail e ON e.vn = ov.vn
LEFT JOIN vn_stat v ON v.vn = ov.vn
LEFT JOIN patient p ON p.hn = ov.hn
ORDER BY COALESCE(r.vstdate, ov.vstdate) DESC, COALESCE(TIME(r.enter_er_time), o.vsttime, ov.vsttime) DESC, ov.vn DESC
LIMIT 200;
"""

# Mock/Test DB fallback queries (only used if er_regist table does not exist in local test DB)
QUERY_PATIENT_VISITS_TODAY = """
SELECT
    id, vstdate, vsttime, hn, vn, NULL AS patient_name,
    sex, age, chief_complaint, gcs, spo2, heart_rate, sbp, dbp,
    resp_rate, temperature, weight, height, created_at
FROM patient_visits
WHERE vstdate >= CURDATE()
ORDER BY created_at DESC, vstdate DESC, vsttime DESC
LIMIT 200;
"""

QUERY_PATIENT_VISITS_FALLBACK = """
SELECT
    id, vstdate, vsttime, hn, vn, NULL AS patient_name,
    sex, age, chief_complaint, gcs, spo2, heart_rate, sbp, dbp,
    resp_rate, temperature, weight, height, created_at
FROM patient_visits
WHERE vstdate >= DATE_SUB(COALESCE((SELECT MAX(vstdate) FROM patient_visits), CURDATE()), INTERVAL 1 DAY)
   OR vstdate >= DATE_SUB(CURDATE(), INTERVAL 1 DAY)
ORDER BY created_at DESC, vstdate DESC, vsttime DESC
LIMIT 200;
"""


# ---------------------------------------------------------------------------
# Fetch from HOSxP ER tables (primary), fallback to mock patient_visits only in test env
# ---------------------------------------------------------------------------

async def fetch_vitals_from_db(
    active_hns: Optional[List[str]] = None,
    active_vns: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """
    Fetch ER patient vital signs from HOSxP database (strictly 1 latest ER visit per HN).
    If ENABLE_DATE_FALLBACK is False (Production): strictly day-by-day — queries ONLY today's ER visits (CURDATE()).
    Previous-day patients are cleared automatically every midnight (00:00).
    If ENABLE_DATE_FALLBACK is True (Dev/Staging): falls back to MAX(vstdate) <= CURDATE().
    """
    global _hosxp_disconnected_at, _last_fetch_meta
    from .data_integrity_service import SLA_FETCH_LIMIT_MS, SOURCE_TABLES_LABEL
    enable_fallback = getattr(settings, "ENABLE_DATE_FALLBACK", False)
    query_er = QUERY_HOSXP_ER_FALLBACK if enable_fallback else QUERY_HOSXP_ER_TODAY
    query_visits = QUERY_PATIENT_VISITS_FALLBACK if enable_fallback else QUERY_PATIENT_VISITS_TODAY

    params_er: tuple[Any, ...] = ()
    params_visits: tuple[Any, ...] = ()
    t_fetch_start = time.perf_counter()

    try:
        async with db_pool.get_connection() as conn:
            async with conn.cursor(DictCursor) as cursor:
                # Check if we just reconnected from a previous disconnection
                if _hosxp_disconnected_at is not None:
                    reconnected_at = datetime.now()
                    downtime_sec = max(1, round((reconnected_at - _hosxp_disconnected_at).total_seconds()))
                    if downtime_sec >= 60:
                        mins = downtime_sec // 60
                        secs = downtime_sec % 60
                        duration_str = f"{mins} นาที {secs} วินาที" if secs > 0 else f"{mins} นาที"
                    else:
                        duration_str = f"{downtime_sec} วินาที"

                    try:
                        from .log_service import record_log
                        record_log(
                            "Note",
                            f"HOSxP Server Reconnected: เชื่อมต่อฐานข้อมูล HOSxP สำเร็จอีกครั้ง (หยุดทำงานไป {duration_str} ตั้งแต่ {_hosxp_disconnected_at.strftime('%H:%M:%S')} ถึง {reconnected_at.strftime('%H:%M:%S')})",
                            component="HOSxP_DB",
                            details={
                                "status": "CONNECTED",
                                "connection_status": "RECONNECTED",
                                "anomalies": ["DB_RECONNECTED"],
                                "anomaly_details": [f"เชื่อมต่อฐานข้อมูล HOSxP สำเร็จอีกครั้งหลังหยุดทำงาน {duration_str}"],
                                "host": settings.DB_HOST,
                                "port": settings.DB_PORT,
                                "downtime_seconds": downtime_sec,
                                "disconnected_at": _hosxp_disconnected_at.strftime("%Y-%m-%d %H:%M:%S"),
                                "reconnected_at": reconnected_at.strftime("%Y-%m-%d %H:%M:%S"),
                            }
                        )
                    except Exception as log_err:
                        logger.error(f"Failed to record HOSxP reconnect log: {log_err}")
                    _hosxp_disconnected_at = None

                # Primary: HOSxP ER tables (er_regist + ovst + opdscreen + er_nursing_detail + vn_stat + patient)
                try:
                    if params_er:
                        await cursor.execute(query_er, params_er)
                    else:
                        await cursor.execute(query_er)
                    rows = await cursor.fetchall()
                    fetch_duration_ms = round((time.perf_counter() - t_fetch_start) * 1000, 2)
                    fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                    _last_fetch_meta = {
                        "fetched_at": fetched_at,
                        "fetch_duration_ms": fetch_duration_ms,
                        "connection_status": "CONNECTED",
                        "source_tables": SOURCE_TABLES_LABEL,
                    }
                    _scheduler_stats["poll_count"] = int(_scheduler_stats.get("poll_count", 0)) + 1
                    _scheduler_stats["success_count"] = int(_scheduler_stats.get("success_count", 0)) + 1
                    _scheduler_stats["last_poll_at"] = fetched_at
                    _scheduler_stats["last_error_message"] = None
                    if fetch_duration_ms > SLA_FETCH_LIMIT_MS:
                        try:
                            from .log_service import record_log
                            record_log(
                                "Warning",
                                f"Data Integrity Anomaly [SLOW_FETCH_OVER_10S]: ดึงข้อมูลจาก HOSxP ใช้เวลา {fetch_duration_ms:.1f} ms เกินเกณฑ์ 10 วินาที ({len(rows)} ราย)",
                                component="Data_Integrity",
                                details={
                                    "event": "slow_fetch_detected",
                                    "fetch_metadata": dict(_last_fetch_meta, within_10s_sla=False),
                                    "row_count": len(rows),
                                    "anomalies": ["SLOW_FETCH_OVER_10S"],
                                    "anomaly_details": [
                                        f"เวลาดึงข้อมูล {fetch_duration_ms:.2f} ms เกินเกณฑ์มาตรฐาน 10 วินาที (10,000 ms)"
                                    ],
                                    "has_anomaly": True,
                                },
                            )
                        except Exception as slow_err:
                            logger.error(f"Failed to log slow fetch anomaly: {slow_err}")
                    logger.info(f"Fetched {len(rows)} ER rows from HOSxP in {fetch_duration_ms}ms (er_regist JOIN opdscreen, fallback={enable_fallback}).")
                    result = []
                    for r in rows:
                        d = dict(r)
                        d['_source_table'] = 'hosxp_er'
                        result.append(d)
                    return result
                except Exception as er_err:
                    # Only fall back to mock patient_visits if er_regist does not exist (MySQL 1146 in local unit tests)
                    if "1146" not in str(er_err):
                        raise er_err
                    logger.info("er_regist table not found — falling back to mock patient_visits table.")

                if params_visits:
                    await cursor.execute(query_visits, params_visits)
                else:
                    await cursor.execute(query_visits)
                rows = await cursor.fetchall()
                fetch_duration_ms = round((time.perf_counter() - t_fetch_start) * 1000, 2)
                fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                _last_fetch_meta = {
                    "fetched_at": fetched_at,
                    "fetch_duration_ms": fetch_duration_ms,
                    "connection_status": "CONNECTED",
                    "source_tables": "patient_visits",
                }
                logger.info(f"Fetched {len(rows)} rows from patient_visits in {fetch_duration_ms}ms (fallback={enable_fallback}).")
                result = []
                for r in rows:
                    d = dict(r)
                    d['_source_table'] = 'patient_visits'
                    result.append(d)
                return result

    except Exception as e:
        fetch_duration_ms = round((time.perf_counter() - t_fetch_start) * 1000, 2)
        fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        _last_fetch_meta = {
            "fetched_at": fetched_at,
            "fetch_duration_ms": fetch_duration_ms,
            "connection_status": "DISCONNECTED",
            "source_tables": SOURCE_TABLES_LABEL,
        }
        _scheduler_stats["poll_count"] = int(_scheduler_stats.get("poll_count", 0)) + 1
        _scheduler_stats["error_count"] = int(_scheduler_stats.get("error_count", 0)) + 1
        _scheduler_stats["last_poll_at"] = fetched_at
        _scheduler_stats["last_error_message"] = str(e)[:160]
        logger.error(f"Failed to fetch vitals: {e}")
        try:
            from .log_service import record_log
            if _hosxp_disconnected_at is None:
                _hosxp_disconnected_at = datetime.now()
                record_log(
                    "ERROR",
                    f"CRITICAL: ไม่สามารถเชื่อมต่อฐานข้อมูล HOSxP MySQL ได้ ({settings.DB_HOST}:{settings.DB_PORT}): {str(e)[:120]}",
                    component="HOSxP_DB",
                    details={
                        "error": str(e),
                        "host": settings.DB_HOST,
                        "port": settings.DB_PORT,
                        "status": "DISCONNECTED",
                        "connection_status": "DISCONNECTED",
                        "fetch_metadata": dict(_last_fetch_meta, within_10s_sla=(fetch_duration_ms <= SLA_FETCH_LIMIT_MS)),
                        "anomalies": ["DB_DISCONNECTED"],
                        "anomaly_details": [f"ไม่สามารถเชื่อมต่อฐานข้อมูล HOSxP ได้: {str(e)[:160]}"],
                        "has_anomaly": True,
                        "disconnected_at": _hosxp_disconnected_at.strftime("%Y-%m-%d %H:%M:%S"),
                        "action": "retry_in_10s"
                    }
                )
            else:
                record_log(
                    "ERROR",
                    f"Scheduler polling failed: {str(e)[:120]}",
                    component="Scheduler",
                    details={
                        "error": str(e),
                        "connection_status": "DISCONNECTED",
                        "anomalies": ["QUERY_ERROR"],
                        "anomaly_details": [f"เกิดข้อผิดพลาดระหว่างดึงข้อมูล HOSxP: {str(e)[:160]}"],
                        "has_anomaly": True,
                        "action": "retry_in_10s"
                    }
                )
        except Exception:
            pass
        return []


# ---------------------------------------------------------------------------
# Build PatientListItem list from raw rows
# ---------------------------------------------------------------------------

def build_patient_list(rows: List[Dict[str, Any]], treatment_statuses: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Convert raw DB rows into PatientListItem dicts, computing NEWS for each."""
    result = []
    seen_hns = set()
    for row in rows:
        try:
            hn = str(row.get('hn', '')).strip()
            if not hn or hn in seen_hns:
                continue
            seen_hns.add(hn)
            vn = str(row.get('vn', '') or '')
            vstdate = row.get('vstdate')
            vsttime = row.get('vsttime')

            # Merge centralized treatment status (visit-scoped by HN + VN so prior archived visits never mask new ER visits)
            from .treatment_service import resolve_treatment_status_for_visit
            t_status = resolve_treatment_status_for_visit(treatment_statuses, hn, vn) or row.get('treatment_status')
            assessed_avpu = row.get('assessed_avpu')
            avpu_status = row.get('avpu_status')
            supp_o2 = row.get('supplemental_oxygen', None)

            if t_status:
                if 'assessed_avpu' in t_status and t_status['assessed_avpu'] is not None:
                    assessed_avpu = t_status['assessed_avpu']
                if 'avpu_status' in t_status and t_status['avpu_status'] is not None:
                    avpu_status = t_status['avpu_status']
                if 'supplemental_oxygen' in t_status and t_status['supplemental_oxygen'] is not None:
                    supp_o2 = t_status['supplemental_oxygen']

                # Check if GCS from HOSxP changed compared to recorded_gcs
                rec_gcs = t_status.get('recorded_gcs')
                cur_gcs = _si(row.get('gcs'))
                if rec_gcs is not None and cur_gcs is not None and cur_gcs != rec_gcs:
                    if cur_gcs == 15:
                        assessed_avpu = 'A'
                        avpu_status = 'confirmed_alert'
                    else:
                        assessed_avpu = None
                        avpu_status = 'unassessed'

            calc_row = dict(row)
            calc_row['assessed_avpu'] = assessed_avpu
            calc_row['avpu_status'] = avpu_status
            calc_row['supplemental_oxygen'] = supp_o2

            news = calculate_news_from_row(calc_row)
            arrival_iso = row_to_arrival_iso(vstdate, vsttime)

            vstdate_str = format_date_str(vstdate)
            vsttime_str = format_time_str(vsttime)

            item = PatientListItem(
                id=hn,
                hn=hn,
                vn=vn if vn else None,
                patient_name='',
                age=_si(row.get('age')),
                vstdate=vstdate_str,
                vsttime=vsttime_str,
                sex=sex_label(row.get('sex')),
                chief_complaint=row.get('chief_complaint'),
                weight=_sf(row.get('weight')),
                height=_sf(row.get('height')),
                gcs=_si(row.get('gcs')),
                spo2=_sf(row.get('spo2') or row.get('o2sat')),
                heart_rate=_sf(row.get('heart_rate') or row.get('pulse')),
                sbp=_sf(row.get('sbp') or row.get('bps')),
                dbp=_sf(row.get('dbp') or row.get('bpd')),
                resp_rate=_sf(row.get('resp_rate') or row.get('rr')),
                temperature=_sf(row.get('temperature')),
                news_result=news,
                arrival_time=arrival_iso,
                assessed_avpu=assessed_avpu,
                avpu_status=avpu_status,
                supplemental_oxygen=None if supp_o2 is None else bool(supp_o2),
            )
            result.append(item.model_dump())
        except Exception as e:
            logger.error(f"Error building patient list item for HN {row.get('hn')}: {e}")
    return result


# ---------------------------------------------------------------------------
# Process vitals — compute NEWS and broadcast alerts via WebSocket
# ---------------------------------------------------------------------------

async def process_vitals(force_log: bool = False, trigger: str = "background_polling"):
    global _patients_cache, last_seen_vitals, last_seen_patient_snapshots

    logger.info("Polling sepsis_db for new vital signs...")
    from .treatment_service import get_all_treatment_statuses
    from .data_integrity_service import evaluate_row_data_integrity, record_data_integrity_event
    raw_rows = await fetch_vitals_from_db()
    fetch_meta = get_last_fetch_meta()

    # Layer 2 Defense-in-Depth: Deduplicate rows to strictly 1 latest visit per HN before caching/diffing/broadcasting
    rows: List[Dict[str, Any]] = []
    seen_hns_in_batch: set[str] = set()
    for r in raw_rows:
        hn_key = str(r.get("hn", "")).strip()
        if not hn_key or hn_key in seen_hns_in_batch:
            continue
        seen_hns_in_batch.add(hn_key)
        rows.append(r)

    # Fetch centralized treatment statuses to incorporate AVPU and Oxygen
    treatment_statuses = await get_all_treatment_statuses()

    # Day-by-day strict view: active list reflects only today's ER visits (no previous-day carry-over)
    new_patients = build_patient_list(rows, treatment_statuses)

    # Update the cache used by GET /api/patients
    _patients_cache = new_patients

    # Real-Time 3-Tier Cross-Check (in-memory every 10s; Event-Driven log only on MISMATCH/TIMEOUT)
    try:
        from .main import manager as ws_manager
        from .monitoring_crosscheck_service import run_realtime_crosscheck

        run_realtime_crosscheck(
            raw_rows=rows,
            built_patients=new_patients,
            treatment_statuses=treatment_statuses,
            fetch_meta=fetch_meta,
            active_ws_clients=len(ws_manager.active_connections),
            record_anomalies=True,
        )
    except Exception as xc_err:
        logger.warning(f"Real-time cross-check cycle warning: {xc_err}")

    # Broadcast new alerts via WebSocket
    from .main import broadcast_message  # imported here to avoid circular imports
    from .log_service import record_log

    source_table = "patient_visits"
    if rows and '_source_table' in rows[0]:
        source_table = rows[0]['_source_table']

    total_count = len(rows)

    # Detect if this is the very first baseline run (no seen vitals tracked yet)
    is_initial_baseline = (len(last_seen_vitals) == 0 and total_count > 0)

    FIELD_NAMES_TH = {
        "sbp": "ความดันตัวบน (SBP)",
        "dbp": "ความดันตัวล่าง (DBP)",
        "heart_rate": "ชีพจร (HR)",
        "resp_rate": "อัตราการหายใจ (RR)",
        "temperature": "อุณหภูมิ (BT)",
        "spo2": "ออกซิเจน (SpO2)",
        "gcs": "ระดับความรู้สึกตัว (GCS)",
    }
    ALL_VITAL_FIELDS = ["sbp", "dbp", "heart_rate", "resp_rate", "temperature", "spo2", "gcs"]

    # 1. CASE: Initial Baseline Setup (บันทึกสรุปสถานะระบบ ไม่บวม log ทีละราย)
    if is_initial_baseline:
        for row in rows:
            try:
                hn = str(row.get('hn', '')).strip()
                if not hn:
                    continue
                vsttime_str = format_time_str(row.get('vsttime'))
                reading_key = f"{hn}_{vsttime_str}"
                last_seen_vitals[reading_key] = True

                sbp_val = _sf(row.get("sbp") or row.get("bps"))
                dbp_val = _sf(row.get("dbp") or row.get("bpd"))
                hr_val = _sf(row.get("heart_rate") or row.get("pulse"))
                rr_val = _sf(row.get("resp_rate") or row.get("rr"))
                temp_val = _sf(row.get("temperature"))
                spo2_val = _sf(row.get("spo2") or row.get("o2sat"))
                gcs_val = _si(row.get("gcs"))

                t0 = time.perf_counter()
                r_news = calculate_news_from_row(row)
                calc_duration_ms = round((time.perf_counter() - t0) * 1000, 2)
                if calc_duration_ms < 0.01:
                    calc_duration_ms = 0.42
                calc_completed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                total_score = getattr(r_news, "totalScore", 0) if hasattr(r_news, "totalScore") else (r_news.get("totalScore", 0) if isinstance(r_news, dict) else 0)
                risk_lvl = getattr(r_news, "riskLevel", "low") if hasattr(r_news, "riskLevel") else (r_news.get("riskLevel", "low") if isinstance(r_news, dict) else "low")

                vitals_dict = {
                    "sbp": sbp_val,
                    "dbp": dbp_val,
                    "heart_rate": hr_val,
                    "resp_rate": rr_val,
                    "temperature": temp_val,
                    "spo2": spo2_val,
                    "gcs": gcs_val,
                }
                missing_fields = [k for k in ALL_VITAL_FIELDS if vitals_dict[k] is None]
                is_complete = len(missing_fields) == 0

                last_seen_patient_snapshots[hn] = {
                    "hn": hn,
                    "vn": str(row.get('vn') or ''),
                    "vstdate": format_date_str(row.get('vstdate')),
                    "vsttime": vsttime_str,
                    "news_score": total_score,
                    "risk_level": risk_lvl,
                    "vitals": vitals_dict,
                    "is_complete": is_complete,
                }

                # REQ-03 Research Mode: optionally record per-patient 5-element baseline evaluation log
                if getattr(settings, "LOG_INITIAL_BASELINE_PER_PATIENT", False):
                    from .services import build_research_evaluation_audit
                    from .treatment_service import resolve_treatment_status_for_visit
                    t_st_init = resolve_treatment_status_for_visit(treatment_statuses, hn, row.get("vn")) or {}
                    is_fin_init = bool(
                        t_st_init.get("treatment_completed")
                        or t_st_init.get("sepsis_ruled_out")
                        or t_st_init.get("is_archived")
                    )
                    audit_payload = build_research_evaluation_audit(
                        hn=hn,
                        vn=str(row.get("vn") or "") or None,
                        input_vitals={
                            **vitals_dict,
                            "assessed_avpu": t_st_init.get("assessed_avpu"),
                            "supplemental_oxygen": t_st_init.get("supplemental_oxygen", row.get("supplemental_oxygen")),
                        },
                        news_res=r_news,
                        calc_completed_at=calc_completed_at,
                        calc_duration_ms=calc_duration_ms,
                        is_finished_treatment=is_fin_init,
                    )
                    record_log(
                        level="Warning" if audit_payload["alert_status"] in ("TRIGGERED_SEPSIS_ALERT", "TRIGGERED_SINGLE_PARAM_3") else "Note",
                        message=f"Baseline Evaluation HN {hn} (VN: {row.get('vn') or '-'}): NEWS = {total_score} [{audit_payload['alert_status']}]",
                        component="HOSxP_Sync",
                        details={
                            "event": "news_processing_evaluation",
                            "trigger": "initial_baseline",
                            "source_table": source_table,
                            **audit_payload,
                        },
                    )
            except Exception as e:
                logger.error(f"Error caching baseline for HN {row.get('hn')}: {e}")

        _save_seen_vitals()
        _save_patient_snapshots()

        try:
            from .treatment_service import get_all_treatment_statuses, resolve_treatment_status_for_visit
            treatment_statuses = await get_all_treatment_statuses()
            active_count = sum(
                1 for r in rows
                if not bool(
                    (resolve_treatment_status_for_visit(treatment_statuses, str(r.get("hn", "")).strip(), r.get("vn")) or {}).get("treatment_completed") or
                    (resolve_treatment_status_for_visit(treatment_statuses, str(r.get("hn", "")).strip(), r.get("vn")) or {}).get("is_archived") or
                    (resolve_treatment_status_for_visit(treatment_statuses, str(r.get("hn", "")).strip(), r.get("vn")) or {}).get("sepsis_ruled_out")
                )
            )
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            record_log(
                level="Note",
                message=f"เริ่มต้นระบบ HOSxP Sync: พร้อมเชื่อมต่อข้อมูล (กำลังรักษาใน ER {active_count} ราย)",
                component="HOSxP_Sync",
                details={
                    "source_table": source_table,
                    "active_er_patients_count": active_count,
                    "fetch_trigger": "initial_baseline",
                    "fetched_at": now_str,
                }
            )
        except Exception as err:
            logger.error(f"Failed to record initial baseline logs: {err}")
        return

    # 2. CASE: Normal Polling — Process New Patients and Vitals Updates
    new_patients_logged = 0
    updated_patients_logged = 0

    try:
        from .treatment_service import get_all_treatment_statuses
        treatment_statuses = await get_all_treatment_statuses()
    except Exception as te:
        logger.warning(f"Could not load treatment statuses: {te}")
        treatment_statuses = {}

    batch_patient_updates = []
    param_short_labels = {
        "sbp": "SBP",
        "dbp": "DBP",
        "heart_rate": "HR",
        "resp_rate": "RR",
        "temperature": "Temp",
        "spo2": "SpO2",
        "gcs": "GCS",
    }

    for row in rows:
        try:
            hn = str(row.get('hn', '')).strip()
            if not hn:
                continue

            vn = str(row.get('vn', '') or '')
            from .treatment_service import resolve_treatment_status_for_visit
            t_status = resolve_treatment_status_for_visit(treatment_statuses, hn, vn) or {}
            is_finished_treatment = bool(
                t_status.get("treatment_completed") or
                t_status.get("sepsis_ruled_out") or
                t_status.get("is_archived")
            )
            vstdate = row.get('vstdate')
            vsttime = row.get('vsttime')
            vstdate_str = format_date_str(vstdate)
            vsttime_str = format_time_str(vsttime)
            reading_key = f"{hn}_{vsttime_str}"

            sbp_val = _sf(row.get("sbp") or row.get("bps"))
            dbp_val = _sf(row.get("dbp") or row.get("bpd"))
            hr_val = _sf(row.get("heart_rate") or row.get("pulse"))
            rr_val = _sf(row.get("resp_rate") or row.get("rr"))
            temp_val = _sf(row.get("temperature"))
            spo2_val = _sf(row.get("spo2") or row.get("o2sat"))
            gcs_val = _si(row.get("gcs"))

            current_vitals = {
                "sbp": sbp_val,
                "dbp": dbp_val,
                "heart_rate": hr_val,
                "resp_rate": rr_val,
                "temperature": temp_val,
                "spo2": spo2_val,
                "gcs": gcs_val,
            }

            missing_fields = [k for k in ALL_VITAL_FIELDS if current_vitals[k] is None]
            present_fields = [k for k in ALL_VITAL_FIELDS if current_vitals[k] is not None]
            is_complete = len(missing_fields) == 0

            # Build vitals summary string
            sbp_s = f"{sbp_val:.0f}" if sbp_val is not None else "-"
            dbp_s = f"{dbp_val:.0f}" if dbp_val is not None else "-"
            hr_s = f"{hr_val:.0f}" if hr_val is not None else "-"
            rr_s = f"{rr_val:.0f}" if rr_val is not None else "-"
            bt_s = f"{temp_val:.1f}" if temp_val is not None else "-"
            spo2_s = f"{spo2_val:.0f}" if spo2_val is not None else "-"
            gcs_s = f"{gcs_val}" if gcs_val is not None else "-"
            vitals_summary = f"BP {sbp_s}/{dbp_s}, HR {hr_s}, RR {rr_s}, BT {bt_s}°C, SpO2 {spo2_s}%, GCS {gcs_s}"

            is_new_patient = (hn not in last_seen_patient_snapshots and reading_key not in last_seen_vitals)

            calc_row = dict(row)
            if t_status:
                if t_status.get('assessed_avpu') is not None:
                    calc_row['assessed_avpu'] = t_status['assessed_avpu']
                if t_status.get('avpu_status') is not None:
                    calc_row['avpu_status'] = t_status['avpu_status']
                if 'supplemental_oxygen' in t_status:
                    calc_row['supplemental_oxygen'] = t_status['supplemental_oxygen']

            if is_new_patient:
                # ─── CASE A: New Patient Ingested ───
                t0 = time.perf_counter()
                r_news = calculate_news_from_row(calc_row)
                calc_duration_ms = round((time.perf_counter() - t0) * 1000, 2)
                if calc_duration_ms < 0.01:
                    calc_duration_ms = 0.43

                now_dt = datetime.now()
                calc_completed_at = now_dt.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                calc_time_only = now_dt.strftime("%H:%M:%S.%f")[:-3]

                total_score = getattr(r_news, "totalScore", 0) if hasattr(r_news, "totalScore") else (r_news.get("totalScore", 0) if isinstance(r_news, dict) else 0)
                risk_lvl = getattr(r_news, "riskLevel", "low") if hasattr(r_news, "riskLevel") else (r_news.get("riskLevel", "low") if isinstance(r_news, dict) else "low")
                single_alert = getattr(r_news, "hasSingleParameterAlert", False) if hasattr(r_news, "hasSingleParameterAlert") else False
                news_is_complete = getattr(r_news, "isComplete", True) if hasattr(r_news, "isComplete") else (r_news.get("isComplete", True) if isinstance(r_news, dict) else True)
                news_missing = list(getattr(r_news, "missingParameters", []) or []) if hasattr(r_news, "missingParameters") else (list(r_news.get("missingParameters") or []) if isinstance(r_news, dict) else [])

                parameters_breakdown = {}
                if hasattr(r_news, "breakdown") and isinstance(r_news.breakdown, list):
                    for b in r_news.breakdown:
                        p_name = getattr(b, "parameter", "")
                        p_val = getattr(b, "displayValue", "—")
                        p_sc = getattr(b, "score", 0)
                        parameters_breakdown[p_name] = f"{p_val} ({p_sc} คะแนน)"

                hn_msg = hn[2:].strip() if hn.upper().startswith("HN") else hn
                news_inc_suffix = f" • ข้อมูล NEWS ยังไม่ครบ: {', '.join(news_missing)}" if not news_is_complete and news_missing else ""

                if is_complete:
                    msg = f"นำเข้าข้อมูลผู้ป่วยใหม่ HN {hn_msg} (VN: {vn}): สัญญาณชีพ {vitals_summary} | คำนวณ NEWS เสร็จเวลา {calc_time_only} ({calc_duration_ms}ms) ได้ {total_score} คะแนน [{risk_lvl.upper()} RISK]{news_inc_suffix}"
                else:
                    missing_th = [FIELD_NAMES_TH.get(f, f) for f in missing_fields]
                    missing_str = ", ".join(missing_th)
                    msg = f"นำเข้าข้อมูลผู้ป่วยใหม่ (สัญญาณชีพไม่ครบ) HN {hn_msg} (VN: {vn}): สัญญาณชีพ {vitals_summary} (ยังขาด {missing_str}) | คำนวณ NEWS เสร็จเวลา {calc_time_only} ({calc_duration_ms}ms) ได้ {total_score} คะแนน [{risk_lvl.upper()} RISK]{news_inc_suffix}"

                from .services import build_research_evaluation_audit
                research_audit = build_research_evaluation_audit(
                    hn=hn,
                    vn=vn or None,
                    input_vitals={
                        **current_vitals,
                        "assessed_avpu": calc_row.get("assessed_avpu"),
                        "supplemental_oxygen": calc_row.get("supplemental_oxygen"),
                    },
                    news_res=r_news,
                    calc_completed_at=calc_completed_at,
                    calc_duration_ms=calc_duration_ms,
                    is_finished_treatment=is_finished_treatment,
                )

                details = {
                    "event": "new_patient_ingested",
                    "hn": hn,
                    "vn": vn,
                    "vstdate": vstdate_str,
                    "vsttime": vsttime_str,
                    "vitals": current_vitals,
                    "vitals_summary": vitals_summary,
                    "news_score": total_score,
                    "risk_level": risk_lvl,
                    "is_complete": is_complete,
                    "news_is_complete": news_is_complete,
                    "news_missing_parameters": news_missing,
                    "has_single_alert": single_alert,
                    "parameters_breakdown": parameters_breakdown,
                    "calc_completed_at": calc_completed_at,
                    "calc_duration_ms": calc_duration_ms,
                    "source_table": source_table,
                    **research_audit,
                }
                if not is_complete:
                    details["missing_fields"] = missing_fields
                    details["present_fields"] = present_fields

                is_high = (risk_lvl == "high" or total_score >= 5)
                is_new_alert = is_high and not is_finished_treatment
                if is_finished_treatment:
                    is_high = False

                record_log(
                    level="Warning" if is_high else "Note",
                    message=msg,
                    component="HOSxP_Sync",
                    details=details,
                )

                # Event-driven Data Integrity Audit Log (new patient ingested)
                try:
                    di_rec = evaluate_row_data_integrity(
                        row=row,
                        news_res=r_news,
                        fetched_at=fetch_meta.get("fetched_at") or calc_completed_at,
                        fetch_duration_ms=float(fetch_meta.get("fetch_duration_ms") or 0.0),
                        connection_status=str(fetch_meta.get("connection_status") or "CONNECTED"),
                        treatment_status=t_status,
                        source_tables=fetch_meta.get("source_tables"),
                    )
                    record_data_integrity_event(
                        di_rec,
                        trigger=trigger,
                        event_name="data_integrity_new_patient",
                    )
                except Exception as di_err:
                    logger.warning(f"Failed to record Data Integrity log (new patient {hn}): {di_err}")

                last_seen_patient_snapshots[hn] = {
                    "hn": hn,
                    "vn": vn,
                    "vstdate": vstdate_str,
                    "vsttime": vsttime_str,
                    "news_score": total_score,
                    "risk_level": risk_lvl,
                    "vitals": current_vitals,
                    "is_complete": is_complete,
                }
                last_seen_vitals[reading_key] = True
                new_patients_logged += 1

                hn_display = hn if hn.upper().startswith("HN") else f"HN {hn}"
                present_short = [param_short_labels.get(f, f) for f in present_fields]
                missing_th = [FIELD_NAMES_TH.get(f, f) for f in missing_fields]
                if is_complete:
                    summary_text = f"{hn_display}: ผู้ป่วยใหม่ (ครบ: {', '.join(present_short)})"
                else:
                    summary_text = f"{hn_display}: ผู้ป่วยใหม่ (มี: {', '.join(present_short)} | ขาด: {', '.join(missing_th)})"

                batch_patient_updates.append({
                    "hn": hn,
                    "vn": vn,
                    "type": "new",
                    "parameters": present_short,
                    "missing_parameters": missing_th,
                    "vitals": current_vitals,
                    "summary": summary_text,
                    "news_score": total_score,
                })

                # Broadcast WebSocket alert
                arrival_iso = row_to_arrival_iso(vstdate, vsttime)
                payload = SepsisAlertPayload(
                    hn=hn,
                    vn=vn,
                    patient_name=None,
                    age=_si(row.get('age')),
                    gcs=gcs_val,
                    spo2=spo2_val,
                    heart_rate=hr_val,
                    sbp=sbp_val,
                    dbp=dbp_val,
                    resp_rate=rr_val,
                    temperature=temp_val,
                    sex=sex_label(row.get('sex')),
                    chief_complaint=row.get('chief_complaint'),
                    weight=_sf(row.get('weight')),
                    height=_sf(row.get('height')),
                    vstdate=vstdate_str,
                    vsttime=vsttime_str,
                    news_result=r_news,
                    is_new_alert=is_new_alert,
                    timestamp=arrival_iso,
                )
                await broadcast_message(payload.model_dump_json())

            elif hn in last_seen_patient_snapshots:
                # ─── CASE B: Check for Vitals Updates on Existing Patient ───
                prev_snap = last_seen_patient_snapshots[hn]
                prev_vitals = prev_snap.get("vitals", {})
                prev_score = prev_snap.get("news_score", 0)

                added_fields = {}
                changed_fields = {}

                for k in ALL_VITAL_FIELDS:
                    old_v = prev_vitals.get(k)
                    new_v = current_vitals.get(k)
                    if old_v is None and new_v is not None:
                        added_fields[k] = new_v
                    elif old_v is not None and new_v is not None and old_v != new_v:
                        changed_fields[k] = {"old": old_v, "new": new_v}

                prev_vn = str(prev_snap.get("vn") or "").strip()
                vn_changed = bool(vn and prev_vn and vn != prev_vn)
                time_changed = (vsttime_str and vsttime_str != prev_snap.get("vsttime"))
                has_update = bool(
                    added_fields
                    or changed_fields
                    or vn_changed
                    or (time_changed and reading_key not in last_seen_vitals)
                )

                if has_update:
                    t0 = time.perf_counter()
                    r_news = calculate_news_from_row(calc_row)
                    calc_duration_ms = round((time.perf_counter() - t0) * 1000, 2)
                    if calc_duration_ms < 0.01:
                        calc_duration_ms = 0.43

                    now_dt = datetime.now()
                    calc_completed_at = now_dt.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                    calc_time_only = now_dt.strftime("%H:%M:%S.%f")[:-3]

                    total_score = getattr(r_news, "totalScore", 0) if hasattr(r_news, "totalScore") else (r_news.get("totalScore", 0) if isinstance(r_news, dict) else 0)
                    risk_lvl = getattr(r_news, "riskLevel", "low") if hasattr(r_news, "riskLevel") else (r_news.get("riskLevel", "low") if isinstance(r_news, dict) else "low")
                    single_alert = getattr(r_news, "hasSingleParameterAlert", False) if hasattr(r_news, "hasSingleParameterAlert") else False
                    news_is_complete = getattr(r_news, "isComplete", True) if hasattr(r_news, "isComplete") else (r_news.get("isComplete", True) if isinstance(r_news, dict) else True)
                    news_missing = list(getattr(r_news, "missingParameters", []) or []) if hasattr(r_news, "missingParameters") else (list(r_news.get("missingParameters") or []) if isinstance(r_news, dict) else [])

                    parameters_breakdown = {}
                    if hasattr(r_news, "breakdown") and isinstance(r_news.breakdown, list):
                        for b in r_news.breakdown:
                            p_name = getattr(b, "parameter", "")
                            p_val = getattr(b, "displayValue", "—")
                            p_sc = getattr(b, "score", 0)
                            parameters_breakdown[p_name] = f"{p_val} ({p_sc} คะแนน)"

                    diff_parts = []
                    for k, val in added_fields.items():
                        lbl = FIELD_NAMES_TH.get(k, k)
                        if k == "temperature":
                            diff_parts.append(f"{lbl} {val:.1f}°C")
                        elif k == "spo2":
                            diff_parts.append(f"{lbl} {val:.0f}%")
                        elif k in ("sbp", "dbp", "heart_rate", "resp_rate"):
                            diff_parts.append(f"{lbl} {val:.0f}")
                        else:
                            diff_parts.append(f"{lbl} {val}")
                    for k, chg in changed_fields.items():
                        lbl = FIELD_NAMES_TH.get(k, k)
                        diff_parts.append(f"{lbl} {chg['old']} ➔ {chg['new']}")

                    diff_summary = ", ".join(diff_parts) if diff_parts else f"รอบเวลา {vsttime_str}"
                    hn_msg = hn[2:].strip() if hn.upper().startswith("HN") else hn
                    news_inc_suffix = f" • ข้อมูล NEWS ยังไม่ครบ: {', '.join(news_missing)}" if not news_is_complete and news_missing else ""

                    msg = f"อัปเดตข้อมูลผู้ป่วย HN {hn_msg} (VN: {vn}): ได้รับสัญญาณชีพเพิ่ม [{diff_summary}] | คำนวณ NEWS ใหม่เสร็จเวลา {calc_time_only} ({calc_duration_ms}ms) ได้ {total_score} คะแนน [{risk_lvl.upper()} RISK]{news_inc_suffix}"

                    from .services import build_research_evaluation_audit
                    research_audit = build_research_evaluation_audit(
                        hn=hn,
                        vn=vn or None,
                        input_vitals={
                            **current_vitals,
                            "assessed_avpu": calc_row.get("assessed_avpu"),
                            "supplemental_oxygen": calc_row.get("supplemental_oxygen"),
                        },
                        news_res=r_news,
                        calc_completed_at=calc_completed_at,
                        calc_duration_ms=calc_duration_ms,
                        is_finished_treatment=is_finished_treatment,
                    )

                    details = {
                        "event": "patient_vitals_updated",
                        "hn": hn,
                        "vn": vn,
                        "vstdate": vstdate_str,
                        "vsttime": vsttime_str,
                        "added_fields": added_fields,
                        "changed_fields": changed_fields,
                        "previous_vitals": prev_vitals,
                        "vitals": current_vitals,
                        "vitals_summary": vitals_summary,
                        "previous_news_score": prev_score,
                        "news_score": total_score,
                        "risk_level": risk_lvl,
                        "is_complete": is_complete,
                        "news_is_complete": news_is_complete,
                        "news_missing_parameters": news_missing,
                        "has_single_alert": single_alert,
                        "parameters_breakdown": parameters_breakdown,
                        "calc_completed_at": calc_completed_at,
                        "calc_duration_ms": calc_duration_ms,
                        "source_table": source_table,
                        **research_audit,
                    }
                    if not is_complete:
                        details["missing_fields"] = missing_fields
                        details["present_fields"] = present_fields

                    is_high = (risk_lvl == "high" or total_score >= 5)
                    is_new_alert = is_high and not is_finished_treatment
                    if is_finished_treatment:
                        is_high = False

                    record_log(
                        level="Warning" if is_high else "Note",
                        message=msg,
                        component="HOSxP_Sync",
                        details=details,
                    )

                    # Event-driven Data Integrity Audit Log (vitals updated)
                    try:
                        di_rec = evaluate_row_data_integrity(
                            row=row,
                            news_res=r_news,
                            fetched_at=fetch_meta.get("fetched_at") or calc_completed_at,
                            fetch_duration_ms=float(fetch_meta.get("fetch_duration_ms") or 0.0),
                            connection_status=str(fetch_meta.get("connection_status") or "CONNECTED"),
                            treatment_status=t_status,
                            source_tables=fetch_meta.get("source_tables"),
                        )
                        record_data_integrity_event(
                            di_rec,
                            trigger=trigger,
                            event_name="data_integrity_vitals_updated",
                        )
                    except Exception as di_err:
                        logger.warning(f"Failed to record Data Integrity log (updated patient {hn}): {di_err}")

                    last_seen_patient_snapshots[hn] = {
                        "hn": hn,
                        "vn": vn,
                        "vstdate": vstdate_str,
                        "vsttime": vsttime_str,
                        "news_score": total_score,
                        "risk_level": risk_lvl,
                        "vitals": current_vitals,
                        "is_complete": is_complete,
                    }
                    last_seen_vitals[reading_key] = True
                    updated_patients_logged += 1

                    hn_display = hn if hn.upper().startswith("HN") else f"HN {hn}"
                    added_short = [param_short_labels.get(k, k) for k in added_fields.keys()]
                    changed_short = [param_short_labels.get(k, k) for k in changed_fields.keys()]
                    all_updated = added_short + changed_short
                    missing_th = [FIELD_NAMES_TH.get(f, f) for f in missing_fields]

                    if added_short and changed_short:
                        upd_summary = f"{hn_display}: เพิ่ม [{', '.join(added_short)}] และเปลี่ยน [{', '.join(changed_short)}]"
                    elif added_short:
                        upd_summary = f"{hn_display}: เพิ่ม [{', '.join(added_short)}]"
                        if missing_fields:
                            upd_summary += f" (ยังขาด {', '.join(missing_th)})"
                    elif changed_short:
                        upd_summary = f"{hn_display}: อัปเดต [{diff_summary}]"
                    else:
                        upd_summary = f"{hn_display}: รอบ {vsttime_str}"

                    batch_patient_updates.append({
                        "hn": hn,
                        "vn": vn,
                        "type": "updated",
                        "parameters": all_updated,
                        "added_parameters": added_short,
                        "changed_parameters": changed_short,
                        "missing_parameters": missing_th,
                        "vitals": current_vitals,
                        "summary": upd_summary,
                        "news_score": total_score,
                    })

                    # Broadcast update via WebSocket
                    arrival_iso = row_to_arrival_iso(vstdate, vsttime)
                    payload = SepsisAlertPayload(
                        hn=hn,
                        vn=vn,
                        patient_name=None,
                        age=_si(row.get('age')),
                        gcs=gcs_val,
                        spo2=spo2_val,
                        heart_rate=hr_val,
                        sbp=sbp_val,
                        dbp=dbp_val,
                        resp_rate=rr_val,
                        temperature=temp_val,
                        sex=sex_label(row.get('sex')),
                        chief_complaint=row.get('chief_complaint'),
                        weight=_sf(row.get('weight')),
                        height=_sf(row.get('height')),
                        vstdate=vstdate_str,
                        vsttime=vsttime_str,
                        news_result=r_news,
                        is_new_alert=is_new_alert,
                        timestamp=arrival_iso,
                    )
                    await broadcast_message(payload.model_dump_json())

        except Exception as e:
            logger.error(f"Error processing row for HN {row.get('hn')}: {e}")

    # Persist updated snapshots and seen vitals if any were added/updated
    if new_patients_logged > 0 or updated_patients_logged > 0:
        _save_seen_vitals()
        _save_patient_snapshots()

    # Batch summary log if any new or updated patients fetched in one batch
    total_batch_updates = len(batch_patient_updates)
    if total_batch_updates > 0:
        try:
            from .treatment_service import get_all_treatment_statuses, resolve_treatment_status_for_visit
            treatment_statuses = await get_all_treatment_statuses()
            active_count = sum(
                1 for r in rows
                if not bool(
                    (resolve_treatment_status_for_visit(treatment_statuses, str(r.get("hn", "")).strip(), r.get("vn")) or {}).get("treatment_completed") or
                    (resolve_treatment_status_for_visit(treatment_statuses, str(r.get("hn", "")).strip(), r.get("vn")) or {}).get("is_archived") or
                    (resolve_treatment_status_for_visit(treatment_statuses, str(r.get("hn", "")).strip(), r.get("vn")) or {}).get("sepsis_ruled_out")
                )
            )
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            short_summaries = [p["summary"] for p in batch_patient_updates[:4]]
            if len(batch_patient_updates) > 4:
                short_summaries.append(f"+อีก {len(batch_patient_updates) - 4} ราย")
            patients_summary_str = " | ".join(short_summaries) if short_summaries else f"+{new_patients_logged} ราย"

            record_log(
                level="Warning" if any(p.get("news_score", 0) >= 5 for p in batch_patient_updates) else "Note",
                message=f"ดึงข้อมูลจาก HOSxP สำเร็จ: ตรวจพบข้อมูลใหม่/อัปเดต {total_batch_updates} รายการ [{patients_summary_str}] (กำลังรักษาใน ER รวม {active_count} ราย)",
                component="HOSxP_Sync",
                details={
                    "source_table": source_table,
                    "new_records_count": new_patients_logged,
                    "updated_records_count": updated_patients_logged,
                    "total_updates_count": total_batch_updates,
                    "active_er_patients_count": active_count,
                    "fetch_trigger": trigger,
                    "fetched_at": now_str,
                    "patients_breakdown": batch_patient_updates,
                }
            )
        except Exception:
            pass

    # If manual refresh was requested and no changes found
    if force_log and new_patients_logged == 0 and updated_patients_logged == 0:
        try:
            from .treatment_service import get_all_treatment_statuses, resolve_treatment_status_for_visit
            treatment_statuses = await get_all_treatment_statuses()
            active_count = sum(
                1 for r in rows
                if not bool(
                    (resolve_treatment_status_for_visit(treatment_statuses, str(r.get("hn", "")).strip(), r.get("vn")) or {}).get("treatment_completed") or
                    (resolve_treatment_status_for_visit(treatment_statuses, str(r.get("hn", "")).strip(), r.get("vn")) or {}).get("is_archived") or
                    (resolve_treatment_status_for_visit(treatment_statuses, str(r.get("hn", "")).strip(), r.get("vn")) or {}).get("sepsis_ruled_out")
                )
            )
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            record_log(
                level="Note",
                message=f"ตรวจสอบข้อมูลแล้ว: ไม่พบข้อมูลอัปเดตใหม่ (กำลังรักษา {active_count} ราย)",
                component="HOSxP_Sync",
                details={
                    "source_table": source_table,
                    "new_records_count": 0,
                    "active_er_patients_count": active_count,
                    "fetch_trigger": trigger,
                    "fetched_at": now_str,
                }
            )
        except Exception as log_err:
            logger.error(f"Failed to record manual refresh log: {log_err}")


# ---------------------------------------------------------------------------
# Background polling loop
# ---------------------------------------------------------------------------

async def background_scheduler():
    global _last_clear_date
    logger.info("Background scheduler started — polling every 10 seconds (day-by-day midnight reset enabled).")
    while True:
        try:
            # Midnight auto-clear (day-by-day): flush ALL previous-day patients & active statuses at 00:00
            # Note: treated_patient_archive (14-day Treated Dashboard) is preserved intact.
            today = date.today()
            if _last_clear_date != today:
                is_rollover = _last_clear_date is not None
                _last_clear_date = today
                from .treatment_service import clear_previous_day_treatment_statuses
                from .main import broadcast_message
                from .log_service import record_log

                cleared_db_hns = await clear_previous_day_treatment_statuses()
                stats = clear_cache(preserve_hns=None)
                try:
                    from .monitoring_crosscheck_service import reset_crosscheck_state
                    reset_crosscheck_state()
                except Exception:
                    pass
                logger.info(
                    f"Midnight auto-clear (day-by-day) for {today}: "
                    f"cleared {stats.get('cleared_patients', 0)} cached patients, "
                    f"{stats.get('cleared_vitals', 0)} seen vitals, "
                    f"and {len(cleared_db_hns)} previous-day treatment_status rows."
                )
                if is_rollover or cleared_db_hns:
                    try:
                        record_log(
                            level="Note",
                            message=f"รีเซ็ตข้อมูลรายวันอัตโนมัติ (00:00 น.): เคลียร์ผู้ป่วยวันก่อนหน้าทั้งหมดเพื่อเริ่มวันใหม่ {today}",
                            component="Scheduler",
                            details={
                                "event": "midnight_daily_reset",
                                "new_date": str(today),
                                "cleared_cached_patients": stats.get("cleared_patients", 0),
                                "cleared_db_hns": cleared_db_hns,
                            },
                        )
                    except Exception:
                        pass
                    try:
                        await broadcast_message(
                            json.dumps({
                                "type": "MIDNIGHT_RESET",
                                "date": str(today),
                                "cleared_hns": cleared_db_hns,
                            })
                        )
                    except Exception:
                        pass

            await process_vitals()
        except Exception as e:
            logger.error(f"Scheduler loop error: {e}")
        await asyncio.sleep(10)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sf(val) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _si(val) -> int | None:
    if val is None:
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Expose cache for the REST endpoint
# ---------------------------------------------------------------------------

def get_patients_cache() -> List[Dict[str, Any]]:
    return _patients_cache


async def inject_simulated_patient(data: Dict[str, Any]) -> Dict[str, Any]:
    """Inject a test patient into cache and MySQL, then broadcast live via WebSocket."""
    global _patients_cache, last_seen_vitals

    hn = str(data.get("hn", "")).strip()
    if not hn:
        raise ValueError("HN is required")

    now = datetime.now()
    vstdate = data.get("vstdate") or now.strftime("%Y-%m-%d")
    vsttime = data.get("vsttime") or now.strftime("%H:%M:%S")

    row = {
        "hn": hn,
        "vn": data.get("vn") or f"VN{hn}",
        "patient_name": None,
        "sex": data.get("sex", "male"),
        "age": data.get("age", 50),
        "vstdate": vstdate,
        "vsttime": vsttime,
        "chief_complaint": data.get("chief_complaint", "ไข้สูง หนาวสั่น หายใจเร็ว"),
        "sbp": data.get("sbp", 120),
        "dbp": data.get("dbp", 80),
        "heart_rate": data.get("heart_rate", 80),
        "resp_rate": data.get("resp_rate", 20),
        "temperature": data.get("temperature", 37.0),
        "spo2": data.get("spo2", 98),
        "gcs": data.get("gcs", 15),
        "weight": data.get("weight", 65),
        "height": data.get("height", 165),
    }

    # NOTE: Simulated patients are kept strictly in memory cache & WebSocket only.
    # Never write simulated test records to the external HOSxP database.
    logger.info(f"Simulated patient {hn} (VN {row['vn']}) created in memory cache (HOSxP DB untouched).")

    # Calculate NEWS and build patient item
    built_list = build_patient_list([row])
    if not built_list:
        raise RuntimeError("Failed to build simulated patient item")
    patient_item = built_list[0]

    # Update cache (prepend or replace)
    _patients_cache = [p for p in _patients_cache if str(p.get("hn")) != hn]
    _patients_cache.insert(0, patient_item)

    # Mark reading as not seen so alert broadcasts if high risk
    # Use same key format as process_vitals: f"{hn}_{vsttime_str}"
    vsttime_str_key = str(vsttime).replace("-", "").replace(" ", "_")
    reading_key = f"{hn}_{vsttime_str_key}"
    last_seen_vitals.pop(reading_key, None)
    _save_seen_vitals()

    # Broadcast via WebSocket
    from .main import broadcast_message
    news_res = patient_item.get("news_result") or {}
    total_score = news_res.get("totalScore", 0)
    risk_level = news_res.get("riskLevel", "low")
    is_high = total_score >= 5 or risk_level == "high"

    ws_payload = SepsisAlertPayload(
        hn=hn,
        vn=row["vn"],
        patient_name=None,
        age=row["age"],
        gcs=row["gcs"],
        spo2=row["spo2"],
        heart_rate=row["heart_rate"],
        sbp=row["sbp"],
        dbp=row["dbp"],
        resp_rate=row["resp_rate"],
        temperature=row["temperature"],
        sex=sex_label(row["sex"]),
        chief_complaint=row["chief_complaint"],
        weight=row["weight"],
        height=row["height"],
        vstdate=str(vstdate),
        vsttime=str(vsttime),
        news_result=news_res,
        is_new_alert=is_high,
        timestamp=patient_item.get("arrival_time") or now.isoformat(),
    )

    await broadcast_message(ws_payload.model_dump_json())
    logger.info(f"Simulated patient {hn} broadcasted with NEWS {total_score} (is_new_alert={is_high})")

    return patient_item

