"""
Stateless CSV Reliability & Latency Evaluation Service (Research Verification).

Strictly isolated from live RTSAS operations:
- Uses the real production NEWS 2012 engine (`calculate_news_from_row` + `build_research_evaluation_audit`).
- Never modifies `_patients_cache`, `last_seen_vitals`, `rtsas_dashboard`, `timestamp_logs.db`, or HOSxP.
- Optional HOSxP fetch benchmark runs a strictly READ-ONLY SELECT to measure real DB latency (ms).
"""
import csv
import io
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from .services import calculate_news_from_row, build_research_evaluation_audit

SLA_LIMIT_MS = 10_000.0  # 10 seconds clinical response SLA

TEMPLATE_RELIABILITY_CSV = """case_id,hn,resp_rate,spo2,supplemental_oxygen,temperature,sbp,dbp,heart_rate,gcs,avpu,expected_news_score,expected_alert_status
CASE-001,MOCK-0001,16,99,0,36.8,120,80,74,15,A,0,NO_ALERT_LOW_RISK
CASE-002,MOCK-0002,18,97,0,38.4,118,76,96,15,A,2,NO_ALERT_LOW_RISK
CASE-003,MOCK-0003,22,95,,38.2,115,72,88,15,A,4,PROMPT_AVPU_O2_REQUIRED
CASE-004,MOCK-0004,22,95,0,38.2,115,72,88,15,A,4,NO_ALERT_LOW_RISK
CASE-005,MOCK-0005,22,95,1,38.2,115,72,88,15,A,6,TRIGGERED_SEPSIS_ALERT
CASE-006,MOCK-0006,18,98,0,37.0,85,55,78,15,A,3,TRIGGERED_SINGLE_PARAM_3
CASE-007,MOCK-0007,26,92,1,38.8,95,60,115,15,A,12,TRIGGERED_SEPSIS_ALERT
CASE-008,MOCK-0008,18,97,0,37.2,118,75,85,12,,0,PROMPT_AVPU_O2_REQUIRED
CASE-009,MOCK-0009,18,97,0,38.5,115,72,98,12,V,5,TRIGGERED_SEPSIS_ALERT
CASE-010,MOCK-0010,,98,0,,120,80,80,15,A,0,PROMPT_AVPU_O2_REQUIRED
"""


