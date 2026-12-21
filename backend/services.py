from typing import Optional, Dict, Any
from datetime import datetime, date, time, timedelta
from .schemas import NEWSResult, NEWSParameterScore


# ---------------------------------------------------------------------------
# NEWS Scoring Functions (NEWS 2012 standard — Royal College of Physicians)
# ---------------------------------------------------------------------------

def score_rr(rr: float) -> int:
    if rr <= 8: return 3
    if rr <= 11: return 1
    if rr <= 20: return 0
    if rr <= 24: return 2
    return 3


def score_spo2(spo2: float) -> int:
    if spo2 <= 91: return 3
    if spo2 <= 93: return 2
    if spo2 <= 95: return 1
    return 0


def score_temp(temp: float) -> int:
    if temp <= 35.0: return 3
    if temp <= 36.0: return 1
    if temp <= 38.0: return 0
    if temp <= 39.0: return 1
    return 2


def score_sbp(sbp: float) -> int:
    if sbp <= 90: return 3
    if sbp <= 100: return 2
    if sbp <= 110: return 1
    if sbp <= 219: return 0
    return 3


def score_hr(hr: float) -> int:
    if hr <= 40: return 3
    if hr <= 50: return 1
    if hr <= 90: return 0
    if hr <= 110: return 1
    if hr <= 130: return 2
    return 3


def score_avpu(gcs: Optional[int]) -> int:
    """Approximate AVPU from GCS. GCS 15 → Alert (0). GCS < 15 → non-Alert (3)."""
    if gcs is None:
        return 0  # Default if missing
    return 0 if gcs >= 15 else 3


def score_oxygen(supplemental: bool) -> int:
    """Supplemental Oxygen scoring. Room Air → 0, Supplemental O2 → 2."""
    return 2 if supplemental else 0


# ---------------------------------------------------------------------------
# Main NEWS Calculation (accepts a plain dict from DB row)
# ---------------------------------------------------------------------------

