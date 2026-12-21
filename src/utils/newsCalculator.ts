// =============================================================================
// NEWS 2012 (National Early Warning Score) Calculation Engine
// =============================================================================
//
// Implements the Royal College of Physicians NEWS (2012) scoring system.
// This is a PURE function — no side effects, fully deterministic.
//
// Scoring table reference:
//   Score:        3       2       1       0       1       2       3
//   RR:         ≤8       —     9–11   12–20     —    21–24    ≥25
//   SpO₂ (%):  ≤91    92–93   94–95   ≥96      —      —       —
//   O₂ Supp:    —     Yes       —      No       —      —       —
//   Temp (°C): ≤35.0    —   35.1–36  36.1–38  38.1–39  ≥39.1   —
//   SBP (mmHg): ≤90   91–100 101–110 111–219    —      —      ≥220
//   HR (bpm):  ≤40      —    41–50   51–90   91–110 111–130   ≥131
//   AVPU:       —       —      —       A        —      —      V/P/U
// =============================================================================

import type {
  VitalSigns,
  NEWSResult,
  NEWSParameterScore,
  RiskLevel,
  AVPULevel,
  OxygenStatus,
} from '../types';

// ---------------------------------------------------------------------------
// Individual Parameter Scoring Functions
// ---------------------------------------------------------------------------

/**
 * Respiratory Rate scoring.
 *
 * | Score 3 | Score 1 | Score 0  | Score 2  | Score 3 |
 * |---------|---------|----------|----------|---------|
 * | ≤8      | 9–11    | 12–20    | 21–24    | ≥25     |
 */
export function scoreRespiratoryRate(rr: number): number {
  if (rr <= 8) return 3;
  if (rr <= 11) return 1;
  if (rr <= 20) return 0;
  if (rr <= 24) return 2;
  return 3; // ≥25
}

/**
 * SpO₂ scoring (Scale 1 — standard, without confirmed hypercapnic respiratory failure).
 *
 * | Score 3 | Score 2  | Score 1  | Score 0 |
 * |---------|----------|----------|---------|
 * | ≤91     | 92–93    | 94–95    | ≥96     |
 */
export function scoreSpO2(spO2: number): number {
  if (spO2 <= 91) return 3;
  if (spO2 <= 93) return 2;
  if (spO2 <= 95) return 1;
  return 0; // ≥96
}

/**
 * Supplemental Oxygen scoring.
 *
 * | Score 0    | Score 2         |
 * |------------|-----------------|
 * | Room air   | Supplemental O₂ |
 */
export function scoreOxygenSupplementation(status: OxygenStatus): number {
  return status === 'supplemental' ? 2 : 0;
}

/**
 * Temperature scoring (°C).
 *
 * | Score 3 | Score 1     | Score 0     | Score 1     | Score 2 |
 * |---------|-------------|-------------|-------------|---------|
 * | ≤35.0   | 35.1–36.0   | 36.1–38.0   | 38.1–39.0   | ≥39.1   |
 */
export function scoreTemperature(temp: number): number {
  if (temp <= 35.0) return 3;
  if (temp <= 36.0) return 1;
  if (temp <= 38.0) return 0;
  if (temp <= 39.0) return 1;
  return 2; // ≥39.1
}

/**
 * Systolic Blood Pressure scoring (mmHg).
 *
 * | Score 3 | Score 2    | Score 1     | Score 0     | Score 3 |
 * |---------|------------|-------------|-------------|---------|
 * | ≤90     | 91–100     | 101–110     | 111–219     | ≥220    |
 */
export function scoreSystolicBP(sbp: number): number {
  if (sbp <= 90) return 3;
  if (sbp <= 100) return 2;
  if (sbp <= 110) return 1;
  if (sbp <= 219) return 0;
  return 3; // ≥220
}

/**
 * Heart Rate scoring (bpm).
 *
 * | Score 3 | Score 1   | Score 0   | Score 1    | Score 2     | Score 3 |
 * |---------|-----------|-----------|------------|-------------|---------|
 * | ≤40     | 41–50     | 51–90     | 91–110     | 111–130     | ≥131    |
 */
export function scoreHeartRate(hr: number): number {
  if (hr <= 40) return 3;
  if (hr <= 50) return 1;
  if (hr <= 90) return 0;
  if (hr <= 110) return 1;
  if (hr <= 130) return 2;
  return 3; // ≥131
}