def _parse_float(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    s = str(raw).strip()
    if s == "" or s in ("-", "—", "null", "NULL", "None", "N/A", "n/a"):
        return None
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _parse_int(raw: Any) -> Optional[int]:
    val = _parse_float(raw)
    return int(round(val)) if val is not None else None


def _parse_oxygen(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if s == "" or s in ("unassessed", "null", "none", "-", "—", "n/a"):
        return None
    if s in ("1", "true", "yes", "y", "supplemental", "on_o2", "o2"):
        return 1
    if s in ("0", "false", "no", "n", "room_air", "room air", "air"):
        return 0
    return None


def _parse_avpu(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip().upper()
    if s in ("A", "V", "P", "U"):
        return s
    return None


def _pick(row: Dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in row and row[k] is not None and str(row[k]).strip() != "":
            return row[k]
    return None


def parse_reliability_csv(csv_text: str) -> List[Dict[str, Any]]:
    """Parse CSV text (supports UTF-8 BOM and both standard NEWS + HOSxP alias column names)."""
    cleaned = (csv_text or "").lstrip("\ufeff").strip()
    if not cleaned:
        return []

    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        return []

    parsed_rows: List[Dict[str, Any]] = []
    for idx, raw_row in enumerate(reader, start=1):
        # Normalize keys to lowercase stripped
        norm: Dict[str, Any] = {}
        for k, v in raw_row.items():
            if k is None:
                continue
            norm[str(k).lstrip("\ufeff").strip().lower()] = v

        # Skip completely empty trailing rows
        if all((v is None or str(v).strip() == "") for v in norm.values()):
            continue

        case_id = str(_pick(norm, "case_id", "id", "row_id") or f"CASE-{idx:03d}").strip()
        hn = str(_pick(norm, "hn") or case_id).strip()
        resp_rate = _parse_float(_pick(norm, "resp_rate", "rr"))
        spo2 = _parse_float(_pick(norm, "spo2", "o2sat"))
        supp_o2 = _parse_oxygen(_pick(norm, "supplemental_oxygen", "has_oxygen_ventilator", "o2", "oxygen"))
        temperature = _parse_float(_pick(norm, "temperature", "temp", "bt"))
        sbp = _parse_float(_pick(norm, "sbp", "bps"))
        dbp = _parse_float(_pick(norm, "dbp", "bpd"))
        heart_rate = _parse_float(_pick(norm, "heart_rate", "hr", "pulse"))
        gcs = _parse_int(_pick(norm, "gcs"))
        avpu = _parse_avpu(_pick(norm, "avpu", "assessed_avpu"))
        expected_score = _parse_int(_pick(norm, "expected_news_score", "expected_score"))
        expected_status_raw = _pick(norm, "expected_alert_status", "expected_status")
        expected_status = str(expected_status_raw).strip().upper() if expected_status_raw else None

        parsed_rows.append({
            "row_index": idx,
            "case_id": case_id,
            "hn": hn,
            "resp_rate": resp_rate,
            "spo2": spo2,
            "supplemental_oxygen": supp_o2,
            "temperature": temperature,
            "sbp": sbp,
            "dbp": dbp,
            "heart_rate": heart_rate,
            "gcs": gcs,
            "avpu": avpu,
            "expected_news_score": expected_score,
            "expected_alert_status": expected_status,
        })

    return parsed_rows


def evaluate_reliability_csv(
    csv_text: str,
    hosxp_fetch_benchmark: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Evaluate all rows in a mockup CSV through the real production NEWS 2012 scoring engine
    without writing to any live DB, cache, log file, or WebSocket.
    """
    run_id = f"REL-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
    processed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    t_parse_start = time.perf_counter()
    parsed_rows = parse_reliability_csv(csv_text)
    parse_duration_ms = round((time.perf_counter() - t_parse_start) * 1000, 3)

    if not parsed_rows:
        raise ValueError("ไฟล์ CSV ว่างเปล่าหรือไม่มีข้อมูลแถวที่สามารถประมวลผลได้")

    results: List[Dict[str, Any]] = []
    t_batch_start = time.perf_counter()

    score_checked = 0
    score_matched = 0
    status_checked = 0
    status_matched = 0
    status_counts: Dict[str, int] = {}

    for row in parsed_rows:
        calc_input = {
            "resp_rate": row["resp_rate"],
            "spo2": row["spo2"],
            "supplemental_oxygen": row["supplemental_oxygen"],
            "temperature": row["temperature"],
            "sbp": row["sbp"],
            "dbp": row["dbp"],
            "heart_rate": row["heart_rate"],
            "gcs": row["gcs"],
            "assessed_avpu": row["avpu"],
            "avpu_status": "assessed" if row["avpu"] else "unassessed",
        }

        t_row = time.perf_counter()
        news_res = calculate_news_from_row(calc_input)
        row_calc_ms = round((time.perf_counter() - t_row) * 1000, 4)

        row_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        audit = build_research_evaluation_audit(
            hn=row["hn"],
            vn=row["case_id"],
            input_vitals=calc_input,
            news_res=news_res,
            calc_completed_at=row_ts,
            calc_duration_ms=row_calc_ms,
            is_finished_treatment=False,
        )

        # Extract per-parameter scores cleanly
        param_scores = {
            "respiratoryRate": 0,
            "spO2": 0,
            "oxygenSupplementation": 0,
            "temperature": 0,
            "systolicBP": 0,
            "heartRate": 0,
            "avpu": 0,
        }
        for b in (news_res.breakdown or []):
            if b.parameter in param_scores:
                param_scores[b.parameter] = int(b.score or 0)

        calc_score = int(news_res.totalScore)
        calc_status = str(audit["alert_status"])
        status_counts[calc_status] = status_counts.get(calc_status, 0) + 1

        score_match: Optional[bool] = None
        if row["expected_news_score"] is not None:
            score_checked += 1
            score_match = calc_score == row["expected_news_score"]
            if score_match:
                score_matched += 1

        status_match: Optional[bool] = None
        if row["expected_alert_status"] is not None:
            status_checked += 1
            status_match = calc_status.upper() == row["expected_alert_status"].upper()
            if status_match:
                status_matched += 1

        results.append({
            "row_index": row["row_index"],
            "case_id": row["case_id"],
            "hn": row["hn"],
            "processed_at": row_ts,
            "resp_rate": row["resp_rate"],
            "spo2": row["spo2"],
            "supplemental_oxygen": row["supplemental_oxygen"],
            "temperature": row["temperature"],
            "sbp": row["sbp"],
            "dbp": row["dbp"],
            "heart_rate": row["heart_rate"],
            "gcs": row["gcs"],
            "avpu": row["avpu"],
            "score_rr": param_scores["respiratoryRate"],
            "score_spo2": param_scores["spO2"],
            "score_o2": param_scores["oxygenSupplementation"],
            "score_temp": param_scores["temperature"],
            "score_sbp": param_scores["systolicBP"],
            "score_hr": param_scores["heartRate"],
            "score_avpu": param_scores["avpu"],
            "calculated_news_score": calc_score,
            "risk_level": news_res.riskLevel,
            "is_complete": bool(news_res.isComplete),
            "has_single_param_3": bool(news_res.hasSingleParameterAlert),
            "alert_status": calc_status,
            "alert_reason": audit["alert_reason"],
            "alert_message_expected": audit["alert_message_expected"],
            "expected_news_score": row["expected_news_score"],
            "score_match": score_match,
            "expected_alert_status": row["expected_alert_status"],
            "status_match": status_match,
            "row_calc_duration_ms": row_calc_ms,
        })

    batch_total_calc_ms = round((time.perf_counter() - t_batch_start) * 1000, 3)
    avg_row_calc_ms = round(batch_total_calc_ms / len(results), 4)

    hosxp_fetch_ms: Optional[float] = None
    hosxp_row_count: Optional[int] = None
    hosxp_status = "skipped"
    if hosxp_fetch_benchmark is not None:
        hosxp_fetch_ms = hosxp_fetch_benchmark.get("fetch_duration_ms")
        hosxp_row_count = hosxp_fetch_benchmark.get("row_count")
        hosxp_status = str(hosxp_fetch_benchmark.get("status", "unknown"))

    combined_ms = round(
        (hosxp_fetch_ms if isinstance(hosxp_fetch_ms, (int, float)) else 0.0)
        + parse_duration_ms
        + batch_total_calc_ms,
        3,
    )
    within_10s_sla = combined_ms <= SLA_LIMIT_MS

    return {
        "run_id": run_id,
        "processed_at": processed_at,
        "isolated_mode": True,
        "summary": {
            "total_cases": len(results),
            "parse_duration_ms": parse_duration_ms,
            "batch_total_calc_ms": batch_total_calc_ms,
            "avg_row_calc_ms": avg_row_calc_ms,
            "hosxp_fetch_status": hosxp_status,
            "hosxp_fetch_duration_ms": hosxp_fetch_ms,
            "hosxp_er_rows_fetched": hosxp_row_count,
            "combined_fetch_plus_calc_ms": combined_ms,
            "sla_limit_ms": SLA_LIMIT_MS,
            "within_10s_sla": within_10s_sla,
            "sla_verdict": "PASS" if within_10s_sla else "FAIL",
            "status_counts": status_counts,
            "score_checked": score_checked,
            "score_matched": score_matched,
            "score_match_rate": round((score_matched / score_checked) * 100, 2) if score_checked > 0 else None,
            "status_checked": status_checked,
            "status_matched": status_matched,
            "status_match_rate": round((status_matched / status_checked) * 100, 2) if status_checked > 0 else None,
        },
        "results": results,
    }
