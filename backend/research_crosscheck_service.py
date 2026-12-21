"""
research_crosscheck_service.py

Strictly stateless, isolated Research Cross-Check Workbench (4-Level Clinical CDSS Validation):
  - Level 2: Score Cross-Check (Percentage Agreement, Within ±1 pt, MAE,
             Unweighted & Weighted Cohen's Kappa [Linear & Quadratic], Discrepancy Analysis)
  - Level 3: Clinical Cross-Check (2x2 Confusion Matrix TP/FP/FN/TN, Accuracy, Sensitivity,
             Specificity, PPV, NPV, F1-Score — each with 95% Wilson Score CI, FN/FP lists)
  - Level 4: Intervention Cross-Check Export (READ-ONLY Sepsis Bundle timestamp extraction
             from rtsas_dashboard ready for side-by-side LIS / MAR / Nursing Record audit)

Never mutates live patient cache, HOSxP DB, rtsas_dashboard, WebSocket, or timestamp_logs.db.
"""

import csv
import io
import json
import math
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .services import calculate_news_from_row

TEMPLATE_RESEARCH_CROSSCHECK_CSV = """case_id,hn,resp_rate,spo2,temperature,sbp,heart_rate,gcs,assessed_avpu,supplemental_oxygen,manual_news_score,clinical_sepsis_diagnosis,note
XC-01,MOCK001,18,98,37.0,120,78,15,A,0,0,0,Normal ER patient (TN)
XC-02,MOCK002,20,97,37.5,115,88,15,A,0,0,0,Normal low risk (TN)
XC-03,MOCK003,22,95,38.4,112,96,15,A,0,5,0,Mild fever/tachycardia (FP example: NEWS=5 Non-Sepsis)
XC-04,MOCK004,26,90,39.2,88,132,14,V,1,19,1,Severe Septic Shock (TP)
XC-05,MOCK005,24,93,38.9,96,118,15,A,1,11,1,Confirmed Sepsis with O2 (TP)
XC-06,MOCK006,25,92,39.1,98,115,15,A,0,10,1,Confirmed Sepsis Room Air (TP)
XC-07,MOCK007,23,94,38.5,104,108,15,A,0,7,1,Early Sepsis NEWS 7 (TP)
XC-08,MOCK008,21,95,38.2,108,98,15,A,0,6,1,Early Sepsis (Manual=6 vs System=6 TP)
XC-09,MOCK009,19,96,37.9,112,92,15,A,0,1,1,Atypical early sepsis low NEWS (FN example for Discrepancy Analysis)
XC-10,MOCK010,22,94,38.5,105,105,15,A,0,7,0,Manual rater off by +1 vs System=6 (Score Discrepancy + FP example)
XC-11,MOCK011,16,99,36.8,122,72,15,A,0,0,0,Stable non-sepsis (TN)
XC-12,MOCK012,,98,37.2,118,80,15,A,0,,,Missing RR (Incomplete — calculation blocked)
"""