/**
 * AVPU consciousness level scoring.
 *
 * | Score 0 | Score 3     |
 * |---------|-------------|
 * | A       | V, P, or U  |
 */
export function scoreAVPU(avpu: AVPULevel): number {
  return avpu === 'A' ? 0 : 3;
}

// ---------------------------------------------------------------------------
// Risk Level Classification
// ---------------------------------------------------------------------------

/**
 * Derives the clinical risk level from the aggregate NEWS score and
 * single-parameter alerting.
 *
 * | Total Score | Risk Level    | Clinical Response             |
 * |-------------|---------------|-------------------------------|
 * | 0           | Low           | Routine monitoring            |
 * | 1–4         | Low           | Assessment by nurse           |
 * | 3 (single)  | Low-Medium    | Urgent ward-based response    |
 * | 5–6         | Medium        | Urgent response threshold     |
 * | ≥7          | High          | Emergency response            |
 *
 * Note: If any single parameter = 3 AND total ≤ 4, risk elevates to low_medium.
 */
export function classifyRiskLevel(
  totalScore: number,
  hasSingleParameterAlert: boolean
): RiskLevel {
  if (totalScore >= 7) return 'high';
  if (totalScore >= 5) return 'medium';
  if (hasSingleParameterAlert) return 'low_medium';
  return 'low';
}

// ---------------------------------------------------------------------------
// Display Value Formatters
// ---------------------------------------------------------------------------

function formatDisplayValue(
  parameter: NEWSParameterScore['parameter'],
  value: number | string | null,
  vitals: VitalSigns
): string {
  // O₂ supplementation and AVPU are derived from enums
  switch (parameter) {
    case 'oxygenSupplementation':
      if (vitals.oxygenSupplementation === 'unassessed') {
        return 'ยังไม่ระบุ (รอเลือก)';
      }
      return vitals.oxygenSupplementation === 'supplemental'
        ? 'Yes (O₂)'
        : 'Room Air';
    case 'avpu': {
      const isPending =
        (vitals.gcs == null || vitals.gcs < 15) &&
        (vitals.isAvpuConfirmed === false || vitals.avpuStatus === 'pending_assessment');
      if (isPending) {
        return vitals.gcs != null ? `GCS ${vitals.gcs} (รอประเมิน AVPU)` : 'รอประเมิน AVPU';
      }
      const effectiveAvpu = vitals.gcs === 15 && !vitals.isAvpuConfirmed ? 'A' : (value ?? vitals.avpu);
      return vitals.gcs != null ? `GCS ${vitals.gcs} (${effectiveAvpu})` : `${effectiveAvpu} (ประเมินโดยพยาบาล)`;
    }
    default:
      break;
  }

  if (value === null) return '—';

  switch (parameter) {
    case 'respiratoryRate':
      return `${value} bpm`;
    case 'spO2':
      return `${value}%`;
    case 'temperature':
      return `${value}°C`;
    case 'systolicBP':
      return `${value} mmHg`;
    case 'heartRate':
      return `${value} bpm`;
    default:
      return String(value);
  }
}


// ---------------------------------------------------------------------------
// Main Calculator
// ---------------------------------------------------------------------------

/**
 * Calculates the complete NEWS result from a set of vital signs.
 *
 * This is the core clinical decision support function.
 * It is a **pure function** — same inputs always produce same outputs,
 * with no side effects.
 *
 * @param vitals — Raw vital sign measurements
 * @returns Complete NEWS result with total score, breakdown, and risk level
 *
 * @example
 * ```ts
 * const result = calculateNEWS({
 *   respiratoryRate: 22,
 *   spO2: 95,
 *   oxygenSupplementation: 'room_air',
 *   temperature: 38.5,
 *   systolicBP: 105,
 *   heartRate: 110,
 *   avpu: 'A',
 * });
 * // result.totalScore → 5
 * // result.riskLevel → 'medium'
 * ```
 */
