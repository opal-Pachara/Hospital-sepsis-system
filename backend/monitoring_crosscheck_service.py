"""
monitoring_crosscheck_service.py

Real-Time 3-Tier Cross-Check Engine & Monitoring State for RTSAS.
Runs in memory on every 10-second scheduler cycle to verify:
  1. Data Parity Cross-Check: Raw HOSxP rows <-> API /api/patients cache (100% parity)
  2. Engine Accuracy Cross-Check: Independent NEWS 2012 reference verifier <-> API NEWSResult
  3. Alert Delivery Cross-Check: Backend triggered alerts <-> Frontend 'alert_displayed_to_user' receipts (<= 10s SLA)

Writes to timestamp_logs.db (component='Cross_Check') strictly in Event-Driven mode
(only when a new MISMATCH, DELIVERY_TIMEOUT_OVER_10S, or on-demand Audit Snapshot occurs)
to preserve SQLite performance.
"""

import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .data_integrity_service import SLA_FETCH_LIMIT_MS, SOURCE_TABLES_LABEL
from .treatment_service import resolve_treatment_status_for_visit

# ---------------------------------------------------------------------------
# In-memory Real-Time State (thread-safe single-process asyncio)
# ---------------------------------------------------------------------------

_alert_dispatch_registry: Dict[str, Dict[str, Any]] = {}
_latest_crosscheck_state: Optional[Dict[str, Any]] = None
_logged_anomaly_signatures: set[str] = set()

PARITY_FIELDS: Tuple[str, ...] = (
    "sbp",
    "dbp",
    "resp_rate",
    "heart_rate",
    "temperature",
    "spo2",
    "gcs",
)


def reset_crosscheck_state() -> None:
    """Clear in-memory cross-check state (used on midnight reset and in unit tests)."""
    global _alert_dispatch_registry, _latest_crosscheck_state, _logged_anomaly_signatures
    _alert_dispatch_registry = {}
    _latest_crosscheck_state = None
    _logged_anomaly_signatures = set()


def get_latest_crosscheck_state() -> Optional[Dict[str, Any]]:
    """Return the most recent in-memory Real-Time Cross-Check snapshot."""
    return _latest_crosscheck_state