def calculate_news_from_row(row: Dict[str, Any]) -> NEWSResult:
    """
    Calculate NEWS 2012 score from a DB row dict.
    Works with both patient_visits and opdscreen column names.
    Supports NEWS 2012 rules:
    - GCS = 15 -> automatically Alert (A = 0 points).
    - GCS < 15 -> requires AVPU assessment (A = 0, V/P/U = 3); if other vitals >= 5, alert immediately.
    - Supplemental Oxygen -> unassessed unless specified; if unassessed:
      0-2 points -> low risk (no prompt, isComplete=False)
      3-4 points -> incomplete (needsOxygenPrompt=True, isComplete=False)
      >= 5 points -> high risk alert immediately (isComplete=False)
    """
    gcs = _safe_int(row.get('gcs'))
    spo2 = _safe_float(row.get('spo2') or row.get('o2sat'))
    heart_rate = _safe_float(row.get('heart_rate') or row.get('pulse'))
    sbp = _safe_float(row.get('sbp') or row.get('bps'))
    resp_rate = _safe_float(row.get('resp_rate') or row.get('rr'))
    temperature = _safe_float(row.get('temperature'))

    # Supplemental Oxygen (None/'unassessed' = not yet specified, 0/False/'room_air' = 0, 1/True/'supplemental' = 2)
    raw_supp_o2 = row.get('supplemental_oxygen')
    raw_o2_str = row.get('oxygenSupplementation')
    is_oxygen_assessed = not (raw_supp_o2 is None and raw_o2_str in (None, 'unassessed'))
    is_supplemental = bool(
        is_oxygen_assessed and (
            raw_supp_o2 in (1, True, 'supplemental') or
            raw_o2_str == 'supplemental'
        )
    )

    # AVPU assessment status
    assessed_avpu = row.get('assessed_avpu') or row.get('avpu')
    avpu_status = row.get('avpu_status')

    breakdown = []
    total_score = 0
    missing_data_count = 0
    has_single_alert = False

    def process_param(param_name: str, label: str, value: Optional[float], score_fn, format_str: str):
        nonlocal total_score, missing_data_count, has_single_alert

        if value is None:
            missing_data_count += 1
            breakdown.append(NEWSParameterScore(
                parameter=param_name,
                label=label,
                displayValue="—",
                score=0,
                isAbnormal=False,
                isCritical=False
            ))
            return

        score = score_fn(value)
        total_score += score
        is_critical = score == 3
        if is_critical:
            has_single_alert = True

        breakdown.append(NEWSParameterScore(
            parameter=param_name,
            label=label,
            displayValue=format_str.format(value),
            score=score,
            isAbnormal=score >= 1,
            isCritical=is_critical
        ))

    process_param("respiratoryRate", "Respiratory Rate", resp_rate, score_rr, "{:.0f} bpm")
    process_param("spO2", "SpO₂", spo2, score_spo2, "{:.0f}%")
    process_param("temperature", "Temperature", temperature, score_temp, "{:.1f}°C")
    process_param("systolicBP", "Systolic BP", sbp, score_sbp, "{:.0f} mmHg")
    process_param("heartRate", "Heart Rate", heart_rate, score_hr, "{:.0f} bpm")

    # Add Oxygen Supplementation parameter
    o2_score = score_oxygen(is_supplemental) if is_oxygen_assessed else 0
    total_score += o2_score
    o2_display = (
        "ยังไม่ระบุ (รอเลือก)"
        if not is_oxygen_assessed
        else ("Supplemental O₂" if is_supplemental else "Room Air")
    )
    breakdown.append(NEWSParameterScore(
        parameter="oxygenSupplementation",
        label="Oxygen Supplementation",
        displayValue=o2_display,
        score=o2_score,
        isAbnormal=is_supplemental,
        isCritical=False
    ))

    # Evaluate AVPU Confirmation (NEWS 2012 Rule 1: GCS == 15 -> auto A=0; GCS < 15 -> requires AVPU assessment)
    is_avpu_confirmed = False
    chosen_avpu = None

    if assessed_avpu in ['A', 'V', 'P', 'U']:
        is_avpu_confirmed = True
        chosen_avpu = assessed_avpu
    elif gcs == 15 or avpu_status == 'confirmed_alert':
        is_avpu_confirmed = True
        chosen_avpu = 'A'

    if is_avpu_confirmed:
        avpu_score = 0 if chosen_avpu == 'A' else 3
        total_score += avpu_score
        is_critical = (avpu_score == 3)
        if is_critical:
            has_single_alert = True
        avpu_display = f"GCS {gcs} ({chosen_avpu})" if gcs is not None else f"{chosen_avpu} (ประเมินโดยพยาบาล)"
        breakdown.append(NEWSParameterScore(
            parameter="avpu",
            label="Consciousness (AVPU)",
            displayValue=avpu_display,
            score=avpu_score,
            isAbnormal=(avpu_score >= 1),
            isCritical=is_critical
        ))
    elif gcs is None:
        # GCS is missing in HOSxP and nurse has not assessed AVPU yet
        breakdown.append(NEWSParameterScore(
            parameter="avpu", label="Consciousness (AVPU)", displayValue="รอประเมิน AVPU",
            score=0, isAbnormal=False, isCritical=False
        ))
    else:
        # GCS < 15 and nurse hasn't assessed AVPU yet
        display_label = f"GCS {gcs} (รอประเมิน AVPU)"
        breakdown.append(NEWSParameterScore(
            parameter="avpu",
            label="Consciousness (AVPU)",
            displayValue=display_label,
            score=0,
            isAbnormal=False,
            isCritical=False
        ))

    # Check clinical completeness of vital signs (the 5 core numeric parameters)
    missing_params = []
    if resp_rate is None: missing_params.append("อัตราการหายใจ (RR)")
    if spo2 is None: missing_params.append("ความอิ่มตัวออกซิเจน (SpO2)")
    if temperature is None: missing_params.append("อุณหภูมิร่างกาย (BT)")
    if sbp is None: missing_params.append("ความดันโลหิต (SBP)")
    if heart_rate is None: missing_params.append("ชีพจร (HR)")

    # If any fundamental numeric vital parameter is totally missing from DB
    if len(missing_params) > 0:
        if not is_avpu_confirmed:
            missing_params.append("ระดับความรู้สึกตัว (AVPU)" if gcs is None else "รอประเมิน AVPU (GCS < 15)")
        return NEWSResult(
            totalScore=0,
            breakdown=breakdown,
            riskLevel="incomplete",
            hasSingleParameterAlert=False,
            missingDataCount=len(missing_params),
            calculatedAt="",
            isComplete=False,
            missingParameters=missing_params,
            needsAvpuPrompt=not is_avpu_confirmed,
            needsOxygenPrompt=False,
        )

    calc_now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    # Rule 4: If GCS is missing or < 15 and AVPU is not yet assessed by nurse
    if not is_avpu_confirmed:
        pending_missing = [
            "รอประเมิน AVPU (ยังไม่มีค่า GCS ใน HOSxP)" if gcs is None else "รอประเมิน AVPU (GCS < 15)"
        ]
        if not is_oxygen_assessed:
            pending_missing.append("ยังไม่ระบุการได้รับออกซิเจนเสริม")

        # Safety First: If known parameters already sum to >= 5 -> alert immediately without waiting for AVPU
        if total_score >= 5:
            return NEWSResult(
                totalScore=total_score,
                breakdown=breakdown,
                riskLevel="high",
                hasSingleParameterAlert=True,
                missingDataCount=len(pending_missing),
                calculatedAt=calc_now_str,
                isComplete=False,
                missingParameters=pending_missing,
                needsAvpuPrompt=False,
                needsOxygenPrompt=False,
            )
        else:
            # Known parameters < 5: prompt nurse to assess AVPU first
            return NEWSResult(
                totalScore=total_score,
                breakdown=breakdown,
                riskLevel="incomplete",
                hasSingleParameterAlert=has_single_alert,
                missingDataCount=len(pending_missing),
                calculatedAt="",
                isComplete=False,
                missingParameters=pending_missing,
                needsAvpuPrompt=True,
                needsOxygenPrompt=not is_oxygen_assessed and (total_score in (3, 4)),
            )

    # Rule 3: All other parameters (including AVPU) are known, except Supplemental Oxygen
    if not is_oxygen_assessed:
        if total_score >= 5:
            # >= 5 points: Alert immediately without waiting for O2
            return NEWSResult(
                totalScore=total_score,
                breakdown=breakdown,
                riskLevel="high",
                hasSingleParameterAlert=True,
                missingDataCount=1,
                calculatedAt=calc_now_str,
                isComplete=False,
                missingParameters=["ยังไม่ระบุการได้รับออกซิเจนเสริม"],
                needsAvpuPrompt=False,
                needsOxygenPrompt=False,
            )
        elif total_score in (3, 4):
            # 3-4 points: Require nurse to specify O2 before concluding (since +2 O2 reaches >= 5)
            return NEWSResult(
                totalScore=total_score,
                breakdown=breakdown,
                riskLevel="incomplete",
                hasSingleParameterAlert=has_single_alert,
                missingDataCount=1,
                calculatedAt="",
                isComplete=False,
                missingParameters=["ยังไม่ระบุการได้รับออกซิเจนเสริม (คะแนนเบื้องต้น 3–4 คะแนน)"],
                needsAvpuPrompt=False,
                needsOxygenPrompt=True,
            )
        else:
            # 0-2 points: Do not alert/prompt (even +2 O2 is <= 4 < 5), but mark score as incomplete
            return NEWSResult(
                totalScore=total_score,
                breakdown=breakdown,
                riskLevel="low",
                hasSingleParameterAlert=has_single_alert,
                missingDataCount=0,
                calculatedAt=calc_now_str,
                isComplete=False,
                missingParameters=["ยังไม่ระบุการได้รับออกซิเจนเสริม"],
                needsAvpuPrompt=False,
                needsOxygenPrompt=False,
            )

    # Risk classification for fully confirmed & complete vitals (including O2)
    if total_score >= 7:
        risk_level = "high"
    elif total_score >= 5:
        risk_level = "medium"
    elif has_single_alert:
        risk_level = "low_medium"
    else:
        risk_level = "low"

    return NEWSResult(
        totalScore=total_score,
        breakdown=breakdown,
        riskLevel=risk_level,
        hasSingleParameterAlert=has_single_alert,
        missingDataCount=0,
        calculatedAt=calc_now_str,
        isComplete=True,
        missingParameters=[],
        needsAvpuPrompt=False,
        needsOxygenPrompt=False,
    )


