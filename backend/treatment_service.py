import json
import logging
from datetime import datetime
from typing import Dict, Any, Optional, List
from aiomysql import DictCursor

from .database import db_pool, dashboard_pool

logger = logging.getLogger(__name__)


def _format_hn_display(hn: str) -> str:
    clean = str(hn)[2:].strip() if str(hn).upper().startswith("HN") else str(hn).strip()
    return f"HN {clean}"

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS patient_treatment_status (
    hn VARCHAR(20) PRIMARY KEY,
    vn VARCHAR(20) NULL,
    acknowledged TINYINT(1) DEFAULT 0,
    acknowledged_at DATETIME NULL,
    acknowledged_by VARCHAR(100) NULL,
    doctor_confirmed TINYINT(1) DEFAULT 0,
    countdown_started_at DATETIME NULL,
    countdown_duration INT DEFAULT 3600,
    treatment_completed TINYINT(1) DEFAULT 0,
    treatment_completed_at DATETIME NULL,
    treatment_completed_by VARCHAR(100) NULL,
    sepsis_ruled_out TINYINT(1) DEFAULT 0,
    checklist_json MEDIUMTEXT NULL,
    assessment_schedule_json MEDIUMTEXT NULL,
    timeline_json MEDIUMTEXT NULL,
    single_param_dismissed TINYINT(1) DEFAULT 0,
    avpu_status VARCHAR(30) DEFAULT 'unassessed',
    assessed_avpu VARCHAR(5) NULL,
    avpu_assessed_at DATETIME NULL,
    supplemental_oxygen TINYINT(1) DEFAULT NULL,
    recorded_gcs INT NULL,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""

CREATE_ARCHIVE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS treated_patient_archive (
    id INT AUTO_INCREMENT PRIMARY KEY,
    hn VARCHAR(20) NOT NULL,
    vn VARCHAR(20) NULL,
    sex VARCHAR(10) NULL,
    age INT NULL,
    chief_complaint TEXT NULL,
    sbp FLOAT NULL,
    dbp FLOAT NULL,
    heart_rate FLOAT NULL,
    resp_rate FLOAT NULL,
    temperature FLOAT NULL,
    spo2 FLOAT NULL,
    gcs INT NULL,
    weight FLOAT NULL,
    height FLOAT NULL,
    news_score INT DEFAULT 0,
    risk_level VARCHAR(20) DEFAULT 'low',
    has_single_alert TINYINT(1) DEFAULT 0,
    arrival_date DATE NULL,
    arrival_time TIME NULL,
    acknowledged_at DATETIME NULL,
    acknowledged_by VARCHAR(100) NULL,
    doctor_confirmed TINYINT(1) DEFAULT 0,
    countdown_started_at DATETIME NULL,
    countdown_duration INT DEFAULT 3600,
    treatment_completed TINYINT(1) DEFAULT 0,
    treatment_completed_at DATETIME NULL,
    treatment_completed_by VARCHAR(100) NULL,
    sepsis_ruled_out TINYINT(1) DEFAULT 0,
    checklist_json MEDIUMTEXT NULL,
    timeline_json MEDIUMTEXT NULL,
    outcome_label VARCHAR(100) NULL,
    archived_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_archive_date (arrival_date),
    INDEX idx_archive_hn (hn)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""

async def init_treatment_table():
    """Ensure the patient_treatment_status and treated_patient_archive tables exist in rtsas_dashboard."""
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(CREATE_TABLE_SQL)
                await cur.execute(CREATE_ARCHIVE_TABLE_SQL)
                # Ensure new columns exist in patient_treatment_status if table was already created
                for col_sql in [
                    "ALTER TABLE patient_treatment_status ADD COLUMN avpu_status VARCHAR(30) DEFAULT 'unassessed'",
                    "ALTER TABLE patient_treatment_status ADD COLUMN assessed_avpu VARCHAR(5) NULL",
                    "ALTER TABLE patient_treatment_status ADD COLUMN avpu_assessed_at DATETIME NULL",
                    "ALTER TABLE patient_treatment_status ADD COLUMN supplemental_oxygen TINYINT(1) DEFAULT NULL",
                    "ALTER TABLE patient_treatment_status MODIFY COLUMN supplemental_oxygen TINYINT(1) DEFAULT NULL",
                    "ALTER TABLE patient_treatment_status ADD COLUMN recorded_gcs INT NULL",
                    "ALTER TABLE patient_treatment_status ADD COLUMN assessment_schedule_json MEDIUMTEXT NULL",
                    "ALTER TABLE patient_treatment_status ADD COLUMN timeline_json MEDIUMTEXT NULL",
                    "ALTER TABLE patient_treatment_status ADD COLUMN single_param_dismissed TINYINT(1) DEFAULT 0",
                ]:
                    try:
                        await cur.execute(col_sql)
                    except Exception:
                        pass
                logger.info("Initialized patient_treatment_status and treated_patient_archive tables in rtsas_dashboard.")
    except Exception as e:
        logger.error(f"Failed to initialize treatment tables: {e}")

def _format_dt(val) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    return str(val)

def _row_to_status_dict(row: Dict[str, Any]) -> Dict[str, Any]:
    raw_o2 = row.get("supplemental_oxygen")
    return {
        "hn": str(row.get("hn", "")),
        "vn": row.get("vn"),
        "acknowledged": bool(row.get("acknowledged", 0)),
        "acknowledged_at": _format_dt(row.get("acknowledged_at")),
        "acknowledged_by": row.get("acknowledged_by"),
        "doctor_confirmed": bool(row.get("doctor_confirmed", 0)),
        "countdown_started_at": _format_dt(row.get("countdown_started_at")),
        "countdown_duration": int(row.get("countdown_duration") or 3600),
        "treatment_completed": bool(row.get("treatment_completed", 0)),
        "treatment_completed_at": _format_dt(row.get("treatment_completed_at")),
        "treatment_completed_by": row.get("treatment_completed_by"),
        "sepsis_ruled_out": bool(row.get("sepsis_ruled_out", 0)),
        "checklist_json": row.get("checklist_json"),
        "assessment_schedule_json": row.get("assessment_schedule_json"),
        "timeline_json": row.get("timeline_json"),
        "single_param_dismissed": bool(row.get("single_param_dismissed", 0)),
        "avpu_status": row.get("avpu_status", "unassessed"),
        "assessed_avpu": row.get("assessed_avpu"),
        "avpu_assessed_at": _format_dt(row.get("avpu_assessed_at")),
        "supplemental_oxygen": None if raw_o2 is None else bool(raw_o2),
        "recorded_gcs": row.get("recorded_gcs"),
        "updated_at": _format_dt(row.get("updated_at")),
    }

def _archive_row_to_status_dict(a_row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "hn": str(a_row.get("hn", "")).strip(),
        "vn": str(a_row.get("vn")).strip() if a_row.get("vn") is not None and str(a_row.get("vn")).strip() else None,
        "arrival_date": str(a_row.get("arrival_date")) if a_row.get("arrival_date") is not None else None,
        "acknowledged": bool(a_row.get("acknowledged_at")),
        "acknowledged_at": _format_dt(a_row.get("acknowledged_at")),
        "acknowledged_by": a_row.get("acknowledged_by"),
        "doctor_confirmed": bool(a_row.get("doctor_confirmed")),
        "countdown_started_at": _format_dt(a_row.get("countdown_started_at")),
        "countdown_duration": int(a_row.get("countdown_duration") or 3600),
        "treatment_completed": bool(a_row.get("treatment_completed")),
        "treatment_completed_at": _format_dt(a_row.get("treatment_completed_at")),
        "treatment_completed_by": a_row.get("treatment_completed_by"),
        "sepsis_ruled_out": bool(a_row.get("sepsis_ruled_out")),
        "checklist_json": a_row.get("checklist_json"),
        "updated_at": _format_dt(a_row.get("archived_at")),
        "is_archived": True,
    }


def status_matches_visit(status: Optional[Dict[str, Any]], vn: Optional[str]) -> bool:
    """
    Return True if a treatment/archive status applies to the given visit (vn).
    When both status['vn'] and vn are present and differ, the status belongs to a
    previous visit and must NOT mask or lock a returning patient's new ER visit.
    """
    if not status:
        return False
    cur_vn = str(vn or "").strip()
    st_vn = str(status.get("vn") or "").strip()
    if cur_vn and st_vn and st_vn != cur_vn:
        return False
    return True


def resolve_treatment_status_for_visit(
    treatment_statuses: Optional[Dict[str, Dict[str, Any]]],
    hn: str,
    vn: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Look up the treatment status for (hn, vn) from the map returned by get_all_treatment_statuses().
    Ensures archived/completed records from an older VN never override a new ER visit VN.
    """
    if not treatment_statuses or not hn:
        return None
    hn_key = str(hn).strip()
    vn_key = str(vn or "").strip()

    # 1. Exact composite (hn::vn) match takes highest precedence when vn is known
    if vn_key:
        exact = treatment_statuses.get(f"{hn_key}::{vn_key}")
        if exact:
            return exact

    # 2. Fallback to HN-level entry only if its VN does not conflict with the current visit
    st = treatment_statuses.get(hn_key)
    if st and status_matches_visit(st, vn_key):
        return st

    return None


def _merge_archive_status(active_st: Optional[Dict[str, Any]], archive_st: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure completed or ruled-out archive status is not masked by a partial active row for the SAME visit."""
    if not active_st:
        return archive_st
    active_vn = str(active_st.get("vn") or "").strip()
    archive_vn = str(archive_st.get("vn") or "").strip()
    if active_vn and archive_vn and active_vn != archive_vn:
        # Archive belongs to a previous visit; keep the current active visit untouched
        return active_st
    if (
        not active_st.get("treatment_completed")
        and not active_st.get("sepsis_ruled_out")
        and (archive_st.get("treatment_completed") or archive_st.get("sepsis_ruled_out"))
    ):
        return {
            **archive_st,
            **active_st,
            "treatment_completed": archive_st.get("treatment_completed", False),
            "treatment_completed_at": archive_st.get("treatment_completed_at") or active_st.get("treatment_completed_at"),
            "treatment_completed_by": archive_st.get("treatment_completed_by") or active_st.get("treatment_completed_by"),
            "sepsis_ruled_out": archive_st.get("sepsis_ruled_out", False),
            "checklist_json": active_st.get("checklist_json") or archive_st.get("checklist_json"),
            "is_archived": True,
        }
    return active_st


async def get_all_treatment_statuses() -> Dict[str, Dict[str, Any]]:
    """Return all treatment statuses indexed by HN and HN::VN, including archived/ruled-out visits."""
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor(DictCursor) as cur:
                await cur.execute("SELECT * FROM patient_treatment_status;")
                rows = await cur.fetchall()
                result = {}
                for row in rows:
                    st = _row_to_status_dict(row)
                    hn_key = st["hn"]
                    result[hn_key] = st
                    st_vn = str(st.get("vn") or "").strip()
                    if hn_key and st_vn:
                        result[f"{hn_key}::{st_vn}"] = st

                # Also include archived patients from treated_patient_archive (ruled out or completed)
                try:
                    await cur.execute("SELECT * FROM treated_patient_archive ORDER BY id ASC;")
                    archive_rows = await cur.fetchall()
                    for a_row in archive_rows:
                        archive_st = _archive_row_to_status_dict(a_row)
                        a_hn = archive_st["hn"]
                        if not a_hn:
                            continue
                        a_vn = str(archive_st.get("vn") or "").strip()
                        if a_vn:
                            comp_key = f"{a_hn}::{a_vn}"
                            if comp_key in result:
                                result[comp_key] = _merge_archive_status(result[comp_key], archive_st)
                            else:
                                result[comp_key] = archive_st
                        if a_hn in result:
                            result[a_hn] = _merge_archive_status(result[a_hn], archive_st)
                        else:
                            result[a_hn] = archive_st
                except Exception as arch_err:
                    logger.warning(f"Error querying treated_patient_archive in get_all_treatment_statuses: {arch_err}")

                return result
    except Exception as e:
        logger.error(f"Error fetching treatment statuses: {e}")
        return {}

async def get_treatment_status(hn: str, vn: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Return treatment status for a specific HN (and optional VN), checking active and archived."""
    try:
        vn_key = str(vn or "").strip()
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor(DictCursor) as cur:
                await cur.execute("SELECT * FROM patient_treatment_status WHERE hn = %s LIMIT 1;", (hn,))
                row = await cur.fetchone()
                active_st = _row_to_status_dict(row) if row else None
                if active_st and vn_key and not status_matches_visit(active_st, vn_key):
                    active_st = None

                # Check treated_patient_archive for completed/ruled-out fallback or precedence (visit-scoped when vn is given)
                try:
                    if vn_key:
                        await cur.execute(
                            "SELECT * FROM treated_patient_archive WHERE hn = %s AND vn = %s ORDER BY id DESC LIMIT 1;",
                            (hn, vn_key),
                        )
                    else:
                        await cur.execute(
                            "SELECT * FROM treated_patient_archive WHERE hn = %s ORDER BY id DESC LIMIT 1;",
                            (hn,),
                        )
                    a_row = await cur.fetchone()
                    if a_row:
                        archive_st = _archive_row_to_status_dict(a_row)
                        return _merge_archive_status(active_st, archive_st)
                except Exception:
                    pass
                return active_st
    except Exception as e:
        logger.error(f"Error fetching treatment status for HN {hn}: {e}")
        return None


async def get_active_treating_hns() -> list[str]:
    """Return HNs of patients actively under treatment (not completed and not ruled out)."""
    if not dashboard_pool.pool or getattr(dashboard_pool.pool, "closed", False):
        return []
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT hn FROM patient_treatment_status "
                    "WHERE treatment_completed = 0 AND sepsis_ruled_out = 0;"
                )
                active_rows = await cur.fetchall()

                archived_hns: set[str] = set()
                try:
                    await cur.execute(
                        "SELECT DISTINCT hn FROM treated_patient_archive "
                        "WHERE treatment_completed = 1 OR sepsis_ruled_out = 1;"
                    )
                    archive_rows = await cur.fetchall()
                    for r in archive_rows:
                        hn_val = r["hn"] if isinstance(r, dict) else r[0]
                        if hn_val:
                            archived_hns.add(str(hn_val))
                except Exception:
                    pass

                result: list[str] = []
                seen: set[str] = set()
                for r in active_rows:
                    hn_val = r["hn"] if isinstance(r, dict) else r[0]
                    if hn_val:
                        hn_str = str(hn_val)
                        if hn_str not in archived_hns and hn_str not in seen:
                            seen.add(hn_str)
                            result.append(hn_str)
                return result
    except Exception as e:
        logger.error(f"Error fetching active treating HNs: {e}")
        return []


async def get_active_treating_cases() -> List[Dict[str, Optional[str]]]:
    """Return active treating cases as [{'hn': ..., 'vn': ...}] (not completed and not ruled out)."""
    if not dashboard_pool.pool or getattr(dashboard_pool.pool, "closed", False):
        return []
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor(DictCursor) as cur:
                await cur.execute(
                    "SELECT hn, vn FROM patient_treatment_status "
                    "WHERE treatment_completed = 0 AND sepsis_ruled_out = 0;"
                )
                active_rows = await cur.fetchall()

                archived_hns: set[str] = set()
                try:
                    await cur.execute(
                        "SELECT DISTINCT hn FROM treated_patient_archive "
                        "WHERE treatment_completed = 1 OR sepsis_ruled_out = 1;"
                    )
                    archive_rows = await cur.fetchall()
                    for r in archive_rows:
                        hn_val = r.get("hn") if isinstance(r, dict) else r[0]
                        if hn_val:
                            archived_hns.add(str(hn_val).strip())
                except Exception:
                    pass

                result: List[Dict[str, Optional[str]]] = []
                seen: set[str] = set()
                for r in active_rows:
                    hn_val = r.get("hn") if isinstance(r, dict) else r[0]
                    vn_val = r.get("vn") if isinstance(r, dict) else (r[1] if len(r) > 1 else None)
                    if not hn_val:
                        continue
                    hn_str = str(hn_val).strip()
                    vn_str = str(vn_val).strip() if vn_val and str(vn_val).strip() else None
                    if hn_str and hn_str not in archived_hns and hn_str not in seen:
                        seen.add(hn_str)
                        result.append({"hn": hn_str, "vn": vn_str})
                return result
    except Exception as e:
        logger.error(f"Error fetching active treating cases: {e}")
        return []


async def acknowledge_alert(hn: str, acknowledged_by: str = "Nurse/System", vn: Optional[str] = None) -> Dict[str, Any]:
    """
    Mark a patient's NEWS alert as acknowledged WITHOUT starting the 1-hour bundle countdown.
    The 60-minute bundle timer starts only when the doctor explicitly confirms Sepsis (doctor_confirm_sepsis).
    Upserts into patient_treatment_status.
    """
    now = datetime.now()
    now_str = now.strftime('%Y-%m-%d %H:%M:%S')

    query = """
    INSERT INTO patient_treatment_status (
        hn, vn, acknowledged, acknowledged_at, acknowledged_by,
        doctor_confirmed, countdown_started_at, countdown_duration
    ) VALUES (%s, %s, 1, %s, %s, 0, NULL, 3600)
    ON DUPLICATE KEY UPDATE
        vn = COALESCE(VALUES(vn), vn),
        acknowledged = 1,
        acknowledged_at = COALESCE(acknowledged_at, VALUES(acknowledged_at)),
        acknowledged_by = COALESCE(acknowledged_by, VALUES(acknowledged_by)),
        updated_at = NOW();
    """
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, (hn, vn, now_str, acknowledged_by))
        logger.info(f"Acknowledged alert centrally for HN {hn} by {acknowledged_by}")
        try:
            from .log_service import record_log
            record_log(
                "Note",
                f"พยาบาลรับทราบการแจ้งเตือนความเสี่ยง Sepsis (Acknowledge Alert): ผู้ป่วย {_format_hn_display(hn)} โดย {acknowledged_by} (ยังไม่เริ่มนับเวลา 60 นาที จนกว่าแพทย์จะยืนยัน)",
                component="Clinical_Treatment",
                details={
                    "event": "alert_acknowledged",
                    "hn": hn,
                    "vn": vn,
                    "acknowledged_by": acknowledged_by,
                    "acknowledged_at": now_str,
                    "timer_started": False,
                },
            )
        except Exception as log_err:
            logger.error(f"Failed to record acknowledge alert log: {log_err}")
        status = await get_treatment_status(hn)
        return status or {
            "hn": hn,
            "acknowledged": True,
            "acknowledged_at": now.isoformat(),
            "acknowledged_by": acknowledged_by,
            "doctor_confirmed": False,
            "countdown_started_at": None,
            "countdown_duration": 3600,
            "treatment_completed": False,
            "sepsis_ruled_out": False,
        }
    except Exception as e:
        logger.error(f"Failed to acknowledge alert for HN {hn}: {e}")
        raise e

async def doctor_confirm_sepsis(
    hn: str,
    confirmed_by: str = "Doctor/Nurse",
    physician: Optional[str] = None,
    confirmed_at: Optional[str] = None
) -> Dict[str, Any]:
    """
    Mark doctor confirmation for clinical sepsis with the clinical confirmed_at time as countdown start.
    """
    if confirmed_at:
        try:
            # Parse ISO string or datetime
            c_dt = datetime.fromisoformat(confirmed_at.replace('Z', '+00:00'))
            if c_dt.tzinfo is not None:
                # Convert UTC / offset-aware datetime to local system time to match MySQL DATETIME
                c_dt = c_dt.astimezone()
            start_str = c_dt.strftime('%Y-%m-%d %H:%M:%S')
        except Exception:
            start_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    else:
        start_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    query = """
    INSERT INTO patient_treatment_status (
        hn, acknowledged, acknowledged_at, acknowledged_by,
        doctor_confirmed, countdown_started_at, countdown_duration
    ) VALUES (%s, 1, %s, %s, 1, %s, 3600)
    ON DUPLICATE KEY UPDATE
        acknowledged = 1,
        doctor_confirmed = 1,
        countdown_started_at = VALUES(countdown_started_at),
        acknowledged_by = COALESCE(acknowledged_by, VALUES(acknowledged_by)),
        updated_at = NOW();
    """
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, (hn, start_str, confirmed_by, start_str))
        logger.info(f"Doctor confirmed sepsis centrally for HN {hn} by {confirmed_by} (physician: {physician}, started_at: {start_str})")
        try:
            from .log_service import record_log
            doc_name = physician or confirmed_by
            record_log(
                "Warning",
                f"แพทย์ยืนยันภาวะสงสัย Sepsis (Start 60-Min Bundle Timer): ผู้ป่วย {_format_hn_display(hn)} — แพทย์: {doc_name} | เริ่มจับเวลา 60 นาที เมื่อ {start_str}",
                component="Clinical_Treatment",
                details={
                    "event": "doctor_confirmed_sepsis",
                    "hn": hn,
                    "physician": doc_name,
                    "confirmed_by": confirmed_by,
                    "countdown_started_at": start_str,
                    "countdown_duration_sec": 3600,
                },
            )
        except Exception as log_err:
            logger.error(f"Failed to record doctor confirm log: {log_err}")
        status = await get_treatment_status(hn)
        return status or {
            "hn": hn,
            "acknowledged": True,
            "acknowledged_at": start_str,
            "acknowledged_by": confirmed_by,
            "doctor_confirmed": True,
            "countdown_started_at": start_str,
            "countdown_duration": 3600,
            "treatment_completed": False,
            "sepsis_ruled_out": False,
        }
    except Exception as e:
        logger.error(f"Failed to record doctor confirm for HN {hn}: {e}")
        raise e


async def complete_treatment(
    hn: str,
    completed_by: str = "Nurse/System",
    timeline_json: Optional[str] = None,
    er_note: Optional[str] = None,
    written_by: Optional[str] = None,
) -> Dict[str, Any]:
    """Mark a patient's treatment as completed, then archive to separate table."""
    now = datetime.now()
    now_str = now.strftime('%Y-%m-%d %H:%M:%S')

    query = """
    INSERT INTO patient_treatment_status (
        hn, treatment_completed, treatment_completed_at, treatment_completed_by
    ) VALUES (%s, 1, %s, %s)
    ON DUPLICATE KEY UPDATE
        treatment_completed = 1,
        treatment_completed_at = VALUES(treatment_completed_at),
        treatment_completed_by = VALUES(treatment_completed_by),
        updated_at = NOW();
    """
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, (hn, now_str, completed_by))
        logger.info(f"Marked treatment completed centrally for HN {hn} by {completed_by}")
        status = await get_treatment_status(hn)

        # Record Stage 1: Clinical treatment completed
        try:
            from .log_service import record_log
            hn_clean = str(hn)[2:].strip() if str(hn).upper().startswith("HN") else str(hn).strip()
            hn_display = f"HN {hn_clean}"
            note_clean = str(er_note).strip() if er_note else ""
            author_clean = str(written_by).strip() if written_by else completed_by
            er_suffix = f" | รายละเอียดจากห้องฉุกเฉินโดย {author_clean}: {note_clean}" if note_clean else ""
            log_details = {
                "hn": hn,
                "completed_by": completed_by,
                "completed_at": now_str,
            }
            if note_clean:
                log_details["er_note"] = note_clean
                log_details["written_by"] = author_clean
            record_log(
                "Note",
                f"บันทึกสิ้นสุดการรักษา (Complete 1-Hour Sepsis Bundle): ผู้ป่วย {hn_display} โดย {completed_by}{er_suffix}",
                component="Clinical_Treatment",
                details=log_details,
            )
        except Exception as log_err:
            logger.error(f"Failed to record complete treatment log: {log_err}")

        # Auto-archive: move to treated_patient_archive and remove from active tables
        try:
            await archive_treated_patient(hn, outcome_label="✅ Sepsis Bundle สำเร็จ", timeline_json=timeline_json)
        except Exception as archive_err:
            logger.error(f"Failed to archive treated patient HN {hn}: {archive_err}")

        return status or {
            "hn": hn,
            "treatment_completed": True,
            "treatment_completed_at": now.isoformat(),
            "treatment_completed_by": completed_by,
        }
    except Exception as e:
        logger.error(f"Failed to complete treatment for HN {hn}: {e}")
        raise e

async def rule_out_sepsis(hn: str) -> Dict[str, Any]:
    """Mark sepsis as ruled out for a patient, then archive to separate table."""
    query = """
    INSERT INTO patient_treatment_status (hn, sepsis_ruled_out, doctor_confirmed, countdown_started_at)
    VALUES (%s, 1, 0, NULL)
    ON DUPLICATE KEY UPDATE
        sepsis_ruled_out = 1,
        doctor_confirmed = 0,
        countdown_started_at = NULL,
        updated_at = NOW();
    """
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, (hn,))
        logger.info(f"Marked sepsis ruled out centrally for HN {hn}")
        status = await get_treatment_status(hn)

        # Record Stage 1: Sepsis ruled out
        try:
            from .log_service import record_log
            hn_clean = str(hn)[2:].strip() if str(hn).upper().startswith("HN") else str(hn).strip()
            hn_display = f"HN {hn_clean}"
            record_log(
                "Note",
                f"บันทึกผลการตรวจซ้ำไม่พบ Sepsis (Rule Out): ผู้ป่วย {hn_display}",
                component="Clinical_Treatment",
                details={
                    "hn": hn,
                    "ruled_out_at": datetime.now().isoformat(),
                }
            )
        except Exception as log_err:
            logger.error(f"Failed to record rule out sepsis log: {log_err}")

        # Auto-archive: move to treated_patient_archive and remove from active tables
        try:
            await archive_treated_patient(hn, outcome_label="🟢 Rule Out Sepsis")
        except Exception as archive_err:
            logger.error(f"Failed to archive ruled-out patient HN {hn}: {archive_err}")

        return status or {"hn": hn, "sepsis_ruled_out": True}
    except Exception as e:
        logger.error(f"Failed to rule out sepsis for HN {hn}: {e}")
        raise e

def merge_checklist_json(existing_json: Optional[str], incoming_json: str) -> str:
    """
    REQ-02: Item-level merge of two checklist JSON payloads to prevent Last-Write-Wins
    race conditions when two devices check off different Sepsis Bundle items concurrently.
    - If an item is completed/skipped in existing and pending in incoming -> keep existing.
    - If an item is completed/skipped in incoming -> accept incoming (supports IV Fluid edits).
    """
    if not existing_json:
        return incoming_json
    try:
        existing_phases = json.loads(existing_json)
        incoming_phases = json.loads(incoming_json)
        if not isinstance(existing_phases, list) or not isinstance(incoming_phases, list):
            return incoming_json

        existing_items_by_id: Dict[str, Dict[str, Any]] = {}
        for phase in existing_phases:
            for item in (phase.get("items") or []):
                item_id = item.get("id")
                if item_id:
                    existing_items_by_id[item_id] = item

        merged_phases = []
        for phase in incoming_phases:
            merged_items = []
            for inc_item in (phase.get("items") or []):
                item_id = inc_item.get("id")
                ex_item = existing_items_by_id.get(item_id) if item_id else None
                inc_status = inc_item.get("status", "pending")
                ex_status = ex_item.get("status", "pending") if ex_item else "pending"

                if ex_item and ex_status in ("completed", "skipped") and inc_status == "pending":
                    # Preserve concurrent completion from another device
                    merged_items.append(ex_item)
                else:
                    merged_items.append(inc_item)

            phase_completed = bool(merged_items) and all(
                it.get("status") in ("completed", "skipped") for it in merged_items
            )
            merged_phases.append({
                **phase,
                "isCompleted": phase_completed,
                "items": merged_items,
            })
        return json.dumps(merged_phases, ensure_ascii=False)
    except Exception as e:
        logger.warning(f"merge_checklist_json fallback to incoming: {e}")
        return incoming_json


def merge_timeline_json(existing_json: Optional[str], incoming_json: Optional[str]) -> Optional[str]:
    """REQ-02: Merge timeline event arrays by event id so concurrent events from 2 devices are preserved."""
    if not incoming_json:
        return existing_json
    if not existing_json:
        return incoming_json
    try:
        existing_events = json.loads(existing_json)
        incoming_events = json.loads(incoming_json)
        if not isinstance(existing_events, list) or not isinstance(incoming_events, list):
            return incoming_json

        by_id: Dict[str, Dict[str, Any]] = {}
        order: List[str] = []
        for ev in existing_events:
            eid = str(ev.get("id") or f"{ev.get('timestamp')}_{ev.get('actionText')}")
            by_id[eid] = ev
            order.append(eid)
        for ev in incoming_events:
            eid = str(ev.get("id") or f"{ev.get('timestamp')}_{ev.get('actionText')}")
            if eid not in by_id:
                order.append(eid)
            by_id[eid] = ev  # incoming updates same-id entries (e.g. IV fluid in-place edit)

        merged = [by_id[k] for k in order if k in by_id]
        merged.sort(key=lambda e: str(e.get("timestamp") or ""))
        return json.dumps(merged, ensure_ascii=False)
    except Exception as e:
        logger.warning(f"merge_timeline_json fallback to incoming: {e}")
        return incoming_json


async def update_checklist_json(hn: str, checklist_json: str, timeline_json: Optional[str] = None) -> Dict[str, Any]:
    """Save the serialized checklist JSON using item-level merge without resurrecting archived patients as active."""
    upsert_active_sql = """
    INSERT INTO patient_treatment_status (hn, checklist_json, timeline_json)
    VALUES (%s, %s, %s)
    ON DUPLICATE KEY UPDATE
        checklist_json = VALUES(checklist_json),
        timeline_json = COALESCE(VALUES(timeline_json), timeline_json),
        updated_at = NOW();
    """
    try:
        cached_vn = None
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor(DictCursor) as cur:
                await cur.execute(
                    "SELECT hn, vn, checklist_json, timeline_json FROM patient_treatment_status WHERE hn = %s LIMIT 1;",
                    (hn,),
                )
                active_row = await cur.fetchone()
                if active_row:
                    merged_cl = merge_checklist_json(active_row.get("checklist_json"), checklist_json)
                    merged_tl = merge_timeline_json(active_row.get("timeline_json"), timeline_json)
                    await cur.execute(upsert_active_sql, (hn, merged_cl, merged_tl))
                else:
                    # Only update archive if no active returning ER visit with a newer VN is in cache
                    try:
                        from .scheduler import get_patients_cache
                        cached_p = next((p for p in get_patients_cache() if str(p.get("hn", "")).strip() == hn), None)
                        if cached_p and cached_p.get("vn"):
                            cached_vn = str(cached_p.get("vn")).strip()
                    except Exception:
                        pass

                    await cur.execute(
                        "SELECT id, vn, checklist_json FROM treated_patient_archive WHERE hn = %s ORDER BY id DESC LIMIT 1;",
                        (hn,),
                    )
                    archived_row = await cur.fetchone()
                    archived_vn = str(archived_row.get("vn")).strip() if archived_row and archived_row.get("vn") else None
                    if archived_row and (not cached_vn or not archived_vn or cached_vn == archived_vn):
                        merged_cl = merge_checklist_json(archived_row.get("checklist_json"), checklist_json)
                        await cur.execute(
                            "UPDATE treated_patient_archive SET checklist_json = %s WHERE id = %s;",
                            (merged_cl, archived_row["id"]),
                        )
                    else:
                        await cur.execute(
                            "INSERT INTO patient_treatment_status (hn, vn, checklist_json, timeline_json) VALUES (%s, %s, %s, %s) "
                            "ON DUPLICATE KEY UPDATE vn = COALESCE(VALUES(vn), vn), checklist_json = VALUES(checklist_json), "
                            "timeline_json = COALESCE(VALUES(timeline_json), timeline_json), updated_at = NOW();",
                            (hn, cached_vn, checklist_json, timeline_json),
                        )
        status = await get_treatment_status(hn, vn=cached_vn if not active_row else None)
        return status or {"hn": hn, "checklist_json": checklist_json}
    except Exception as e:
        logger.error(f"Failed to update checklist for HN {hn}: {e}")
        raise e


async def patch_checklist_item(
    hn: str,
    item_id: str,
    status_val: str,
    completed_at: Optional[str] = None,
    completed_by: Optional[str] = None,
    input_value: Optional[str] = None,
    vn: Optional[str] = None,
    fallback_checklist_json: Optional[str] = None,
    timeline_json: Optional[str] = None,
) -> Dict[str, Any]:
    """REQ-02: Atomically patch a single checklist item by item_id without clobbering concurrent edits."""
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor(DictCursor) as cur:
                await cur.execute(
                    "SELECT checklist_json, timeline_json FROM patient_treatment_status WHERE hn = %s LIMIT 1;",
                    (hn,),
                )
                row = await cur.fetchone()
                base_cl_json = (row.get("checklist_json") if row else None) or fallback_checklist_json
                if not base_cl_json:
                    return await get_treatment_status(hn, vn=vn) or {"hn": hn}

                phases = json.loads(base_cl_json)
                if isinstance(phases, list):
                    for phase in phases:
                        for item in (phase.get("items") or []):
                            if item.get("id") == item_id:
                                item["status"] = status_val
                                if completed_at is not None:
                                    item["completedAt"] = completed_at
                                if completed_by is not None:
                                    item["completedBy"] = completed_by
                                if input_value is not None:
                                    item["inputValue"] = input_value
                        items_list = phase.get("items") or []
                        phase["isCompleted"] = bool(items_list) and all(
                            it.get("status") in ("completed", "skipped") for it in items_list
                        )
                updated_cl_json = json.dumps(phases, ensure_ascii=False)
                merged_tl = merge_timeline_json(row.get("timeline_json") if row else None, timeline_json)
                await cur.execute(
                    """
                    INSERT INTO patient_treatment_status (hn, vn, checklist_json, timeline_json)
                    VALUES (%s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        vn = COALESCE(VALUES(vn), vn),
                        checklist_json = VALUES(checklist_json),
                        timeline_json = COALESCE(VALUES(timeline_json), timeline_json),
                        updated_at = NOW();
                    """,
                    (hn, vn, updated_cl_json, merged_tl),
                )
        return await get_treatment_status(hn, vn=vn) or {"hn": hn, "checklist_json": updated_cl_json}
    except Exception as e:
        logger.error(f"Failed to patch checklist item {item_id} for HN {hn}: {e}")
        raise e


async def update_assessment_and_timeline(
    hn: str,
    assessment_schedule_json: Optional[str] = None,
    timeline_json: Optional[str] = None,
    vn: Optional[str] = None,
) -> Dict[str, Any]:
    """REQ-02: Sync Phase 4 assessment schedule and live timeline across concurrent devices."""
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor(DictCursor) as cur:
                await cur.execute(
                    "SELECT timeline_json FROM patient_treatment_status WHERE hn = %s LIMIT 1;",
                    (hn,),
                )
                row = await cur.fetchone()
                merged_tl = merge_timeline_json(row.get("timeline_json") if row else None, timeline_json)
                await cur.execute(
                    """
                    INSERT INTO patient_treatment_status (hn, vn, assessment_schedule_json, timeline_json)
                    VALUES (%s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        vn = COALESCE(VALUES(vn), vn),
                        assessment_schedule_json = COALESCE(VALUES(assessment_schedule_json), assessment_schedule_json),
                        timeline_json = COALESCE(VALUES(timeline_json), timeline_json),
                        updated_at = NOW();
                    """,
                    (hn, vn, assessment_schedule_json, merged_tl),
                )
        return await get_treatment_status(hn, vn=vn) or {"hn": hn}
    except Exception as e:
        logger.error(f"Failed to sync assessment/timeline for HN {hn}: {e}")
        raise e


async def dismiss_single_param_alert(hn: str, vn: Optional[str] = None) -> Dict[str, Any]:
    """REQ-02: Record Single-Parameter (+3) alert dismissal centrally so other devices close it immediately."""
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO patient_treatment_status (hn, vn, single_param_dismissed)
                    VALUES (%s, %s, 1)
                    ON DUPLICATE KEY UPDATE
                        vn = COALESCE(VALUES(vn), vn),
                        single_param_dismissed = 1,
                        updated_at = NOW();
                    """,
                    (hn, vn),
                )
        return await get_treatment_status(hn, vn=vn) or {"hn": hn, "single_param_dismissed": True}
    except Exception as e:
        logger.error(f"Failed to record single-param dismissal for HN {hn}: {e}")
        return {"hn": hn, "single_param_dismissed": True}

async def archive_treated_patient(hn: str, outcome_label: str = "", timeline_json: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    Copy patient visit data + treatment status into treated_patient_archive (rtsas_dashboard),
    then remove the patient from patient_treatment_status (rtsas_dashboard).
    NOTE: patient_visits in sepsis_db is read-only (HOSxP) — we only READ from it, never delete.
    """
    from .services import calculate_news_from_row, format_time_str

    try:
        # 1. Fetch ER patient visit data from HOSxP (read-only)
        visit = None
        if db_pool.pool:
            try:
                async with db_pool.get_connection() as conn:
                    async with conn.cursor(DictCursor) as cur:
                        await cur.execute(
                            """
                            SELECT
                                ov.vn AS vn,
                                ov.hn AS hn,
                                COALESCE(r.vstdate, ov.vstdate) AS vstdate,
                                COALESCE(TIME(r.enter_er_time), o.vsttime, ov.vsttime) AS vsttime,
                                COALESCE(v.sex, p.sex) AS sex,
                                COALESCE(v.age_y, TIMESTAMPDIFF(YEAR, p.birthday, ov.vstdate)) AS age,
                                COALESCE(NULLIF(o.pulse, 0), NULLIF(o.hr, 0)) AS heart_rate,
                                NULLIF(o.bps, 0) AS sbp,
                                NULLIF(o.bpd, 0) AS dbp,
                                NULLIF(o.rr, 0) AS resp_rate,
                                NULLIF(o.temperature, 0) AS temperature,
                                COALESCE(NULLIF(e.o2sat, 0), NULLIF(o.spo2, 0), NULLIF(o.o2sat, 0)) AS spo2,
                                COALESCE(
                                    NULLIF(e.gcs, 0),
                                    NULLIF(CAST(COALESCE(e.gcs_e, 0) + COALESCE(e.gcs_v, 0) + COALESCE(e.gcs_m, 0) AS SIGNED), 0)
                                ) AS gcs,
                                NULLIF(o.bw, 0) AS weight,
                                NULLIF(o.height, 0) AS height,
                                NULLIF(TRIM(COALESCE(NULLIF(TRIM(o.cc), ''), r.er_list)), '') AS chief_complaint
                            FROM ovst ov
                            LEFT JOIN er_regist r ON r.vn = ov.vn
                            LEFT JOIN opdscreen o ON o.vn = ov.vn
                            LEFT JOIN er_nursing_detail e ON e.vn = ov.vn
                            LEFT JOIN vn_stat v ON v.vn = ov.vn
                            LEFT JOIN patient p ON p.hn = ov.hn
                            WHERE ov.hn = %s
                              AND ov.vstdate <= CURDATE()
                              AND (r.vn IS NOT NULL OR e.vn IS NOT NULL OR ov.main_dep = '001' OR ov.cur_dep = '001')
                            ORDER BY COALESCE(r.vstdate, ov.vstdate) DESC, COALESCE(TIME(r.enter_er_time), o.vsttime, ov.vsttime) DESC, ov.vn DESC
                            LIMIT 1;
                            """,
                            (hn,),
                        )
                        visit = await cur.fetchone()
            except Exception as er_err:
                logger.warning(f"HOSxP ER query for archive HN {hn} noted: {er_err}")

        # Fallback to in-memory cache (e.g. simulated patient or offline buffer)
        if not visit:
            try:
                from .scheduler import get_patients_cache
                cached_p = next((p for p in get_patients_cache() if str(p.get("hn", "")).strip() == hn), None)
                if cached_p:
                    visit = dict(cached_p)
            except Exception:
                pass

        if not visit:
            logger.warning(f"Cannot archive HN {hn}: no ER visit record found in HOSxP or cache")
            return None

        # 2. Fetch treatment status from rtsas_dashboard
        t_status = None
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor(DictCursor) as cur:
                await cur.execute(
                    "SELECT * FROM patient_treatment_status WHERE hn = %s LIMIT 1;",
                    (hn,)
                )
                t_status = await cur.fetchone()

        # 3. Calculate NEWS score
        news = calculate_news_from_row(visit)

        # 4. Build archive record
        arrival_date = visit.get("vstdate")
        raw_time = visit.get("vsttime")
        arrival_time_str = None
        if raw_time is not None:
            formatted = format_time_str(raw_time)
            if formatted and formatted != "--:--":
                arrival_time_str = formatted

        archive_data = {
            "hn": hn,
            "vn": visit.get("vn") or (t_status.get("vn") if t_status else None),
            "sex": visit.get("sex"),
            "age": visit.get("age"),
            "chief_complaint": visit.get("chief_complaint"),
            "sbp": visit.get("sbp"),
            "dbp": visit.get("dbp"),
            "heart_rate": visit.get("heart_rate"),
            "resp_rate": visit.get("resp_rate"),
            "temperature": visit.get("temperature"),
            "spo2": visit.get("spo2"),
            "gcs": visit.get("gcs"),
            "weight": visit.get("weight"),
            "height": visit.get("height"),
            "news_score": news.totalScore,
            "risk_level": news.riskLevel,
            "has_single_alert": 1 if news.hasSingleParameterAlert else 0,
            "arrival_date": arrival_date,
            "arrival_time": arrival_time_str,
            "acknowledged_at": t_status.get("acknowledged_at") if t_status else None,
            "acknowledged_by": t_status.get("acknowledged_by") if t_status else None,
            "doctor_confirmed": t_status.get("doctor_confirmed", 0) if t_status else 0,
            "countdown_started_at": t_status.get("countdown_started_at") if t_status else None,
            "countdown_duration": t_status.get("countdown_duration", 3600) if t_status else 3600,
            "treatment_completed": t_status.get("treatment_completed", 0) if t_status else 0,
            "treatment_completed_at": t_status.get("treatment_completed_at") if t_status else None,
            "treatment_completed_by": t_status.get("treatment_completed_by") if t_status else None,
            "sepsis_ruled_out": t_status.get("sepsis_ruled_out", 0) if t_status else 0,
            "checklist_json": t_status.get("checklist_json") if t_status else None,
            "timeline_json": timeline_json,
            "outcome_label": outcome_label,
        }

        # 5. Insert into archive in rtsas_dashboard
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                cols = ", ".join(archive_data.keys())
                placeholders = ", ".join(["%s"] * len(archive_data))
                insert_sql = f"INSERT INTO treated_patient_archive ({cols}) VALUES ({placeholders})"
                await cur.execute(insert_sql, list(archive_data.values()))

                # 6. Remove from patient_treatment_status (rtsas_dashboard only)
                await cur.execute("DELETE FROM patient_treatment_status WHERE hn = %s;", (hn,))

        # Calculate stay duration if arrival_date & arrival_time_str exist
        stay_duration_str = "—"
        stay_minutes = None
        if arrival_date and arrival_time_str:
            try:
                arrival_dt = datetime.fromisoformat(f"{arrival_date}T{arrival_time_str}:00")
                diff = datetime.now() - arrival_dt
                stay_minutes = max(1, round(diff.total_seconds() / 60))
                if stay_minutes >= 60:
                    stay_duration_str = f"{stay_minutes // 60} ชม. {stay_minutes % 60} นาที"
                else:
                    stay_duration_str = f"{stay_minutes} นาที"
            except Exception:
                pass

        # Count completed checklist items if checklist_json exists
        steps_count = 0
        if archive_data.get("checklist_json"):
            try:
                cl = json.loads(archive_data["checklist_json"])
                for phase in cl:
                    for item in phase.get("items", []):
                        if item.get("status") == "completed":
                            steps_count += 1
            except Exception:
                pass

        steps_info = f" | ดำเนินการไป {steps_count} ขั้นตอน" if steps_count > 0 else ""

        # Record Stage 2: Patient archived to Dashboard
        try:
            from .log_service import record_log
            hn_clean = str(hn)[2:].strip() if str(hn).upper().startswith("HN") else str(hn).strip()
            hn_display = f"HN {hn_clean}"
            record_log(
                "Note",
                f"ย้ายข้อมูลผู้ป่วย {hn_display} ลง Dashboard (treated_patient_archive) สำเร็จ — ผลลัพธ์: {outcome_label} | ระยะเวลาใน ER: {stay_duration_str}{steps_info}",
                component="Dashboard_Archive",
                details={
                    "hn": hn,
                    "vn": archive_data.get("vn"),
                    "outcome_label": outcome_label,
                    "arrival_date": str(arrival_date),
                    "arrival_time": arrival_time_str,
                    "stay_duration_minutes": stay_minutes,
                    "completed_steps_count": steps_count,
                    "archive_table": "treated_patient_archive",
                    "archived_at": datetime.now().isoformat(),
                }
            )
        except Exception as log_err:
            logger.error(f"Failed to record archive log: {log_err}")

        logger.info(f"Archived treated patient HN {hn} (outcome: {outcome_label}) to rtsas_dashboard")
        return archive_data

    except Exception as e:
        logger.error(f"Failed to archive patient HN {hn}: {e}")
        raise e


async def get_archived_cases(
    target_date: Optional[str] = None,
    treated_only: bool = False
) -> List[Dict[str, Any]]:
    """
    Fetch archived treated patient cases from treated_patient_archive.
    If target_date is None, uses the most recent date with archived records.
    """
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor(DictCursor) as cur:
                if not target_date:
                    await cur.execute("SELECT MAX(arrival_date) as max_d FROM treated_patient_archive")
                    row = await cur.fetchone()
                    if row and row.get("max_d"):
                        target_date = row["max_d"].strftime("%Y-%m-%d") if hasattr(row["max_d"], 'strftime') else str(row["max_d"])
                    else:
                        return []

                query = "SELECT * FROM treated_patient_archive WHERE arrival_date = %s ORDER BY archived_at DESC"
                await cur.execute(query, (target_date,))
                rows = await cur.fetchall()

                cases = []
                for r in rows:
                    if treated_only and not (r.get("treatment_completed") or r.get("sepsis_ruled_out")):
                        continue

                    # Format time
                    raw_time = r.get("arrival_time")
                    time_str = "--:--"
                    if raw_time:
                        if hasattr(raw_time, 'strftime'):
                            time_str = raw_time.strftime("%H:%M")
                        else:
                            ts = str(raw_time)
                            time_str = ts[:5] if len(ts) >= 5 else ts

                    # Format gender
                    sex_val = str(r.get("sex", "")).strip().lower()
                    if sex_val in ("1", "ชาย", "male", "m"):
                        gender = "ชาย"
                    elif sex_val in ("2", "หญิง", "female", "f"):
                        gender = "หญิง"
                    else:
                        gender = "ไม่ระบุ"

                    # Mask HN
                    hn_raw = str(r.get("hn", ""))
                    digits = "".join(c for c in hn_raw if c.isdigit())
                    masked_hn = f"HN****{digits[-4:]}" if len(digits) > 4 else f"HN****{digits}"

                    cases.append({
                        "id": hn_raw,
                        "masked_hn": masked_hn,
                        "gender": gender,
                        "age": r.get("age") or 0,
                        "news_score": r.get("news_score", 0),
                        "risk_level": r.get("risk_level", "low"),
                        "has_single_alert": bool(r.get("has_single_alert", 0)),
                        "arrival_date": str(r.get("arrival_date", "")),
                        "arrival_time": time_str,
                        "is_treated": True,
                        "treatment_completed": bool(r.get("treatment_completed", 0)),
                        "sepsis_ruled_out": bool(r.get("sepsis_ruled_out", 0)),
                        "treatment_completed_at": _format_dt(r.get("treatment_completed_at")),
                        "treated_by": r.get("treatment_completed_by") or r.get("acknowledged_by") or "ทีมแพทย์/พยาบาล ER",
                        "outcome_label": r.get("outcome_label") or "ปกติ",
                        "chief_complaint": r.get("chief_complaint") or "ไม่ระบุอาการ",
                        "vitals": {
                            "sbp": r.get("sbp"),
                            "dbp": r.get("dbp"),
                            "heart_rate": r.get("heart_rate"),
                            "resp_rate": r.get("resp_rate"),
                            "temperature": r.get("temperature"),
                            "spo2": r.get("spo2"),
                            "gcs": r.get("gcs"),
                        },
                        "checklist_json": r.get("checklist_json"),
                        "timeline_json": r.get("timeline_json"),
                        "archived_at": _format_dt(r.get("archived_at")),
                    })

                return cases
    except Exception as e:
        logger.error(f"Failed to fetch archived cases: {e}")
        return []


async def get_archived_stats() -> Dict[str, Any]:
    """
    Calculate daily statistics from the treated_patient_archive table.
    Returns dates, summary_today, and daily_history.
    """
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor(DictCursor) as cur:
                # Get distinct dates with archived records
                await cur.execute(
                    "SELECT DISTINCT arrival_date as d FROM treated_patient_archive "
                    "WHERE arrival_date IS NOT NULL ORDER BY arrival_date DESC LIMIT 14"
                )
                date_rows = await cur.fetchall()
                dates = []
                for r in date_rows:
                    d = r.get("d")
                    if d:
                        dates.append(d.strftime("%Y-%m-%d") if hasattr(d, 'strftime') else str(d))

                if not dates:
                    return {
                        "dates": [],
                        "summary_today": {
                            "date": datetime.now().strftime("%Y-%m-%d"),
                            "total_cases": 0,
                            "high_risk_cases": 0,
                            "treated_completed": 0,
                            "ruled_out": 0,
                            "active_treating": 0,
                            "compliance_rate": 0.0,
                        },
                        "daily_history": []
                    }

                daily_history = []
                for d_str in dates:
                    await cur.execute(
                        "SELECT COUNT(*) as total, "
                        "SUM(CASE WHEN news_score >= 5 THEN 1 ELSE 0 END) as high_risk, "
                        "SUM(CASE WHEN treatment_completed = 1 THEN 1 ELSE 0 END) as treated, "
                        "SUM(CASE WHEN sepsis_ruled_out = 1 THEN 1 ELSE 0 END) as ruled_out "
                        "FROM treated_patient_archive WHERE arrival_date = %s",
                        (d_str,)
                    )
                    row = await cur.fetchone()
                    total = int(row.get("total", 0) or 0)
                    high_risk = int(row.get("high_risk", 0) or 0)
                    treated = int(row.get("treated", 0) or 0)
                    ruled_out = int(row.get("ruled_out", 0) or 0)

                    compliance_rate = round((treated / high_risk) * 100, 1) if high_risk > 0 else (100.0 if total > 0 else 0.0)

                    daily_history.append({
                        "date": d_str,
                        "total_cases": total,
                        "high_risk_cases": high_risk,
                        "treated_completed": treated,
                        "ruled_out": ruled_out,
                        "active_treating": 0,
                        "compliance_rate": compliance_rate,
                    })

                return {
                    "dates": dates,
                    "summary_today": daily_history[0] if daily_history else {
                        "date": datetime.now().strftime("%Y-%m-%d"),
                        "total_cases": 0,
                        "high_risk_cases": 0,
                        "treated_completed": 0,
                        "ruled_out": 0,
                        "active_treating": 0,
                        "compliance_rate": 0.0,
                    },
                    "daily_history": daily_history,
                }
    except Exception as e:
        logger.error(f"Failed to get archived stats: {e}")
        return {
            "dates": [],
            "summary_today": {
                "date": datetime.now().strftime("%Y-%m-%d"),
                "total_cases": 0,
                "high_risk_cases": 0,
                "treated_completed": 0,
                "ruled_out": 0,
                "active_treating": 0,
                "compliance_rate": 0.0,
            },
            "daily_history": []
        }


async def clear_treated_statuses() -> List[str]:
    """
    Clear/remove all treatment completion records from patient_treatment_status
    and treated_patient_archive where treatment is completed or sepsis ruled out.
    Does NOT touch active treatments (treatment_completed = 0) nor raw patient visits.
    Returns deduplicated list of cleared HNs.
    """
    if not dashboard_pool.pool or getattr(dashboard_pool.pool, '_closed', False):
        logger.warning("Dashboard database pool is not available — skipped clearing patient_treatment_status")
        return []

    query_select = "SELECT hn FROM patient_treatment_status WHERE treatment_completed = 1 OR sepsis_ruled_out = 1;"
    query_delete = "DELETE FROM patient_treatment_status WHERE treatment_completed = 1 OR sepsis_ruled_out = 1;"
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query_select)
                rows = await cur.fetchall()
                cleared_hns = [str(r[0]) for r in rows]
                if cleared_hns:
                    await cur.execute(query_delete)

                # Also clear archived treated cases from treated_patient_archive
                try:
                    await cur.execute("SELECT DISTINCT hn FROM treated_patient_archive;")
                    arch_rows = await cur.fetchall()
                    arch_hns = [str(r[0]) for r in arch_rows if r and r[0]]
                    if arch_hns:
                        cleared_hns.extend(arch_hns)
                    await cur.execute("DELETE FROM treated_patient_archive;")
                except Exception as arch_err:
                    logger.warning(f"Could not clear treated_patient_archive in clear_treated_statuses: {arch_err}")

        unique_cleared_hns = list(dict.fromkeys(cleared_hns))
        logger.info(f"Cleared {len(unique_cleared_hns)} treated records across treatment status and archive: {unique_cleared_hns}")
        return unique_cleared_hns
    except Exception as e:
        logger.warning(f"Could not clear treated statuses from DB: {e}")
        return []


async def clear_previous_day_treatment_statuses() -> List[str]:
    """
    Midnight day-by-day reset: remove active working rows from patient_treatment_status
    whose updated_at is from a previous calendar day (< CURDATE()).
    Preserves treated_patient_archive (14-day historical dashboard) and never touches HOSxP.
    """
    if not dashboard_pool.pool or getattr(dashboard_pool.pool, "_closed", False):
        return []
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT hn FROM patient_treatment_status "
                    "WHERE DATE(COALESCE(updated_at, NOW())) < CURDATE();"
                )
                rows = await cur.fetchall()
                cleared_hns = [str(r[0]).strip() for r in rows if r and r[0]]
                if cleared_hns:
                    await cur.execute(
                        "DELETE FROM patient_treatment_status "
                        "WHERE DATE(COALESCE(updated_at, NOW())) < CURDATE();"
                    )
        if cleared_hns:
            logger.info(
                f"Midnight day-by-day reset: cleared {len(cleared_hns)} previous-day rows from patient_treatment_status: {cleared_hns}"
            )
        return cleared_hns
    except Exception as e:
        logger.warning(f"Could not clear previous-day treatment statuses: {e}")
        return []