def _sf(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _si(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return None


def _pick(row: Dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in row and row[k] is not None and row[k] != "":
            return row[k]
    return None


# ---------------------------------------------------------------------------
# Independent Shadow NEWS 2012 Reference Verifier (Decoupled from services.py)
# ---------------------------------------------------------------------------

def _ref_rr(v: float) -> int:
    if v <= 8:
        return 3
    if v <= 11:
        return 1
    if v <= 20:
        return 0
    if v <= 24:
        return 2
    return 3


def _ref_spo2(v: float) -> int:
    if v <= 91:
        return 3
    if v <= 93:
        return 2
    if v <= 95:
        return 1
    return 0


def _ref_temp(v: float) -> int:
    if v <= 35.0:
        return 3
    if v <= 36.0:
        return 1
    if v <= 38.0:
        return 0
    if v <= 39.0:
        return 1
    return 2


def _ref_sbp(v: float) -> int:
    if v <= 90:
        return 3
    if v <= 100:
        return 2
    if v <= 110:
        return 1
    if v <= 219:
        return 0
    return 3


def _ref_hr(v: float) -> int:
    if v <= 40:
        return 3
    if v <= 50:
        return 1
    if v <= 90:
        return 0
    if v <= 110:
        return 1
    if v <= 130:
        return 2
    return 3


def independent_news_reference_check(
    row: Dict[str, Any],
    treatment_status: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Completely independent NEWS 2012 reference calculation used to cross-check
    services.calculate_news_from_row without sharing its code path.
    """
    t_st = treatment_status or {}
    rr = _sf(_pick(row, "resp_rate", "rr"))
    spo2 = _sf(_pick(row, "spo2", "o2sat"))
    temp = _sf(row.get("temperature"))
    sbp = _sf(_pick(row, "sbp", "bps"))
    hr = _sf(_pick(row, "heart_rate", "pulse"))
    gcs = _si(row.get("gcs"))

    # Merge nurse-assessed AVPU / O2 matching build_patient_list GCS-change semantics
    assessed_avpu = row.get("assessed_avpu")
    avpu_status = row.get("avpu_status")
    supp_o2 = row.get("supplemental_oxygen")

    if t_st:
        if t_st.get("assessed_avpu") is not None:
            assessed_avpu = t_st["assessed_avpu"]
        if t_st.get("avpu_status") is not None:
            avpu_status = t_st["avpu_status"]
        if t_st.get("supplemental_oxygen") is not None:
            supp_o2 = t_st["supplemental_oxygen"]
        rec_gcs = t_st.get("recorded_gcs")
        if rec_gcs is not None and gcs is not None and gcs != rec_gcs:
            if gcs == 15:
                assessed_avpu = "A"
                avpu_status = "confirmed_alert"
            else:
                assessed_avpu = None
                avpu_status = "unassessed"

    is_o2_assessed = supp_o2 is not None
    is_supp_o2 = bool(supp_o2 in (1, True, "1", "Y", "y", "supplemental")) if is_o2_assessed else False

    avpu_confirmed = False
    chosen_avpu: Optional[str] = None
    if assessed_avpu in ("A", "V", "P", "U"):
        avpu_confirmed = True
        chosen_avpu = str(assessed_avpu)
    elif gcs == 15 or avpu_status == "confirmed_alert":
        avpu_confirmed = True
        chosen_avpu = "A"

    # Rule: Missing any of the 5 core numeric vitals strictly blocks calculation
    missing_core = [
        name
        for name, val in (
            ("resp_rate", rr),
            ("spo2", spo2),
            ("temperature", temp),
            ("sbp", sbp),
            ("heart_rate", hr),
        )
        if val is None
    ]
    if missing_core:
        return {
            "totalScore": 0,
            "riskLevel": "incomplete",
            "isComplete": False,
            "hasSingleParameterAlert": False,
            "calculation_blocked": True,
            "completeness_status": "INCOMPLETE_MISSING_VITALS",
            "expected_alert_status": "BLOCKED_INCOMPLETE",
        }

    # Sum the 5 core vitals
    scores = [
        _ref_rr(rr),      # type: ignore[arg-type]
        _ref_spo2(spo2),  # type: ignore[arg-type]
        _ref_temp(temp),  # type: ignore[arg-type]
        _ref_sbp(sbp),    # type: ignore[arg-type]
        _ref_hr(hr),      # type: ignore[arg-type]
    ]
    total = sum(scores)
    has_single = any(s == 3 for s in scores)

    if is_o2_assessed and is_supp_o2:
        total += 2

    if avpu_confirmed:
        avpu_sc = 0 if chosen_avpu == "A" else 3
        total += avpu_sc
        if avpu_sc == 3:
            has_single = True

    is_finished = bool(
        t_st.get("treatment_completed")
        or t_st.get("sepsis_ruled_out")
        or t_st.get("is_archived")
    )

    if not avpu_confirmed:
        if total >= 5:
            risk_level = "high"
            has_single_out = True
            calc_blocked = False
        else:
            risk_level = "incomplete"
            has_single_out = has_single
            calc_blocked = True
        is_complete = False
        comp_status = "INCOMPLETE_PENDING_AVPU_O2"
    elif not is_o2_assessed:
        if total >= 5:
            risk_level = "high"
            has_single_out = True
            calc_blocked = False
        elif total in (3, 4):
            risk_level = "incomplete"
            has_single_out = has_single
            calc_blocked = True
        else:
            risk_level = "low"
            has_single_out = has_single
            calc_blocked = False
        is_complete = False
        comp_status = "INCOMPLETE_PENDING_AVPU_O2"
    else:
        if total >= 7:
            risk_level = "high"
        elif total >= 5:
            risk_level = "medium"
        elif has_single:
            risk_level = "low_medium"
        else:
            risk_level = "low"
        has_single_out = has_single
        calc_blocked = False
        is_complete = True
        comp_status = "COMPLETE"

    if is_finished:
        expected_alert = "SUPPRESSED_ALREADY_TREATED"
    elif risk_level == "high" or total >= 5:
        expected_alert = "TRIGGERED_SEPSIS_ALERT"
    elif has_single_out and not calc_blocked:
        expected_alert = "TRIGGERED_SINGLE_PARAM_3"
    elif calc_blocked or risk_level == "incomplete":
        expected_alert = "BLOCKED_INCOMPLETE"
    else:
        expected_alert = "NO_ALERT_LOW_RISK"

    return {
        "totalScore": total,
        "riskLevel": risk_level,
        "isComplete": is_complete,
        "hasSingleParameterAlert": has_single_out,
        "calculation_blocked": calc_blocked,
        "completeness_status": comp_status,
        "expected_alert_status": expected_alert,
    }


# ---------------------------------------------------------------------------
# Alert Dispatch & Frontend Display Receipt Reconciliation
# ---------------------------------------------------------------------------

def _alert_key(hn: str, vn: Optional[str], alert_type: str) -> str:
    return f"{str(hn).strip()}|{str(vn or '').strip()}|{alert_type}"


def register_alert_dispatch(
    hn: str,
    vn: Optional[str],
    alert_type: str,
    news_score: int,
    expected_alert_status: str,
    dispatched_at: Optional[str] = None,
    dispatched_mono: Optional[float] = None,
) -> Dict[str, Any]:
    """Record when the backend triggers/broadcasts an alert for a patient visit."""
    key = _alert_key(hn, vn, alert_type)
    existing = _alert_dispatch_registry.get(key)
    if existing and existing.get("news_score") == news_score:
        return existing

    now_iso = dispatched_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    now_mono = dispatched_mono if dispatched_mono is not None else time.monotonic()
    entry = {
        "key": key,
        "hn": str(hn).strip(),
        "vn": str(vn or "").strip() or None,
        "alert_type": alert_type,
        "news_score": int(news_score),
        "expected_alert_status": expected_alert_status,
        "dispatched_at": now_iso,
        "dispatched_mono": now_mono,
        "displayed": False,
        "displayed_at": None,
        "displayed_mono": None,
        "delivery_latency_ms": None,
        "alert_message_shown": None,
    }
    _alert_dispatch_registry[key] = entry
    return entry


def record_alert_display_receipt(
    details: Dict[str, Any],
    received_mono: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """
    Reconcile a frontend 'alert_displayed_to_user' receipt against the backend dispatch registry.
    Called in O(1) from POST /api/logs/event without blocking.
    """
    if not isinstance(details, dict):
        return None
    hn = str(details.get("hn") or "").strip()
    if not hn:
        return None

    vn = str(details.get("vn") or "").strip() or None
    raw_type = str(details.get("alert_type") or "").strip()
    alert_status = str(details.get("alert_status") or "").strip()

    if raw_type in ("sepsis_alert", "single_param_alert"):
        alert_type = raw_type
    elif alert_status == "TRIGGERED_SINGLE_PARAM_3":
        alert_type = "single_param_alert"
    elif alert_status == "TRIGGERED_SEPSIS_ALERT":
        alert_type = "sepsis_alert"
    else:
        return None

    now_mono = received_mono if received_mono is not None else time.monotonic()
    displayed_at = str(details.get("displayed_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3])

    # Match exact HN+VN first, fallback to HN+alert_type if VN omitted by client
    key = _alert_key(hn, vn, alert_type)
    entry = _alert_dispatch_registry.get(key)
    if entry is None:
        for cand in _alert_dispatch_registry.values():
            if cand["hn"] == hn and cand["alert_type"] == alert_type:
                entry = cand
                break

    if entry is None:
        entry = {
            "key": key,
            "hn": hn,
            "vn": vn,
            "alert_type": alert_type,
            "news_score": int(details.get("news_score") or 0),
            "expected_alert_status": alert_status or (
                "TRIGGERED_SEPSIS_ALERT" if alert_type == "sepsis_alert" else "TRIGGERED_SINGLE_PARAM_3"
            ),
            "dispatched_at": displayed_at,
            "dispatched_mono": now_mono,
            "displayed": True,
            "displayed_at": displayed_at,
            "displayed_mono": now_mono,
            "delivery_latency_ms": 0.0,
            "alert_message_shown": details.get("alert_message_shown"),
        }
        _alert_dispatch_registry[key] = entry
        return entry

    if not entry.get("displayed"):
        latency_ms = max(0.0, round((now_mono - float(entry["dispatched_mono"])) * 1000, 1))
        entry["displayed"] = True
        entry["displayed_at"] = displayed_at
        entry["displayed_mono"] = now_mono
        entry["delivery_latency_ms"] = latency_ms
        entry["alert_message_shown"] = details.get("alert_message_shown")
    return entry


# ---------------------------------------------------------------------------
# Real-Time 3-Pair Cross-Check Engine
# ---------------------------------------------------------------------------

def _values_equal(a: Any, b: Any) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    fa, fb = _sf(a), _sf(b)
    if fa is not None and fb is not None:
        return abs(fa - fb) < 1e-6
    return str(a).strip() == str(b).strip()


def run_realtime_crosscheck(
    raw_rows: List[Dict[str, Any]],
    built_patients: List[Dict[str, Any]],
    treatment_statuses: Optional[Dict[str, Any]] = None,
    fetch_meta: Optional[Dict[str, Any]] = None,
    active_ws_clients: int = 0,
    record_anomalies: bool = True,
    now_mono: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Execute Real-Time Cross-Check across all 3 pairs:
      1. HOSxP Raw Rows <-> API /api/patients Built Cache (Data Parity)
      2. API NEWS Result <-> Independent NEWS 2012 Reference Checker (Engine Accuracy)
      3. Backend Triggered Alerts <-> Frontend Display Receipts (Alert Delivery <= 10s)
    """
    global _latest_crosscheck_state
    checked_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    mono_now = now_mono if now_mono is not None else time.monotonic()
    f_meta = fetch_meta or {}
    fetch_ms = round(float(f_meta.get("fetch_duration_ms") or 0.0), 2)
    within_10s = fetch_ms <= SLA_FETCH_LIMIT_MS

    # Deduplicate raw rows strictly 1 latest visit per HN (matching scheduler)
    dedup_raw: Dict[str, Dict[str, Any]] = {}
    for r in raw_rows:
        hn = str(r.get("hn", "") or "").strip()
        if hn and hn not in dedup_raw:
            dedup_raw[hn] = r

    api_by_hn: Dict[str, Dict[str, Any]] = {}
    for p in built_patients:
        hn = str(p.get("hn", "") or "").strip()
        if hn and hn not in api_by_hn:
            api_by_hn[hn] = p

    all_hns = list(dedup_raw.keys())
    for hn in api_by_hn.keys():
        if hn not in dedup_raw:
            all_hns.append(hn)

    patient_checks: List[Dict[str, Any]] = []
    parity_match_count = 0
    parity_mismatch_count = 0
    engine_pass_count = 0
    engine_mismatch_count = 0

    complete_count = 0
    pending_avpu_o2_count = 0
    blocked_missing_vitals_count = 0

    alerts_triggered_count = 0
    alerts_delivered_within_10s = 0
    alerts_delivered_slow = 0
    alerts_pending_display = 0
    alerts_timeout_over_10s = 0
    alerts_no_client_online = 0
    delivery_latencies_ms: List[float] = []

    new_anomalies_to_log: List[Dict[str, Any]] = []

    for hn in all_hns:
        raw = dedup_raw.get(hn)
        api_item = api_by_hn.get(hn)
        vn = str((raw or api_item or {}).get("vn") or "").strip() or None
        t_st = resolve_treatment_status_for_visit(treatment_statuses, hn, vn) or {}

        # ── Pair 1: Data Parity (HOSxP <-> API Cache) ──
        parity_diffs: List[str] = []
        if raw is None:
            parity_diffs.append("พบใน API Cache แต่ไม่พบใน HOSxP ล่าสุด")
        elif api_item is None:
            parity_diffs.append("พบใน HOSxP แต่ตกหล่นจาก API Cache")
        else:
            raw_vn = str(raw.get("vn") or "").strip() or None
            api_vn = str(api_item.get("vn") or "").strip() or None
            if raw_vn != api_vn:
                parity_diffs.append(f"VN ไม่ตรงกัน (HOSxP={raw_vn} vs API={api_vn})")
            raw_map = {
                "sbp": _sf(_pick(raw, "sbp", "bps")),
                "dbp": _sf(_pick(raw, "dbp", "bpd")),
                "resp_rate": _sf(_pick(raw, "resp_rate", "rr")),
                "heart_rate": _sf(_pick(raw, "heart_rate", "pulse")),
                "temperature": _sf(raw.get("temperature")),
                "spo2": _sf(_pick(raw, "spo2", "o2sat")),
                "gcs": _si(raw.get("gcs")),
            }
            for field in PARITY_FIELDS:
                if not _values_equal(raw_map[field], api_item.get(field)):
                    parity_diffs.append(f"{field}: HOSxP={raw_map[field]} ≠ API={api_item.get(field)}")

        parity_status = "MATCH" if len(parity_diffs) == 0 else "MISMATCH"
        if parity_status == "MATCH":
            parity_match_count += 1
        else:
            parity_mismatch_count += 1

        # ── Pair 2: Engine Accuracy (API NEWS <-> Independent Verifier) ──
        ref = independent_news_reference_check(raw or api_item or {}, t_st)
        api_news = (api_item or {}).get("news_result") or {}
        api_score = int(api_news.get("totalScore", 0) or 0)
        api_risk = str(api_news.get("riskLevel", "incomplete") or "incomplete")
        api_complete = bool(api_news.get("isComplete", False))
        api_single = bool(api_news.get("hasSingleParameterAlert", False))

        engine_diffs: List[str] = []
        if api_item is None:
            engine_diffs.append("ไม่มีผล NEWS ใน API Cache")
        else:
            if api_score != ref["totalScore"]:
                engine_diffs.append(f"NEWS Score: API={api_score} ≠ Ref={ref['totalScore']}")
            if api_risk != ref["riskLevel"]:
                engine_diffs.append(f"Risk Level: API={api_risk} ≠ Ref={ref['riskLevel']}")
            if api_complete != ref["isComplete"]:
                engine_diffs.append(f"isComplete: API={api_complete} ≠ Ref={ref['isComplete']}")
            if api_single != ref["hasSingleParameterAlert"]:
                engine_diffs.append(f"singleParamAlert: API={api_single} ≠ Ref={ref['hasSingleParameterAlert']}")

        engine_status = "PASS" if len(engine_diffs) == 0 else "MISMATCH"
        if engine_status == "PASS":
            engine_pass_count += 1
        else:
            engine_mismatch_count += 1

        # Completeness summary counts
        comp_st = ref["completeness_status"]
        if comp_st == "COMPLETE":
            complete_count += 1
        elif comp_st == "INCOMPLETE_MISSING_VITALS":
            blocked_missing_vitals_count += 1
        else:
            pending_avpu_o2_count += 1

        # ── Pair 3: Alert Delivery (Triggered <-> Displayed on UI) ──
        exp_alert = ref["expected_alert_status"]
        delivery_status = "NOT_APPLICABLE"
        delivery_latency_ms: Optional[float] = None
        dispatched_at: Optional[str] = None
        displayed_at: Optional[str] = None

        if exp_alert in ("TRIGGERED_SEPSIS_ALERT", "TRIGGERED_SINGLE_PARAM_3"):
            alerts_triggered_count += 1
            alert_type = "sepsis_alert" if exp_alert == "TRIGGERED_SEPSIS_ALERT" else "single_param_alert"
            disp = register_alert_dispatch(
                hn=hn,
                vn=vn,
                alert_type=alert_type,
                news_score=ref["totalScore"],
                expected_alert_status=exp_alert,
                dispatched_mono=mono_now,
            )
            dispatched_at = disp.get("dispatched_at")
            if disp.get("displayed"):
                displayed_at = disp.get("displayed_at")
                delivery_latency_ms = disp.get("delivery_latency_ms")
                if delivery_latency_ms is not None:
                    delivery_latencies_ms.append(float(delivery_latency_ms))
                if delivery_latency_ms is not None and delivery_latency_ms > SLA_FETCH_LIMIT_MS:
                    delivery_status = "DELIVERED_SLOW_OVER_10S"
                    alerts_delivered_slow += 1
                else:
                    delivery_status = "DELIVERED_WITHIN_10S"
                    alerts_delivered_within_10s += 1
            else:
                elapsed_ms = max(0.0, round((mono_now - float(disp["dispatched_mono"])) * 1000, 1))
                delivery_latency_ms = elapsed_ms
                # Check if already acknowledged in rtsas_dashboard (counted as confirmed receipt)
                if t_st.get("acknowledged") or t_st.get("doctor_confirmed") or (
                    alert_type == "single_param_alert" and t_st.get("single_param_dismissed")
                ):
                    delivery_status = "DELIVERED_WITHIN_10S"
                    displayed_at = t_st.get("acknowledged_at") or t_st.get("updated_at")
                    alerts_delivered_within_10s += 1
                elif active_ws_clients <= 0:
                    delivery_status = "NO_WS_CLIENT_ONLINE"
                    alerts_no_client_online += 1
                elif elapsed_ms > SLA_FETCH_LIMIT_MS:
                    delivery_status = "DELIVERY_TIMEOUT_OVER_10S"
                    alerts_timeout_over_10s += 1
                else:
                    delivery_status = "PENDING_DISPLAY"
                    alerts_pending_display += 1
        elif exp_alert == "SUPPRESSED_ALREADY_TREATED":
            delivery_status = "SUPPRESSED_ALREADY_TREATED"
        elif exp_alert == "BLOCKED_INCOMPLETE":
            delivery_status = "BLOCKED_INCOMPLETE"

        has_issue = (
            parity_status != "MATCH"
            or engine_status != "PASS"
            or delivery_status in ("DELIVERY_TIMEOUT_OVER_10S", "DELIVERED_SLOW_OVER_10S")
        )

        patient_record = {
            "hn": hn,
            "vn": vn,
            "parity_status": parity_status,
            "parity_diffs": parity_diffs,
            "completeness_status": comp_st,
            "calculation_blocked": ref["calculation_blocked"],
            "api_news_score": api_score,
            "ref_news_score": ref["totalScore"],
            "api_risk_level": api_risk,
            "ref_risk_level": ref["riskLevel"],
            "engine_status": engine_status,
            "engine_diffs": engine_diffs,
            "expected_alert_status": exp_alert,
            "delivery_status": delivery_status,
            "dispatched_at": dispatched_at,
            "displayed_at": displayed_at,
            "delivery_latency_ms": delivery_latency_ms,
            "has_issue": has_issue,
        }
        patient_checks.append(patient_record)

        if has_issue and record_anomalies:
            sig = f"{hn}|{vn}|{parity_status}|{engine_status}|{delivery_status}"
            if sig not in _logged_anomaly_signatures:
                _logged_anomaly_signatures.add(sig)
                new_anomalies_to_log.append(patient_record)

    total_checked = len(all_hns)
    data_parity_pct = round((parity_match_count / total_checked) * 100, 2) if total_checked > 0 else 100.0
    engine_accuracy_pct = round((engine_pass_count / total_checked) * 100, 2) if total_checked > 0 else 100.0
    avg_delivery_ms = (
        round(sum(delivery_latencies_ms) / len(delivery_latencies_ms), 1)
        if delivery_latencies_ms
        else None
    )

    if parity_mismatch_count > 0 or engine_mismatch_count > 0:
        overall_status = "MISMATCH"
    elif alerts_timeout_over_10s > 0 or alerts_delivered_slow > 0 or not within_10s:
        overall_status = "WARNING"
    else:
        overall_status = "HEALTHY"

    state = {
        "checked_at": checked_at,
        "overall_status": overall_status,
        "fetch_duration_ms": fetch_ms,
        "within_10s_sla": within_10s,
        "source_tables": f_meta.get("source_tables") or SOURCE_TABLES_LABEL,
        "active_ws_clients": active_ws_clients,
        "summary": {
            "total_patients": total_checked,
            "parity_match_count": parity_match_count,
            "parity_mismatch_count": parity_mismatch_count,
            "data_parity_pct": data_parity_pct,
            "engine_pass_count": engine_pass_count,
            "engine_mismatch_count": engine_mismatch_count,
            "engine_accuracy_pct": engine_accuracy_pct,
            "complete_count": complete_count,
            "pending_avpu_o2_count": pending_avpu_o2_count,
            "blocked_missing_vitals_count": blocked_missing_vitals_count,
            "alerts_triggered_count": alerts_triggered_count,
            "alerts_delivered_within_10s": alerts_delivered_within_10s,
            "alerts_delivered_slow": alerts_delivered_slow,
            "alerts_pending_display": alerts_pending_display,
            "alerts_timeout_over_10s": alerts_timeout_over_10s,
            "alerts_no_client_online": alerts_no_client_online,
            "avg_delivery_latency_ms": avg_delivery_ms,
        },
        "patient_checks": patient_checks,
    }
    _latest_crosscheck_state = state

    # Event-Driven logging: only write to SQLite when a NEW mismatch or delivery timeout occurs
    if new_anomalies_to_log and record_anomalies:
        try:
            from .log_service import record_log

            for rec in new_anomalies_to_log:
                issue_tags: List[str] = []
                if rec["parity_status"] != "MATCH":
                    issue_tags.append("DATA_PARITY_MISMATCH")
                if rec["engine_status"] != "PASS":
                    issue_tags.append("ENGINE_SCORE_MISMATCH")
                if rec["delivery_status"] == "DELIVERY_TIMEOUT_OVER_10S":
                    issue_tags.append("ALERT_DELIVERY_TIMEOUT_OVER_10S")
                elif rec["delivery_status"] == "DELIVERED_SLOW_OVER_10S":
                    issue_tags.append("ALERT_DELIVERY_SLOW_OVER_10S")

                level = "ERROR" if ("DATA_PARITY_MISMATCH" in issue_tags or "ENGINE_SCORE_MISMATCH" in issue_tags) else "Warning"
                record_log(
                    level=level,
                    message=(
                        f"Real-Time Cross-Check [{', '.join(issue_tags)}] HN {rec['hn']} (VN: {rec['vn'] or '-'}): "
                        f"Parity={rec['parity_status']}, Engine={rec['engine_status']} "
                        f"(API NEWS={rec['api_news_score']} vs Ref={rec['ref_news_score']}), "
                        f"Delivery={rec['delivery_status']}"
                    ),
                    component="Cross_Check",
                    details={
                        "event": "realtime_crosscheck_anomaly",
                        "anomalies": issue_tags,
                        **rec,
                    },
                )
        except Exception:
            pass

    return state


def record_crosscheck_snapshot_log(state: Dict[str, Any]) -> Dict[str, Any]:
    """Record a single on-demand Cross-Check Audit Snapshot summary into timestamp_logs.db."""
    from .log_service import record_log

    snapshot_id = f"XC-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    s = state["summary"]
    status = state["overall_status"]
    level = "ERROR" if status == "MISMATCH" else ("Warning" if status == "WARNING" else "Note")

    msg = (
        f"Real-Time Cross-Check Snapshot ({snapshot_id}) [{status}]: "
        f"ตรวจไขว้ {s['total_patients']} ราย | "
        f"Data Parity {s['data_parity_pct']}% ({s['parity_match_count']}/{s['total_patients']}) · "
        f"NEWS Engine {s['engine_accuracy_pct']}% ({s['engine_pass_count']}/{s['total_patients']}) · "
        f"Alert Delivery {s['alerts_delivered_within_10s']}/{s['alerts_triggered_count']} "
        f"(Timeout >10s: {s['alerts_timeout_over_10s']})"
    )

    record_log(
        level=level,
        message=msg,
        component="Cross_Check",
        details={
            "event": "realtime_crosscheck_snapshot",
            "snapshot_id": snapshot_id,
            "overall_status": status,
            "checked_at": state["checked_at"],
            "fetch_duration_ms": state["fetch_duration_ms"],
            "within_10s_sla": state["within_10s_sla"],
            "active_ws_clients": state["active_ws_clients"],
            "summary": s,
        },
    )
    return {
        "snapshot_id": snapshot_id,
        **state,
    }