_SHORT_PARAM_LABELS = {
    "respiratoryRate": "RR",
    "spO2": "SpO₂",
    "oxygenSupplementation": "O₂",
    "temperature": "Temp",
    "systolicBP": "SBP",
    "heartRate": "HR",
    "avpu": "AVPU",
}


def format_news_breakdown_summary(news_res: NEWSResult) -> str:
    """Format NEWS parameter breakdown for Timeline/HIS display matching frontend formatNewsBreakdownSummary."""
    if not news_res or not getattr(news_res, "breakdown", None):
        return ""

    scored_parts = []
    for item in news_res.breakdown:
        score = getattr(item, "score", 0)
        if score and score > 0:
            param = getattr(item, "parameter", "")
            display_val = getattr(item, "displayValue", "")
            if param == "oxygenSupplementation":
                scored_parts.append(f"O₂ เสริม [+{score}]")
            else:
                short_label = _SHORT_PARAM_LABELS.get(param, getattr(item, "label", param))
                scored_parts.append(f"{short_label} {display_val} [+{score}]")

    is_incomplete = bool(
        (getattr(news_res, "missingDataCount", 0) or 0) > 0
        or getattr(news_res, "riskLevel", "") == "incomplete"
        or getattr(news_res, "isComplete", True) is False
    )

    if scored_parts:
        suffix = "; ข้อมูลบางส่วนรอประเมิน" if is_incomplete else ""
        return f"({', '.join(scored_parts)}{suffix})"
    if is_incomplete:
        return "(ข้อมูลบางส่วนรอประเมิน)"
    return "(สัญญาณชีพอยู่ในเกณฑ์ปกติทุกพารามิเตอร์)"


