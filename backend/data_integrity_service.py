"""
data_integrity_service.py

Data Integrity Audit & Anomaly Detection for RTSAS <-> HOSxP EHR synchronization.
Evaluates every pulled ER patient row against 4 research-grade audit dimensions:
  1. Fetch Metadata (fetched_at, fetch_duration_ms, within_10s_sla, connection_status, source_tables)
  2. Pulled Source Data (100% raw HOSxP values preserved without mutation)
  3. Completeness Status (COMPLETE / INCOMPLETE_PENDING_AVPU_O2 / INCOMPLETE_MISSING_VITALS + calculation_blocked)
  4. Connection & Data Quality Anomalies (SLOW_FETCH_OVER_10S, DB_DISCONNECTED, DB_RECONNECTED,
     QUERY_ERROR, MISSING_CORE_VITALS, PENDING_AVPU_O2, MISSING_ADMISSION_INFO, OUT_OF_RANGE_VITAL)
"""

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .schemas import NEWSResult
from .services import (
    calculate_news_from_row,
    format_date_str,
    format_time_str,
    sex_label,
)

SOURCE_TABLES_LABEL = "ovst + er_regist + opdscreen + er_nursing_detail + vn_stat + patient"

# Strictly 10 seconds (10,000 ms) matching the system SLA
SLA_FETCH_LIMIT_MS = 10_000.0

CORE_VITAL_FIELDS: Tuple[str, ...] = (
    "resp_rate",
    "spo2",
    "temperature",
    "sbp",
    "heart_rate",
)

CORE_VITAL_LABELS_TH: Dict[str, str] = {
    "resp_rate": "อัตราการหายใจ (RR)",
    "spo2": "ความอิ่มตัวออกซิเจน (SpO₂)",
    "temperature": "อุณหภูมิร่างกาย (Temp)",
    "sbp": "ความดันตัวบน (SBP)",
    "heart_rate": "ชีพจร (HR)",
}

ADMISSION_FIELDS: Tuple[str, ...] = ("age", "sex", "chief_complaint")

ADMISSION_LABELS_TH: Dict[str, str] = {
    "age": "อายุ (Age)",
    "sex": "เพศ (Sex)",
    "chief_complaint": "อาการสำคัญ (Chief Complaint)",
}

# Physiological plausibility bounds for flagging OUT_OF_RANGE_VITAL without mutating raw source data
PHYSIOLOGICAL_BOUNDS: Dict[str, Tuple[float, float, str, str]] = {
    "resp_rate": (4.0, 80.0, "อัตราการหายใจ (RR)", "ครั้ง/นาที"),
    "spo2": (40.0, 100.0, "ค่าความอิ่มตัวออกซิเจน (SpO₂)", "%"),
    "temperature": (30.0, 45.0, "อุณหภูมิร่างกาย (Temp)", "°C"),
    "sbp": (30.0, 300.0, "ความดันตัวบน (SBP)", "mmHg"),
    "dbp": (20.0, 200.0, "ความดันตัวล่าง (DBP)", "mmHg"),
    "heart_rate": (20.0, 250.0, "ชีพจร (HR)", "ครั้ง/นาที"),
    "gcs": (3.0, 15.0, "ระดับความรู้สึกตัว (GCS)", "คะแนน"),
}