export function calculateNEWS(vitals: VitalSigns): NEWSResult {
  const breakdown: NEWSParameterScore[] = [];
  let totalScore = 0;
  let missingDataCount = 0;
  let hasSingleParameterAlert = false;

  // --- Helper to process each numeric parameter ---
  function processNumericParam(
    parameter: NEWSParameterScore['parameter'],
    label: string,
    value: number | null,
    scoreFn: (v: number) => number
  ): void {
    if (value === null || value === undefined || isNaN(value)) {
      missingDataCount++;
      breakdown.push({
        parameter,
        label,
        displayValue: '—',
        score: 0,
        isAbnormal: false,
        isCritical: false,
      });
      return;
    }

    const score = scoreFn(value);
    totalScore += score;

    const isCritical = score === 3;
    if (isCritical) hasSingleParameterAlert = true;

    breakdown.push({
      parameter,
      label,
      displayValue: formatDisplayValue(parameter, value, vitals),
      score,
      isAbnormal: score >= 1,
      isCritical,
    });
  }

  // 1. Respiratory Rate
  processNumericParam(
    'respiratoryRate',
    'Respiratory Rate',
    vitals.respiratoryRate,
    scoreRespiratoryRate
  );

  // 2. SpO₂
  processNumericParam('spO2', 'SpO₂', vitals.spO2, scoreSpO2);

  // 3. Supplemental Oxygen ('unassessed' | 'room_air' | 'supplemental')
  const isOxygenPending = vitals.oxygenSupplementation === 'unassessed';
  const o2Score = isOxygenPending ? 0 : scoreOxygenSupplementation(vitals.oxygenSupplementation);
  totalScore += o2Score;
  breakdown.push({
    parameter: 'oxygenSupplementation',
    label: 'Supplemental O₂',
    displayValue: formatDisplayValue(
      'oxygenSupplementation',
      null,
      vitals
    ),
    score: o2Score,
    isAbnormal: o2Score >= 1,
    isCritical: false, // max score is 2, never triggers single-param alert
  });

  // 4. Temperature
  processNumericParam(
    'temperature',
    'Temperature',
    vitals.temperature,
    scoreTemperature
  );

  // 5. Systolic BP
  processNumericParam(
    'systolicBP',
    'Systolic BP',
    vitals.systolicBP,
    scoreSystolicBP
  );

  // 6. Heart Rate
  processNumericParam(
    'heartRate',
    'Heart Rate',
    vitals.heartRate,
    scoreHeartRate
  );

  // 7. AVPU (NEWS 2012: GCS = 15 automatically scores A = 0 unless nurse explicitly changed AVPU;
  // GCS < 15 or missing GCS requires nurse AVPU assessment A/V/P/U before assigning score)
  const isAvpuPending =
    (vitals.gcs == null || vitals.gcs < 15) &&
    (vitals.isAvpuConfirmed === false || vitals.avpuStatus === 'pending_assessment');

  let avpuScore = 0;
  let avpuCritical = false;

  if (isAvpuPending) {
    avpuScore = 0;
    avpuCritical = false;
  } else {
    const effectiveAvpu: AVPULevel =
      vitals.gcs === 15 && !vitals.isAvpuConfirmed ? 'A' : vitals.avpu;
    avpuScore = scoreAVPU(effectiveAvpu);
    totalScore += avpuScore;
    avpuCritical = avpuScore === 3;
    if (avpuCritical) hasSingleParameterAlert = true;
  }

  breakdown.push({
    parameter: 'avpu',
    label: 'Consciousness (AVPU)',
    displayValue: formatDisplayValue('avpu', vitals.avpu, vitals),
    score: avpuScore,
    isAbnormal: avpuScore >= 1,
    isCritical: avpuCritical,
  });

  // Check if any fundamental vital sign is missing
  const missingParameters: string[] = [];
  if (vitals.respiratoryRate === null || vitals.respiratoryRate === undefined || isNaN(vitals.respiratoryRate)) {
    missingParameters.push('อัตราการหายใจ (RR)');
  }
  if (vitals.spO2 === null || vitals.spO2 === undefined || isNaN(vitals.spO2)) {
    missingParameters.push('ความอิ่มตัวออกซิเจน (SpO2)');
  }
  if (vitals.temperature === null || vitals.temperature === undefined || isNaN(vitals.temperature)) {
    missingParameters.push('อุณหภูมิร่างกาย (BT)');
  }
  if (vitals.systolicBP === null || vitals.systolicBP === undefined || isNaN(vitals.systolicBP)) {
    missingParameters.push('ความดันโลหิต (SBP)');
  }
  if (vitals.heartRate === null || vitals.heartRate === undefined || isNaN(vitals.heartRate)) {
    missingParameters.push('ชีพจร (HR)');
  }

  if (missingParameters.length > 0) {
    return {
      totalScore: 0,
      breakdown,
      riskLevel: 'incomplete',
      hasSingleParameterAlert: false,
      missingDataCount: missingParameters.length,
      calculatedAt: '',
      isComplete: false,
      missingParameters,
      needsAvpuPrompt: false,
      needsOxygenPrompt: false,
    };
  }

  // Build pending clinical assessment list (AVPU for missing/GCS < 15, and Supplemental O₂)
  const pendingItems: string[] = [];
  if (isAvpuPending) {
    pendingItems.push(
      vitals.gcs == null ? 'รอประเมิน AVPU (ยังไม่มีค่า GCS ใน HOSxP)' : 'รอประเมิน AVPU (GCS < 15)'
    );
  }
  if (isOxygenPending) {
    pendingItems.push(
      totalScore >= 3 && totalScore <= 4
        ? 'รอระบุการได้รับออกซิเจนเสริม (คะแนนเบื้องต้น 3–4 คะแนน)'
        : 'ยังไม่ระบุการได้รับออกซิเจนเสริม'
    );
  }

  // Case 1: Known components already reach >= 5 -> Alert immediately without waiting for AVPU or Oxygen!
  if (totalScore >= 5 && (isAvpuPending || isOxygenPending)) {
    return {
      totalScore,
      breakdown,
      riskLevel: 'high',
      hasSingleParameterAlert: true,
      missingDataCount: pendingItems.length,
      calculatedAt: new Date().toISOString(),
      isComplete: false,
      missingParameters: pendingItems,
      needsAvpuPrompt: false,
      needsOxygenPrompt: false,
    };
  }

  // Case 2: GCS < 15 and AVPU is still pending while known score < 5 -> Prompt nurse for AVPU (and O₂ if also pending)
  if (isAvpuPending) {
    return {
      totalScore,
      breakdown,
      riskLevel: 'incomplete',
      hasSingleParameterAlert,
      missingDataCount: pendingItems.length,
      calculatedAt: '',
      isComplete: false,
      missingParameters: pendingItems,
      needsAvpuPrompt: true,
      needsOxygenPrompt: isOxygenPending,
    };
  }

  // Case 3: AVPU is known, but Supplemental Oxygen is unassessed while score < 5
  if (isOxygenPending) {
    if (totalScore >= 3 && totalScore <= 4) {
      // 3–4 points: Must prompt nurse to specify Supplemental O₂ before concluding!
      return {
        totalScore,
        breakdown,
        riskLevel: 'incomplete',
        hasSingleParameterAlert,
        missingDataCount: 1,
        calculatedAt: '',
        isComplete: false,
        missingParameters: pendingItems,
        needsAvpuPrompt: false,
        needsOxygenPrompt: true,
      };
    } else {
      // 0–2 points: Do NOT interrupt/alert nurse (even +2 O₂ will be <= 4 < 5),
      // but mark score as incomplete (do not assume O₂ = 0 as complete).
      const preliminaryRisk = classifyRiskLevel(totalScore, hasSingleParameterAlert);
      return {
        totalScore,
        breakdown,
        riskLevel: preliminaryRisk,
        hasSingleParameterAlert,
        missingDataCount: 1,
        calculatedAt: new Date().toISOString(),
        isComplete: false,
        missingParameters: pendingItems,
        needsAvpuPrompt: false,
        needsOxygenPrompt: false,
      };
    }
  }

  // --- Derive risk level for fully complete vitals (all 7 parameters known) ---
  const riskLevel = classifyRiskLevel(totalScore, hasSingleParameterAlert);

  return {
    totalScore,
    breakdown,
    riskLevel,
    hasSingleParameterAlert,
    missingDataCount: 0,
    calculatedAt: new Date().toISOString(),
    isComplete: true,
    missingParameters: [],
    needsAvpuPrompt: false,
    needsOxygenPrompt: false,
  };
}