def build_research_evaluation_audit(
    hn: str,
    vn: Optional[str],
    input_vitals: Dict[str, Any],
    news_res: NEWSResult,
    calc_completed_at: str,
    calc_duration_ms: float,
    is_finished_treatment: bool = False,
) -> Dict[str, Any]:
    """
    Build the standardized 5-element Research Verification Audit payload (REQ-03):
      1. processing_timestamp + calc_duration_ms
      2. input_data (all vitals + GCS + AVPU + supplemental_oxygen)
      3. calculated_score (total_score, risk_level, has_single_param_3, is_complete, breakdown)
      4. alert_status + alert_reason
      5. alert_message_expected (message displayed to clinician)
    """
    total_score = int(getattr(news_res, "totalScore", 0) or 0)
    risk_level = str(getattr(news_res, "riskLevel", "low") or "low")
    has_single = bool(getattr(news_res, "hasSingleParameterAlert", False))
    is_complete = bool(getattr(news_res, "isComplete", True))
    needs_avpu = bool(getattr(news_res, "needsAvpuPrompt", False))
    needs_o2 = bool(getattr(news_res, "needsOxygenPrompt", False))

    breakdown_map: Dict[str, str] = {}
    critical_parts: list[str] = []
    for b in (getattr(news_res, "breakdown", None) or []):
        p_key = getattr(b, "parameter", "")
        p_val = getattr(b, "displayValue", "—")
        p_sc = int(getattr(b, "score", 0) or 0)
        breakdown_map[p_key] = f"{p_val} (+{p_sc})"
        if p_sc == 3:
            short_lbl = _SHORT_PARAM_LABELS.get(p_key, p_key)
            critical_parts.append(f"{short_lbl} {p_val} (+3)")

    breakdown_summary = format_news_breakdown_summary(news_res)

    if is_finished_treatment:
        alert_status = "SUPPRESSED_ALREADY_TREATED"
        alert_reason = "ผู้ป่วยสิ้นสุดการรักษาหรือแพทย์ Rule Out Sepsis แล้ว — ระงับการแจ้งเตือนซ้ำ"
        alert_message_expected = ""
    elif risk_level == "high" or total_score >= 5:
        alert_status = "TRIGGERED_SEPSIS_ALERT"
        alert_reason = f"NEWS >= 5 ({total_score} คะแนน)"
        alert_message_expected = (
            f"แจ้งเตือน — เสี่ยงติดเชื้อในกระแสเลือด (NEWS = {total_score} คะแนน)"
            + (f" {breakdown_summary}" if breakdown_summary else "")
        )
    elif has_single:
        alert_status = "TRIGGERED_SINGLE_PARAM_3"
        alert_reason = f"พารามิเตอร์เดี่ยววิกฤต +3 ({', '.join(critical_parts) or '1 พารามิเตอร์'}) ขณะที่คะแนนรวม = {total_score}"
        alert_message_expected = (
            f"แจ้งเตือนพารามิเตอร์วิกฤต (+3 คะแนน): {', '.join(critical_parts) or 'พบค่าวิกฤต'} (NEWS รวม = {total_score} คะแนน)"
        )
    elif needs_avpu or needs_o2 or risk_level == "incomplete":
        alert_status = "PROMPT_AVPU_O2_REQUIRED"
        missing_list = list(getattr(news_res, "missingParameters", None) or [])
        alert_reason = ", ".join(missing_list) if missing_list else "รอประเมิน AVPU หรือสถานะออกซิเจนเสริม (O₂)"
        alert_message_expected = f"รอประเมินเพิ่มเติมก่อนสรุปผล NEWS ({alert_reason})"
    else:
        alert_status = "NO_ALERT_LOW_RISK"
        alert_reason = f"ความเสี่ยงต่ำ (NEWS = {total_score} คะแนน และไม่มีพารามิเตอร์เดี่ยว +3)"
        alert_message_expected = ""

    return {
        "processing_timestamp": calc_completed_at,
        "calc_duration_ms": calc_duration_ms,
        "hn": hn,
        "vn": vn,
        "input_data": {
            "rr": input_vitals.get("resp_rate"),
            "spo2": input_vitals.get("spo2"),
            "temperature": input_vitals.get("temperature"),
            "sbp": input_vitals.get("sbp"),
            "dbp": input_vitals.get("dbp"),
            "heart_rate": input_vitals.get("heart_rate"),
            "gcs": input_vitals.get("gcs"),
            "avpu": input_vitals.get("assessed_avpu") or ("A" if input_vitals.get("gcs") == 15 else None),
            "supplemental_oxygen": input_vitals.get("supplemental_oxygen"),
        },
        "calculated_score": {
            "total_score": total_score,
            "risk_level": risk_level,
            "has_single_param_3": has_single,
            "is_complete": is_complete,
            "breakdown": breakdown_map,
        },
        "alert_status": alert_status,
        "alert_reason": alert_reason,
        "alert_message_expected": alert_message_expected,
    }