def _to_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _to_int(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return None


def _pick_first_not_none(row: Dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in row and row[k] is not None and row[k] != "":
            return row[k]
    return None


def _detect_out_of_range_vitals(vitals: Dict[str, Optional[float]]) -> List[str]:
    """Check raw vital sign values against physiological bounds without altering the values."""
    findings: List[str] = []
    for key, (low, high, label_th, unit) in PHYSIOLOGICAL_BOUNDS.items():
        val = vitals.get(key)
        if val is None:
            continue
        if val < low or val > high:
            findings.append(
                f"{label_th} = {val:g} {unit} อยู่นอกช่วงทางสรีรวิทยา ({low:g}–{high:g} {unit}) — คงค่าต้นทางจาก HOSxP ไว้ตามจริง"
            )
    return findings


def evaluate_row_data_integrity(
    row: Dict[str, Any],
    news_res: Optional[NEWSResult] = None,
    fetched_at: Optional[str] = None,
    fetch_duration_ms: float = 0.0,
    connection_status: str = "CONNECTED",
    treatment_status: Optional[Dict[str, Any]] = None,
    source_tables: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Evaluate Data Integrity for a single patient row pulled from HOSxP.
    NEVER mutates `row` or any raw vital sign value.
    """
    ts_fetched = fetched_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    duration_ms = round(float(fetch_duration_ms or 0.0), 2)
    within_10s_sla = duration_ms <= SLA_FETCH_LIMIT_MS
    src_tables = source_tables or (
        "patient_visits" if row.get("_source_table") == "patient_visits" else SOURCE_TABLES_LABEL
    )

    hn = str(row.get("hn", "") or "").strip()
    vn = str(row.get("vn", "") or "").strip() or None
    vstdate_str = format_date_str(row.get("vstdate")) if row.get("vstdate") is not None else None
    vsttime_str = format_time_str(row.get("vsttime")) if row.get("vsttime") is not None else None

    age_val = _to_int(row.get("age"))
    raw_sex = row.get("sex")
    sex_val = sex_label(raw_sex)
    raw_cc = row.get("chief_complaint")
    cc_val = str(raw_cc).strip() if raw_cc is not None and str(raw_cc).strip() != "" else None
    weight_val = _to_float(row.get("weight"))
    height_val = _to_float(row.get("height"))

    # Preserve exact numeric values from HOSxP without clipping or mutation
    sbp_val = _to_float(_pick_first_not_none(row, "sbp", "bps"))
    dbp_val = _to_float(_pick_first_not_none(row, "dbp", "bpd"))
    resp_rate_val = _to_float(_pick_first_not_none(row, "resp_rate", "rr"))
    heart_rate_val = _to_float(_pick_first_not_none(row, "heart_rate", "pulse"))
    temp_val = _to_float(row.get("temperature"))
    spo2_val = _to_float(_pick_first_not_none(row, "spo2", "o2sat"))
    gcs_val = _to_int(row.get("gcs"))

    # Merge nurse-assessed AVPU / O2 (if present in treatment_status or row) for completeness & NEWS evaluation
    t_st = treatment_status or {}
    assessed_avpu = t_st.get("assessed_avpu") if t_st.get("assessed_avpu") is not None else row.get("assessed_avpu")
    avpu_status = t_st.get("avpu_status") if t_st.get("avpu_status") is not None else row.get("avpu_status")

    raw_supp_o2 = row.get("supplemental_oxygen")
    if "supplemental_oxygen" in t_st and t_st["supplemental_oxygen"] is not None:
        supp_o2 = bool(t_st["supplemental_oxygen"])
    elif raw_supp_o2 is not None:
        supp_o2 = bool(raw_supp_o2 in (1, True, "1", "Y", "y", "supplemental", "true", "True"))
    else:
        supp_o2 = None

    # Effective AVPU display (GCS=15 automatically Alert 'A' per NEWS 2012)
    effective_avpu = assessed_avpu if assessed_avpu in ("A", "V", "P", "U") else ("A" if gcs_val == 15 else None)

    if news_res is None:
        calc_row = dict(row)
        calc_row["assessed_avpu"] = assessed_avpu
        calc_row["avpu_status"] = avpu_status
        calc_row["supplemental_oxygen"] = supp_o2
        news_res = calculate_news_from_row(calc_row)

    total_score = int(getattr(news_res, "totalScore", 0) or 0)
    risk_level = str(getattr(news_res, "riskLevel", "incomplete") or "incomplete")
    news_is_complete = bool(getattr(news_res, "isComplete", False))
    news_missing_params = list(getattr(news_res, "missingParameters", None) or [])

    pulled_data: Dict[str, Any] = {
        "hn": hn,
        "vn": vn,
        "vstdate": vstdate_str,
        "vsttime": vsttime_str,
        "age": age_val,
        "sex": sex_val,
        "chief_complaint": cc_val,
        "weight": weight_val,
        "height": height_val,
        "sbp": sbp_val,
        "dbp": dbp_val,
        "resp_rate": resp_rate_val,
        "heart_rate": heart_rate_val,
        "temperature": temp_val,
        "spo2": spo2_val,
        "gcs": gcs_val,
        "avpu": effective_avpu,
        "supplemental_oxygen": supp_o2,
    }

    # Completeness checks
    vital_check_map = {
        "sbp": sbp_val,
        "dbp": dbp_val,
        "resp_rate": resp_rate_val,
        "heart_rate": heart_rate_val,
        "temperature": temp_val,
        "spo2": spo2_val,
        "gcs": gcs_val,
        "avpu": effective_avpu,
        "supplemental_oxygen": supp_o2,
    }
    admission_check_map = {
        "age": age_val,
        "sex": sex_val,
        "chief_complaint": cc_val,
    }

    missing_core_vitals = [k for k in CORE_VITAL_FIELDS if vital_check_map[k] is None]
    missing_admission_fields = [k for k in ADMISSION_FIELDS if admission_check_map[k] is None]

    present_fields = [
        k for k, v in {**vital_check_map, **admission_check_map}.items() if v is not None
    ]

    if len(missing_core_vitals) > 0:
        completeness_status = "INCOMPLETE_MISSING_VITALS"
        calculation_blocked = True
        missing_fields = news_missing_params or [
            CORE_VITAL_LABELS_TH.get(k, k) for k in missing_core_vitals
        ]
    elif not news_is_complete:
        completeness_status = "INCOMPLETE_PENDING_AVPU_O2"
        calculation_blocked = (risk_level == "incomplete")
        missing_fields = news_missing_params
    else:
        completeness_status = "COMPLETE"
        calculation_blocked = False
        missing_fields = []

    # Anomaly detection (connection + data quality)
    anomalies: List[str] = []
    anomaly_details: List[str] = []

    if connection_status != "CONNECTED":
        anomalies.append("DB_DISCONNECTED")
        anomaly_details.append(f"สถานะการเชื่อมต่อ HOSxP ผิดปกติ ({connection_status})")

    if not within_10s_sla:
        anomalies.append("SLOW_FETCH_OVER_10S")
        anomaly_details.append(
            f"เวลาในการดึงข้อมูล {duration_ms:.2f} ms เกินเกณฑ์มาตรฐาน 10 วินาที (10,000 ms)"
        )

    if len(missing_core_vitals) > 0:
        anomalies.append("MISSING_CORE_VITALS")
        missing_core_th = [CORE_VITAL_LABELS_TH.get(k, k) for k in missing_core_vitals]
        anomaly_details.append(
            f"ขาดสัญญาณชีพหลัก ({', '.join(missing_core_th)}) — ระบบระงับการคำนวณคะแนน NEWS (calculation_blocked=true)"
        )
    elif completeness_status == "INCOMPLETE_PENDING_AVPU_O2":
        anomalies.append("PENDING_AVPU_O2")
        pending_str = ", ".join(missing_fields) if missing_fields else "AVPU / O₂"
        anomaly_details.append(f"ข้อมูลสัญญาณชีพหลักครบ แต่ยังรอประเมินเพิ่มเติม: {pending_str}")

    if len(missing_admission_fields) > 0:
        anomalies.append("MISSING_ADMISSION_INFO")
        missing_adm_th = [ADMISSION_LABELS_TH.get(k, k) for k in missing_admission_fields]
        anomaly_details.append(f"ข้อมูลแรกรับไม่ครบถ้วน: {', '.join(missing_adm_th)}")

    out_of_range_details = _detect_out_of_range_vitals({
        "resp_rate": resp_rate_val,
        "spo2": spo2_val,
        "temperature": temp_val,
        "sbp": sbp_val,
        "dbp": dbp_val,
        "heart_rate": heart_rate_val,
        "gcs": float(gcs_val) if gcs_val is not None else None,
    })
    if out_of_range_details:
        anomalies.append("OUT_OF_RANGE_VITAL")
        anomaly_details.extend(out_of_range_details)

    return {
        "fetch_metadata": {
            "fetched_at": ts_fetched,
            "fetch_duration_ms": duration_ms,
            "within_10s_sla": within_10s_sla,
            "connection_status": connection_status,
            "source_tables": src_tables,
        },
        "pulled_data": pulled_data,
        "completeness": {
            "completeness_status": completeness_status,
            "is_complete": completeness_status == "COMPLETE",
            "present_fields": present_fields,
            "missing_fields": missing_fields,
            "missing_core_vitals": missing_core_vitals,
            "missing_admission_fields": missing_admission_fields,
            "calculation_blocked": calculation_blocked,
            "news_score": total_score,
            "risk_level": risk_level,
        },
        "anomalies": anomalies,
        "anomaly_details": anomaly_details,
        "has_anomaly": len(anomalies) > 0,
    }


def record_data_integrity_event(
    integrity_record: Dict[str, Any],
    trigger: str = "polling",
    event_name: str = "data_integrity_audit",
) -> Dict[str, Any]:
    """Write a structured Data Integrity audit record into timestamp_logs.db."""
    from .log_service import record_log

    meta = integrity_record["fetch_metadata"]
    pulled = integrity_record["pulled_data"]
    comp = integrity_record["completeness"]
    anomalies = integrity_record["anomalies"]
    anomaly_details = integrity_record["anomaly_details"]
    has_anomaly = bool(integrity_record["has_anomaly"])

    hn_raw = str(pulled.get("hn") or "-")
    hn_clean = hn_raw[2:].strip() if hn_raw.upper().startswith("HN") else hn_raw
    vn_str = pulled.get("vn") or "-"
    status_code = comp["completeness_status"]
    fetch_ms = meta["fetch_duration_ms"]

    status_label_th = {
        "COMPLETE": "ครบถ้วน 100%",
        "INCOMPLETE_PENDING_AVPU_O2": "รอประเมิน AVPU/O₂",
        "INCOMPLETE_MISSING_VITALS": "ข้อมูลสัญญาณชีพไม่ครบ (ระงับการคำนวณ NEWS)",
    }.get(status_code, status_code)

    score_text = (
        "ระงับการคำนวณ (Incomplete)"
        if comp["calculation_blocked"]
        else f"NEWS = {comp['news_score']} [{str(comp['risk_level']).upper()}]"
    )
    anomaly_suffix = f" | ผิดปกติ: {', '.join(anomalies)}" if anomalies else ""

    message = (
        f"Data Integrity [{status_label_th}] HN {hn_clean} (VN: {vn_str}) • "
        f"ดึงข้อมูล {fetch_ms:.1f}ms | {score_text}{anomaly_suffix}"
    )

    details: Dict[str, Any] = {
        "event": event_name,
        "trigger": trigger,
        "hn": pulled.get("hn"),
        "vn": pulled.get("vn"),
        "news_score": comp["news_score"],
        "risk_level": comp["risk_level"],
        "is_complete": comp["is_complete"],
        "completeness_status": status_code,
        "calculation_blocked": comp["calculation_blocked"],
        "missing_parameters": comp["missing_fields"],
        "fetch_metadata": meta,
        "pulled_data": pulled,
        "completeness": comp,
        "anomalies": anomalies,
        "anomaly_details": anomaly_details,
        "has_anomaly": has_anomaly,
    }

    level = "Warning" if has_anomaly else "Note"
    return record_log(
        level=level,
        message=message,
        component="Data_Integrity",
        details=details,
    )


def build_audit_snapshot_payload(
    rows: List[Dict[str, Any]],
    treatment_statuses: Optional[Dict[str, Any]] = None,
    fetched_at: Optional[str] = None,
    fetch_duration_ms: float = 0.0,
    connection_status: str = "CONNECTED",
    source_tables: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Build an on-demand Data Integrity Audit Snapshot covering all live ER patients today.
    Deduplicates strictly to 1 latest visit per HN (matching live scheduler behavior).
    """
    from .treatment_service import resolve_treatment_status_for_visit

    ts_fetched = fetched_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    duration_ms = round(float(fetch_duration_ms or 0.0), 2)
    within_10s_sla = duration_ms <= SLA_FETCH_LIMIT_MS
    src_tables = source_tables or SOURCE_TABLES_LABEL
    snapshot_id = f"DI-{datetime.now().strftime('%Y%m%d-%H%M%S')}"

    records: List[Dict[str, Any]] = []
    seen_hns: set[str] = set()
    complete_count = 0
    incomplete_missing_vitals_count = 0
    incomplete_pending_avpu_o2_count = 0
    calculation_blocked_count = 0
    anomaly_patient_count = 0
    anomaly_counts: Dict[str, int] = {}

    for row in rows:
        hn = str(row.get("hn", "") or "").strip()
        if not hn or hn in seen_hns:
            continue
        seen_hns.add(hn)
        vn = str(row.get("vn", "") or "").strip() or None
        t_st = resolve_treatment_status_for_visit(treatment_statuses, hn, vn)

        rec = evaluate_row_data_integrity(
            row=row,
            fetched_at=ts_fetched,
            fetch_duration_ms=duration_ms,
            connection_status=connection_status,
            treatment_status=t_st,
            source_tables=src_tables,
        )
        records.append(rec)

        comp = rec["completeness"]
        st = comp["completeness_status"]
        if st == "COMPLETE":
            complete_count += 1
        elif st == "INCOMPLETE_MISSING_VITALS":
            incomplete_missing_vitals_count += 1
        else:
            incomplete_pending_avpu_o2_count += 1

        if comp["calculation_blocked"]:
            calculation_blocked_count += 1

        if rec["has_anomaly"]:
            anomaly_patient_count += 1
            for code in rec["anomalies"]:
                anomaly_counts[code] = anomaly_counts.get(code, 0) + 1

    if not within_10s_sla and "SLOW_FETCH_OVER_10S" not in anomaly_counts:
        anomaly_counts["SLOW_FETCH_OVER_10S"] = 1

    return {
        "snapshot_id": snapshot_id,
        "fetched_at": ts_fetched,
        "fetch_duration_ms": duration_ms,
        "within_10s_sla": within_10s_sla,
        "connection_status": connection_status,
        "source_tables": src_tables,
        "summary": {
            "total_patients": len(records),
            "complete_count": complete_count,
            "incomplete_missing_vitals_count": incomplete_missing_vitals_count,
            "incomplete_pending_avpu_o2_count": incomplete_pending_avpu_o2_count,
            "calculation_blocked_count": calculation_blocked_count,
            "anomaly_count": anomaly_patient_count,
            "anomaly_counts": anomaly_counts,
            "within_10s_sla": within_10s_sla,
        },
        "records": records,
    }