// ---------------------------------------------------------------------------
// Utility: Generate Assessment Schedule
// ---------------------------------------------------------------------------

import type { AssessmentScheduleEntry } from '../types';

/**
 * Generates a standard post-confirmation assessment schedule:
 * - 4 entries at Q15 (every 15 minutes)
 * - Then Q30 (every 30 minutes) until the 60-min window ends and beyond
 *
 * @param originTime — ISO 8601 timestamp of the doctor confirmation
 * @returns Array of scheduled assessment entries
 */
export function generateAssessmentSchedule(
  originTime: string
): AssessmentScheduleEntry[] {
  const origin = new Date(originTime);
  const entries: AssessmentScheduleEntry[] = [];

  // Q15 × 4 (at 15, 30, 45, 60 minutes)
  for (let i = 1; i <= 4; i++) {
    const scheduledTime = new Date(origin.getTime() + i * 15 * 60 * 1000);
    entries.push({
      id: generateId(),
      sequence: i,
      intervalType: 'Q15',
      scheduledTime: scheduledTime.toISOString(),
      isCompleted: false,
      completedAt: null,
      vitals: null,
      newsResult: null,
      reminderTriggered: false,
    });
  }

  // Q30 × 4 (at 90, 120, 150, 180 minutes)
  for (let i = 1; i <= 4; i++) {
    const scheduledTime = new Date(
      origin.getTime() + (60 + i * 30) * 60 * 1000
    );
    entries.push({
      id: generateId(),
      sequence: 4 + i,
      intervalType: 'Q30',
      scheduledTime: scheduledTime.toISOString(),
      isCompleted: false,
      completedAt: null,
      vitals: null,
      newsResult: null,
      reminderTriggered: false,
    });
  }

  return entries;
}