def parse_db_date(vstdate) -> date:
    """Safely parse various DB vstdate representations into a date object."""
    if isinstance(vstdate, datetime):
        return vstdate.date()
    if isinstance(vstdate, date):
        return vstdate
    if isinstance(vstdate, str):
        cleaned = vstdate.strip().replace('/', '-')
        try:
            return date.fromisoformat(cleaned)
        except Exception:
            pass
    return date.today()


def parse_db_time(vsttime) -> time:
    """Safely parse various DB vsttime representations (time, timedelta, str) into a time object."""
    if isinstance(vsttime, time):
        return vsttime

    # aiomysql/PyMySQL returns timedelta for MySQL TIME columns
    if isinstance(vsttime, timedelta):
        total_seconds = int(vsttime.total_seconds())
        hours = (total_seconds // 3600) % 24
        minutes = (total_seconds % 3600) // 60
        seconds = total_seconds % 60
        return time(hours, minutes, seconds)

    if isinstance(vsttime, str):
        cleaned = vsttime.strip()
        if ':' in cleaned:
            parts = cleaned.split(':')
            try:
                h = int(parts[0])
                m = int(parts[1]) if len(parts) > 1 else 0
                s = int(parts[2]) if len(parts) > 2 else 0
                return time(h, m, s)
            except (ValueError, TypeError):
                return time(0, 0, 0)
        # HOSxP format HHMM or HHMMSS
        if len(cleaned) == 4 and cleaned.isdigit():
            return time(int(cleaned[:2]), int(cleaned[2:4]), 0)
        if len(cleaned) == 6 and cleaned.isdigit():
            return time(int(cleaned[:2]), int(cleaned[2:4]), int(cleaned[4:6]))

    return time(0, 0, 0)


def row_to_arrival_iso(vstdate, vsttime) -> str:
    """Convert DB vstdate + vsttime into an ISO 8601 timestamp string (YYYY-MM-DDTHH:MM:SS)."""
    try:
        d = parse_db_date(vstdate)
        t = parse_db_time(vsttime)
        return datetime.combine(d, t).isoformat()
    except Exception as e:
        return datetime.now().isoformat()


def format_time_str(vsttime) -> str:
    """Format DB vsttime into clean 'HH:MM:SS' string."""
    t = parse_db_time(vsttime)
    return f"{t.hour:02d}:{t.minute:02d}:{t.second:02d}"


def format_date_str(vstdate) -> str:
    """Format DB vstdate into clean 'YYYY-MM-DD' string."""
    d = parse_db_date(vstdate)
    return d.isoformat()


def sex_label(sex_val) -> Optional[str]:
    """Normalize sex field to 'male'/'female'/'other'."""
    if sex_val is None:
        return None
    sv = str(sex_val).strip().lower()
    if sv in ('1', 'male', 'm', 'ชาย'):
        return 'male'
    if sv in ('2', 'female', 'f', 'หญิง'):
        return 'female'
    return 'other'


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _safe_float(val) -> Optional[float]:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _safe_int(val) -> Optional[int]:
    if val is None:
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None