def _parse_float(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    s = str(raw).strip()
    if s == "" or s.lower() in ("null", "none", "nan", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _parse_int(raw: Any) -> Optional[int]:
    f = _parse_float(raw)
    if f is None:
        return None
    return int(round(f))


def _parse_bool_optional(raw: Any) -> Optional[bool]:
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if s == "" or s in ("null", "none", "unassessed", "-"):
        return None
    if s in ("1", "true", "yes", "y", "supplemental", "o2", "sepsis", "positive", "pos"):
        return True
    if s in ("0", "false", "no", "n", "room_air", "room air", "non_sepsis", "non-sepsis", "negative", "neg"):
        return False
    return None


def _wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> Dict[str, Optional[float]]:
    """Compute proportion (%) and 95% Wilson Score Confidence Interval."""
    if total <= 0:
        return {"value": None, "ci_low": None, "ci_high": None}
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    margin = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    low = max(0.0, center - margin)
    high = min(1.0, center + margin)
    return {
        "value": round(p * 100.0, 2),
        "ci_low": round(low * 100.0, 2),
        "ci_high": round(high * 100.0, 2),
    }


def _compute_kappa(
    rater_a: List[int],
    rater_b: List[int],
    weight_mode: str = "unweighted",
) -> Optional[float]:
    """
    Compute Cohen's Kappa ('unweighted', 'linear', or 'quadratic') for ordinal integer scores.
    Returns None if fewer than 1 pair. Returns 1.0 if all pairs agree perfectly.
    """
    n = len(rater_a)
    if n == 0 or len(rater_b) != n:
        return None

    categories = sorted(set(rater_a) | set(rater_b))
    k = len(categories)
    if k <= 1:
        # All ratings identical on a single category -> perfect agreement
        return 1.0

    cat_to_idx = {c: idx for idx, c in enumerate(categories)}
    span = float(categories[-1] - categories[0]) if categories[-1] != categories[0] else 1.0

    # Observed confusion matrix O[i][j]
    obs = [[0] * k for _ in range(k)]
    row_totals = [0] * k
    col_totals = [0] * k
    for a, b in zip(rater_a, rater_b):
        i = cat_to_idx[a]
        j = cat_to_idx[b]
        obs[i][j] += 1
        row_totals[i] += 1
        col_totals[j] += 1

    num = 0.0
    den = 0.0
    for i in range(k):
        for j in range(k):
            if weight_mode == "unweighted":
                w = 0.0 if i == j else 1.0
            elif weight_mode == "linear":
                w = abs(categories[i] - categories[j]) / span
            else:  # quadratic
                diff = (categories[i] - categories[j]) / span
                w = diff * diff

            o_ij = obs[i][j] / n
            e_ij = (row_totals[i] * col_totals[j]) / (n * n)
            num += w * o_ij
            den += w * e_ij

    if den <= 1e-12:
        return 1.0 if num <= 1e-12 else 0.0
    return round(1.0 - (num / den), 4)


def _interpret_kappa(kappa: Optional[float]) -> str:
    """Landis & Koch (1977) Kappa agreement interpretation."""
    if kappa is None:
        return "ไม่มีข้อมูลเปรียบเทียบ"
    if kappa >= 0.81:
        return "Almost Perfect (สอดคล้องเกือบสมบูรณ์ 0.81–1.00)"
    if kappa >= 0.61:
        return "Substantial (สอดคล้องมาก 0.61–0.80)"
    if kappa >= 0.41:
        return "Moderate (สอดคล้องปานกลาง 0.41–0.60)"
    if kappa >= 0.21:
        return "Fair (สอดคล้องพอใช้ 0.21–0.40)"
    if kappa >= 0.0:
        return "Slight (สอดคล้องเล็กน้อย 0.00–0.20)"
    return "Poor (ไม่สอดคล้อง < 0.00)"


def evaluate_research_crosscheck_csv(
    csv_content: str,
    alert_threshold: int = 5,
) -> Dict[str, Any]:
    """
    Evaluate an uploaded independent-validation CSV for:
      - Score Cross-Check (Manual Score vs System NEWS Score)
      - Clinical Cross-Check (System Alert vs Clinical Sepsis Reference Diagnosis)
      - Data Completeness (Complete vs Blocked Incomplete)
    Strictly stateless & isolated.
    """
    t0 = time.perf_counter()
    cleaned = (csv_content or "").lstrip("\ufeff").strip()
    if not cleaned:
        raise ValueError("ไฟล์ CSV ว่างเปล่า กรุณาอัปโหลดไฟล์ที่มีข้อมูลอย่างน้อย 1 แถว")

    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        raise ValueError("ไม่พบหัวคอลัมน์ในไฟล์ CSV")

    rows_out: List[Dict[str, Any]] = []
    manual_scores: List[int] = []
    system_scores_for_kappa: List[int] = []
    abs_errors: List[int] = []
    exact_matches = 0
    within_1_matches = 0
    score_discrepancies: List[Dict[str, Any]] = []

    tp = fp = fn = tn = 0
    fn_cases: List[Dict[str, Any]] = []
    fp_cases: List[Dict[str, Any]] = []

    complete_count = 0
    incomplete_blocked_count = 0

    for idx, raw_row in enumerate(reader, start=1):
        norm = {str(k).strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in raw_row.items() if k}
        if not any(v for v in norm.values()):
            continue

        case_id = norm.get("case_id") or norm.get("id") or f"ROW-{idx:02d}"
        hn = norm.get("hn") or case_id

        rr = _parse_float(norm.get("resp_rate") or norm.get("rr"))
        spo2 = _parse_float(norm.get("spo2") or norm.get("o2sat"))
        temp = _parse_float(norm.get("temperature") or norm.get("temp") or norm.get("bt"))
        sbp = _parse_float(norm.get("sbp") or norm.get("bps"))
        hr = _parse_float(norm.get("heart_rate") or norm.get("hr") or norm.get("pulse"))
        gcs = _parse_int(norm.get("gcs"))
        avpu_raw = (norm.get("assessed_avpu") or norm.get("avpu") or "").strip().upper()
        assessed_avpu = avpu_raw if avpu_raw in ("A", "V", "P", "U") else None
        supp_o2 = _parse_bool_optional(norm.get("supplemental_oxygen") or norm.get("o2") or norm.get("oxygen"))

        manual_score = _parse_int(norm.get("manual_news_score") or norm.get("manual_score") or norm.get("expected_news_score"))
        clinical_sepsis = _parse_bool_optional(
            norm.get("clinical_sepsis_diagnosis") or norm.get("sepsis_diagnosis") or norm.get("gold_standard")
        )
        note = norm.get("note") or ""

        calc_input = {
            "resp_rate": rr,
            "spo2": spo2,
            "temperature": temp,
            "sbp": sbp,
            "heart_rate": hr,
            "gcs": gcs,
            "assessed_avpu": assessed_avpu,
            "supplemental_oxygen": supp_o2,
        }
        news_res = calculate_news_from_row(calc_input)
        sys_score = int(news_res.totalScore)
        sys_risk = str(news_res.riskLevel)
        is_blocked = (sys_risk == "incomplete")

        if is_blocked:
            incomplete_blocked_count += 1
        else:
            complete_count += 1

        system_alerted = bool((not is_blocked) and (sys_score >= alert_threshold or sys_risk == "high"))

        # Score Cross-Check comparison (only on non-blocked rows with manual_score)
        score_agreement: Optional[bool] = None
        score_diff: Optional[int] = None
        if manual_score is not None and not is_blocked:
            manual_scores.append(manual_score)
            system_scores_for_kappa.append(sys_score)
            diff = sys_score - manual_score
            score_diff = diff
            abs_err = abs(diff)
            abs_errors.append(abs_err)
            score_agreement = (diff == 0)
            if score_agreement:
                exact_matches += 1
            if abs_err <= 1:
                within_1_matches += 1
            else:
                pass
            if not score_agreement:
                score_discrepancies.append({
                    "case_id": case_id,
                    "hn": hn,
                    "manual_news_score": manual_score,
                    "system_news_score": sys_score,
                    "diff": diff,
                    "vitals_summary": f"RR={rr}, SpO2={spo2}, Temp={temp}, SBP={sbp}, HR={hr}, GCS={gcs}, AVPU={assessed_avpu}, O2={supp_o2}",
                    "note": note,
                })

        # Clinical Cross-Check comparison (only on non-blocked rows with clinical_sepsis)
        clinical_outcome: Optional[str] = None
        if clinical_sepsis is not None and not is_blocked:
            if system_alerted and clinical_sepsis:
                tp += 1
                clinical_outcome = "TP"
            elif system_alerted and not clinical_sepsis:
                fp += 1
                clinical_outcome = "FP"
                fp_cases.append({
                    "case_id": case_id,
                    "hn": hn,
                    "system_news_score": sys_score,
                    "system_risk_level": sys_risk,
                    "manual_news_score": manual_score,
                    "note": note,
                })
            elif not system_alerted and clinical_sepsis:
                fn += 1
                clinical_outcome = "FN"
                fn_cases.append({
                    "case_id": case_id,
                    "hn": hn,
                    "system_news_score": sys_score,
                    "system_risk_level": sys_risk,
                    "manual_news_score": manual_score,
                    "note": note,
                })
            else:
                tn += 1
                clinical_outcome = "TN"

        rows_out.append({
            "case_id": case_id,
            "hn": hn,
            "resp_rate": rr,
            "spo2": spo2,
            "temperature": temp,
            "sbp": sbp,
            "heart_rate": hr,
            "gcs": gcs,
            "assessed_avpu": assessed_avpu,
            "supplemental_oxygen": supp_o2,
            "calculation_blocked": is_blocked,
            "system_news_score": sys_score,
            "system_risk_level": sys_risk,
            "system_alerted": system_alerted,
            "manual_news_score": manual_score,
            "score_diff": score_diff,
            "score_agreement": score_agreement,
            "clinical_sepsis_diagnosis": clinical_sepsis,
            "clinical_outcome": clinical_outcome,
            "note": note,
        })

    if not rows_out:
        raise ValueError("ไม่พบแถวข้อมูลที่ประมวลผลได้ในไฟล์ CSV")

    # Aggregate Score Cross-Check statistics
    n_scored = len(manual_scores)
    score_stats: Dict[str, Any] = {
        "n_compared": n_scored,
        "exact_agreement_count": exact_matches,
        "percentage_agreement": round((exact_matches / n_scored) * 100.0, 2) if n_scored > 0 else None,
        "within_1_point_pct": round((within_1_matches / n_scored) * 100.0, 2) if n_scored > 0 else None,
        "mae": round(sum(abs_errors) / n_scored, 4) if n_scored > 0 else None,
        "max_abs_error": max(abs_errors) if abs_errors else None,
        "cohens_kappa_unweighted": _compute_kappa(manual_scores, system_scores_for_kappa, "unweighted") if n_scored > 0 else None,
        "weighted_kappa_linear": _compute_kappa(manual_scores, system_scores_for_kappa, "linear") if n_scored > 0 else None,
        "weighted_kappa_quadratic": _compute_kappa(manual_scores, system_scores_for_kappa, "quadratic") if n_scored > 0 else None,
        "discrepancies": score_discrepancies,
    }
    score_stats["kappa_interpretation"] = _interpret_kappa(score_stats["weighted_kappa_quadratic"])

    # Aggregate Clinical Cross-Check statistics (with 95% Wilson CI)
    n_clinical = tp + fp + fn + tn
    accuracy_ci = _wilson_ci(tp + tn, n_clinical)
    sensitivity_ci = _wilson_ci(tp, tp + fn)
    specificity_ci = _wilson_ci(tn, tn + fp)
    ppv_ci = _wilson_ci(tp, tp + fp)
    npv_ci = _wilson_ci(tn, tn + fn)

    f1_val: Optional[float] = None
    if (2 * tp + fp + fn) > 0:
        f1_val = round((2.0 * tp / (2.0 * tp + fp + fn)) * 100.0, 2)

    clinical_stats: Dict[str, Any] = {
        "n_compared": n_clinical,
        "alert_threshold": alert_threshold,
        "confusion_matrix": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "accuracy": accuracy_ci,
        "sensitivity": sensitivity_ci,
        "specificity": specificity_ci,
        "ppv": ppv_ci,
        "npv": npv_ci,
        "f1_score": f1_val,
        "false_negative_cases": fn_cases,
        "false_positive_cases": fp_cases,
    }

    duration_ms = round((time.perf_counter() - t0) * 1000, 2)

    return {
        "evaluated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
        "calc_duration_ms": duration_ms,
        "total_rows": len(rows_out),
        "complete_rows": complete_count,
        "incomplete_blocked_rows": incomplete_blocked_count,
        "score_crosscheck": score_stats,
        "clinical_crosscheck": clinical_stats,
        "rows": rows_out,
    }


# ---------------------------------------------------------------------------
# Level 4: Intervention Cross-Check (READ-ONLY extraction from rtsas_dashboard)
# ---------------------------------------------------------------------------

def _safe_json_loads(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(str(raw))
    except Exception:
        return None


def _extract_bundle_times(checklist_raw: Any) -> Dict[str, Any]:
    """Extract key Sepsis 1-Hour Bundle timestamps from checklist_json."""
    items = _safe_json_loads(checklist_raw)
    out: Dict[str, Any] = {
        "blood_culture_at": None,
        "lactate_at": None,
        "antibiotic_at": None,
        "iv_fluid_at": None,
        "iv_fluid_detail": None,
        "vasopressor_at": None,
    }
    if not isinstance(items, list):
        return out

    for item in items:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "").lower()
        title = str(item.get("title") or item.get("label") or "").lower()
        comp_at = item.get("completedAt") or item.get("completed_at")
        if not comp_at:
            continue

        if "culture" in item_id or "hemoculture" in item_id or "เจาะเลือด" in title or "เพาะเชื้อ" in title:
            out["blood_culture_at"] = comp_at
        elif "lactate" in item_id or "แลคเตท" in title:
            out["lactate_at"] = comp_at
        elif "antibiotic" in item_id or "atb" in item_id or "ยาปฏิชีวนะ" in title:
            out["antibiotic_at"] = comp_at
        elif "fluid" in item_id or "สารน้ำ" in title:
            out["iv_fluid_at"] = comp_at
            out["iv_fluid_detail"] = item.get("inputValue") or item.get("input_value")
        elif "vasopressor" in item_id or "ยากระตุ้นความดัน" in title:
            out["vasopressor_at"] = comp_at
    return out


def _extract_reassessment_times(schedule_raw: Any) -> str:
    sched = _safe_json_loads(schedule_raw)
    if not isinstance(sched, dict):
        return ""
    rounds = sched.get("rounds")
    if not isinstance(rounds, list):
        return ""
    completed = []
    for r in rounds:
        if isinstance(r, dict) and (r.get("completedAt") or r.get("completed_at")):
            seq = r.get("round") or r.get("sequence") or ""
            ts = r.get("completedAt") or r.get("completed_at")
            completed.append(f"R{seq}: {ts}")
    return "; ".join(completed)


def build_intervention_crosscheck_records(
    active_statuses: List[Dict[str, Any]],
    archived_rows: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Combine active treatment statuses and archived treated visits into standardized
    Intervention Cross-Check rows ready for comparison against LIS / MAR / Nursing Records.
    """
    records: List[Dict[str, Any]] = []
    seen_keys: set[Tuple[str, str]] = set()

    def _append(src: str, row: Dict[str, Any]):
        hn = str(row.get("hn") or "").strip()
        vn = str(row.get("vn") or "").strip()
        if not hn:
            return
        dedup_k = (hn, vn)
        if dedup_k in seen_keys:
            return
        seen_keys.add(dedup_k)

        bundle = _extract_bundle_times(row.get("checklist_json"))
        reassess = _extract_reassessment_times(row.get("assessment_schedule_json"))

        # Include only records that actually entered alert/bundle workflow
        has_clinical_activity = bool(
            row.get("acknowledged_at")
            or row.get("countdown_started_at")
            or row.get("treatment_completed_at")
            or any(bundle.values())
            or src == "archived"
        )
        if not has_clinical_activity:
            return

        records.append({
            "source": src,
            "hn": hn,
            "vn": vn or None,
            "arrival_date": str(row.get("arrival_date")) if row.get("arrival_date") else None,
            "arrival_time": str(row.get("arrival_time")) if row.get("arrival_time") else None,
            "news_score": row.get("news_score"),
            "acknowledged_at": str(row.get("acknowledged_at")) if row.get("acknowledged_at") else None,
            "doctor_confirmed": bool(row.get("doctor_confirmed", False)),
            "countdown_started_at": str(row.get("countdown_started_at")) if row.get("countdown_started_at") else None,
            "blood_culture_at": bundle["blood_culture_at"],
            "lactate_at": bundle["lactate_at"],
            "antibiotic_at": bundle["antibiotic_at"],
            "iv_fluid_at": bundle["iv_fluid_at"],
            "iv_fluid_detail": bundle["iv_fluid_detail"],
            "reassessment_times": reassess or None,
            "treatment_completed_at": str(row.get("treatment_completed_at")) if row.get("treatment_completed_at") else None,
            "outcome_label": row.get("outcome_label") or (
                "Sepsis Ruled Out" if row.get("sepsis_ruled_out") else (
                    "Treatment Completed" if row.get("treatment_completed") else "In Progress"
                )
            ),
        })

    for a in active_statuses:
        _append("active", a)
    for ar in archived_rows:
        _append("archived", ar)

    return records