async def clear_all_working_treatment_statuses() -> List[str]:
    """
    Manual reset for today's active screen: clear all working rows from patient_treatment_status
    so today's ER visits can be re-fetched cleanly from HOSxP.
    Preserves treated_patient_archive (14-day historical dashboard) and never touches HOSxP.
    """
    if not dashboard_pool.pool or getattr(dashboard_pool.pool, "_closed", False):
        return []
    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT hn FROM patient_treatment_status;")
                rows = await cur.fetchall()
                cleared_hns = [str(r[0]).strip() for r in rows if r and r[0]]
                if cleared_hns:
                    await cur.execute("DELETE FROM patient_treatment_status;")
        logger.info(
            f"Manual daily reset: cleared {len(cleared_hns)} working rows from patient_treatment_status (archive preserved)."
        )
        return cleared_hns
    except Exception as e:
        logger.warning(f"Could not clear working treatment statuses: {e}")
        return []


async def set_avpu_assessment(
    hn: str,
    avpu: str,
    vn: Optional[str] = None,
    current_gcs: Optional[int] = None,
    supplemental_oxygen: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Record nurse AVPU assessment (A, V, P, U) for a patient in rtsas_dashboard.
    avpu: 'A', 'V', 'P', or 'U'
    status: 'confirmed_alert' if (avpu == 'A' and current_gcs == 15) else 'assessed'
    """
    now = datetime.now()
    now_str = now.strftime('%Y-%m-%d %H:%M:%S')
    avpu_status = 'confirmed_alert' if (avpu == 'A' and current_gcs == 15) else 'assessed'

    if supplemental_oxygen is not None:
        o2_val = 1 if supplemental_oxygen else 0
        query = """
        INSERT INTO patient_treatment_status (
            hn, vn, avpu_status, assessed_avpu, avpu_assessed_at, recorded_gcs, supplemental_oxygen
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            avpu_status = VALUES(avpu_status),
            assessed_avpu = VALUES(assessed_avpu),
            avpu_assessed_at = VALUES(avpu_assessed_at),
            recorded_gcs = VALUES(recorded_gcs),
            supplemental_oxygen = VALUES(supplemental_oxygen),
            updated_at = NOW();
        """
        params = (hn, vn, avpu_status, avpu, now_str, current_gcs, o2_val)
    else:
        query = """
        INSERT INTO patient_treatment_status (
            hn, vn, avpu_status, assessed_avpu, avpu_assessed_at, recorded_gcs
        ) VALUES (%s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            avpu_status = VALUES(avpu_status),
            assessed_avpu = VALUES(assessed_avpu),
            avpu_assessed_at = VALUES(avpu_assessed_at),
            recorded_gcs = VALUES(recorded_gcs),
            updated_at = NOW();
        """
        params = (hn, vn, avpu_status, avpu, now_str, current_gcs)

    try:
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, params)
        logger.info(f"Recorded AVPU assessment for HN {hn}: {avpu} ({avpu_status})")
        try:
            import time as _time
            from .log_service import record_log
            from .services import calculate_news_from_row, build_research_evaluation_audit
            from .scheduler import get_patients_cache
            avpu_score = 0 if avpu == "A" else 3
            o2_text = (
                f" | O₂: {'ใช้ออกซิเจนเสริม (+2)' if supplemental_oxygen else 'Room Air (0)'}"
                if supplemental_oxygen is not None
                else ""
            )
            research_extra: Dict[str, Any] = {}
            cached_p = next((p for p in get_patients_cache() if str(p.get("hn", "")).strip() == str(hn).strip()), None)
            if cached_p:
                t0 = _time.perf_counter()
                eval_row = {
                    **cached_p,
                    "assessed_avpu": avpu,
                    "avpu_status": avpu_status,
                    **({"supplemental_oxygen": supplemental_oxygen} if supplemental_oxygen is not None else {}),
                }
                re_news = calculate_news_from_row(eval_row)
                dur_ms = round((_time.perf_counter() - t0) * 1000, 2) or 0.35
                research_extra = build_research_evaluation_audit(
                    hn=hn,
                    vn=vn or cached_p.get("vn"),
                    input_vitals=eval_row,
                    news_res=re_news,
                    calc_completed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                    calc_duration_ms=dur_ms,
                )
            record_log(
                "Warning" if (avpu != "A" or research_extra.get("alert_status") in ("TRIGGERED_SEPSIS_ALERT", "TRIGGERED_SINGLE_PARAM_3")) else "Note",
                f"ประเมินระดับความรู้สึกตัว (AVPU Assessment): ผู้ป่วย {_format_hn_display(hn)} — AVPU = {avpu} (+{avpu_score} คะแนน){o2_text}",
                component="Clinical_Treatment",
                details={
                    "event": "avpu_assessed",
                    "hn": hn,
                    "vn": vn,
                    "avpu": avpu,
                    "avpu_score": avpu_score,
                    "gcs": current_gcs,
                    "supplemental_oxygen": supplemental_oxygen,
                    "assessed_at": now_str,
                    **research_extra,
                },
            )
        except Exception as log_err:
            logger.error(f"Failed to record AVPU assessment log: {log_err}")
        status = await get_treatment_status(hn)
        return status or {
            "hn": hn,
            "avpu_status": avpu_status,
            "assessed_avpu": avpu,
            "avpu_assessed_at": now.isoformat(),
            "recorded_gcs": current_gcs,
            **({"supplemental_oxygen": supplemental_oxygen} if supplemental_oxygen is not None else {}),
        }
    except Exception as e:
        logger.error(f"Error recording AVPU assessment for HN {hn}: {e}")
        return {}


async def toggle_oxygen_supplementation(hn: str, supplemental_oxygen: bool, vn: Optional[str] = None) -> Dict[str, Any]:
    """
    Update supplemental oxygen status for a patient in rtsas_dashboard.
    """
    query = """
    INSERT INTO patient_treatment_status (
        hn, vn, supplemental_oxygen
    ) VALUES (%s, %s, %s)
    ON DUPLICATE KEY UPDATE
        supplemental_oxygen = VALUES(supplemental_oxygen),
        updated_at = NOW();
    """
    try:
        val = 1 if supplemental_oxygen else 0
        async with dashboard_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, (hn, vn, val))
        logger.info(f"Updated supplemental oxygen for HN {hn}: {supplemental_oxygen}")
        try:
            import time as _time
            from .log_service import record_log
            from .services import calculate_news_from_row, build_research_evaluation_audit
            from .scheduler import get_patients_cache
            o2_label = (
                "ใช้ออกซิเจนเสริม (+2 คะแนน)"
                if supplemental_oxygen
                else "ไม่ใช้ออกซิเจนเสริม / Room Air (0 คะแนน)"
            )
            research_extra: Dict[str, Any] = {}
            cached_p = next((p for p in get_patients_cache() if str(p.get("hn", "")).strip() == str(hn).strip()), None)
            if cached_p:
                t0 = _time.perf_counter()
                eval_row = {**cached_p, "supplemental_oxygen": supplemental_oxygen}
                re_news = calculate_news_from_row(eval_row)
                dur_ms = round((_time.perf_counter() - t0) * 1000, 2) or 0.35
                research_extra = build_research_evaluation_audit(
                    hn=hn,
                    vn=vn or cached_p.get("vn"),
                    input_vitals=eval_row,
                    news_res=re_news,
                    calc_completed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                    calc_duration_ms=dur_ms,
                )
            record_log(
                "Warning" if research_extra.get("alert_status") in ("TRIGGERED_SEPSIS_ALERT", "TRIGGERED_SINGLE_PARAM_3") else "Note",
                f"บันทึกสถานะออกซิเจนเสริม (Supplemental O₂): ผู้ป่วย {_format_hn_display(hn)} — {o2_label}",
                component="Clinical_Treatment",
                details={
                    "event": "oxygen_status_updated",
                    "hn": hn,
                    "vn": vn,
                    "supplemental_oxygen": supplemental_oxygen,
                    "o2_score": 2 if supplemental_oxygen else 0,
                    "updated_at": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    **research_extra,
                },
            )
        except Exception as log_err:
            logger.error(f"Failed to record oxygen status log: {log_err}")
        status = await get_treatment_status(hn)
        return status or {
            "hn": hn,
            "supplemental_oxygen": supplemental_oxygen,
        }
    except Exception as e:
        logger.error(f"Error updating supplemental oxygen for HN {hn}: {e}")
        return {}