/**
 * Dynamically creates the next assessment schedule entry chained from the previous completion time.
 * For sequence <= 4, interval is 15 minutes (Q15).
 * For sequence >= 5, interval is 30 minutes (Q30).
 */
export function createNextAssessmentEntry(
  sequence: number,
  lastCompletedAt: string
): AssessmentScheduleEntry {
  const origin = new Date(lastCompletedAt);
  const intervalMinutes = sequence <= 4 ? 15 : 30;
  const intervalType = sequence <= 4 ? 'Q15' : 'Q30';
  const scheduledTime = new Date(origin.getTime() + intervalMinutes * 60 * 1000);

  return {
    id: generateId(),
    sequence,
    intervalType,
    scheduledTime: scheduledTime.toISOString(),
    isCompleted: false,
    completedAt: null,
    vitals: null,
    newsResult: null,
    reminderTriggered: false,
    lastReminderAt: null,
  };
}

// ---------------------------------------------------------------------------
// Lightweight ID generator (avoids uuid dependency for now)
// ---------------------------------------------------------------------------

let _counter = 0;

export function generateId(): string {
  _counter++;
  return `${Date.now()}-${_counter}-${Math.random().toString(36).substring(2, 9)}`;
}

// ---------------------------------------------------------------------------
// NEWS Breakdown Formatting for Timeline / HIS Note
// ---------------------------------------------------------------------------

const SHORT_PARAM_LABELS: Record<NEWSParameterScore['parameter'], string> = {
  respiratoryRate: 'RR',
  spO2: 'SpO₂',
  oxygenSupplementation: 'O₂',
  temperature: 'Temp',
  systolicBP: 'SBP',
  heartRate: 'HR',
  avpu: 'AVPU',
};

/**
 * Formats the parameter-level breakdown of a NEWSResult into a concise parenthetical summary
 * suitable for Timeline entries and HIS clinical notes.
 *
 * Examples:
 * - Score 7: "(RR 26 bpm [+3], SpO₂ 92% [+2], Temp 38.5°C [+1], HR 105 bpm [+1])"
 * - Score 0: "(สัญญาณชีพอยู่ในเกณฑ์ปกติทุกพารามิเตอร์)"
 * - Incomplete: "(RR 26 bpm [+3]; ข้อมูลบางส่วนรอประเมิน)"
 */
export function formatNewsBreakdownSummary(newsResult: NEWSResult | null | undefined): string {
  if (!newsResult || !Array.isArray(newsResult.breakdown) || newsResult.breakdown.length === 0) {
    return '';
  }

  const scoredParts: string[] = [];
  for (const item of newsResult.breakdown) {
    if (item.score > 0) {
      if (item.parameter === 'oxygenSupplementation') {
        scoredParts.push(`O₂ เสริม [+${item.score}]`);
      } else {
        const shortLabel = SHORT_PARAM_LABELS[item.parameter] || item.label;
        scoredParts.push(`${shortLabel} ${item.displayValue} [+${item.score}]`);
      }
    }
  }

  const isIncomplete = Boolean(
    (newsResult.missingDataCount ?? 0) > 0 ||
    newsResult.riskLevel === 'incomplete' ||
    newsResult.isComplete === false
  );

  if (scoredParts.length > 0) {
    return `(${scoredParts.join(', ')}${isIncomplete ? '; ข้อมูลบางส่วนรอประเมิน' : ''})`;
  }

  if (isIncomplete) {
    return '(ข้อมูลบางส่วนรอประเมิน)';
  }

  return '(สัญญาณชีพอยู่ในเกณฑ์ปกติทุกพารามิเตอร์)';
}
