import { describe, it, expect } from 'vitest';
import {
  LOG_CATEGORIES,
  matchesLogCategory,
  buildCrossCheckSnapshotCSV,
  buildResearchCrossCheckCSV,
  buildInterventionCrossCheckCSV,
  type RealTimeCrossCheckState,
  type ResearchCrossCheckResponse,
} from '../utils/logHelpers';

describe('Cross-Check log category & CSV export builders', () => {
  it('registers CROSS_CHECK category matching Cross_Check, Alert_UI, and Data_Integrity', () => {
    expect(LOG_CATEGORIES.some((c) => c.id === 'CROSS_CHECK')).toBe(true);
    expect(matchesLogCategory('Cross_Check', 'CROSS_CHECK')).toBe(true);
    expect(matchesLogCategory('Alert_UI', 'CROSS_CHECK')).toBe(true);
    expect(matchesLogCategory('Data_Integrity', 'CROSS_CHECK')).toBe(true);
    expect(matchesLogCategory('Admin', 'CROSS_CHECK')).toBe(false);
  });

  it('builds Real-Time Cross-Check Snapshot CSV cleanly', () => {
    const snap: RealTimeCrossCheckState = {
      snapshot_id: 'XC-20261221-101500',
      checked_at: '2026-12-21 10:15:00.000',
      overall_status: 'HEALTHY',
      fetch_duration_ms: 34.5,
      within_10s_sla: true,
      source_tables: 'ovst + er_regist',
      active_ws_clients: 2,
      summary: {
        total_patients: 1,
        parity_match_count: 1,
        parity_mismatch_count: 0,
        data_parity_pct: 100,
        engine_pass_count: 1,
        engine_mismatch_count: 0,
        engine_accuracy_pct: 100,
        complete_count: 1,
        pending_avpu_o2_count: 0,
        blocked_missing_vitals_count: 0,
        alerts_triggered_count: 1,
        alerts_delivered_within_10s: 1,
        alerts_delivered_slow: 0,
        alerts_pending_display: 0,
        alerts_timeout_over_10s: 0,
        alerts_no_client_online: 0,
        avg_delivery_latency_ms: 820,
      },
      patient_checks: [
        {
          hn: '000011430',
          vn: '691221100001',
          parity_status: 'MATCH',
          parity_diffs: [],
          completeness_status: 'COMPLETE',
          calculation_blocked: false,
          api_news_score: 7,
          ref_news_score: 7,
          api_risk_level: 'high',
          ref_risk_level: 'high',
          engine_status: 'PASS',
          engine_diffs: [],
          expected_alert_status: 'TRIGGERED_SEPSIS_ALERT',
          delivery_status: 'DELIVERED_WITHIN_10S',
          dispatched_at: '2026-12-21 10:14:58.000',
          displayed_at: '2026-12-21 10:14:58.820',
          delivery_latency_ms: 820,
          has_issue: false,
        },
      ],
    };

    const csv = buildCrossCheckSnapshotCSV(snap);
    const lines = csv.split('\r\n');
    expect(lines.length).toBe(2);
    expect(lines[0]).toContain('HOSxP-API Parity');
    expect(lines[1]).toContain('XC-20261221-101500');
    expect(lines[1]).toContain('MATCH');
    expect(lines[1]).toContain('DELIVERED_WITHIN_10S');
  });

  it('builds Research Score & Clinical Cross-Check CSV and Intervention Cross-Check CSV', () => {
    const researchRes: ResearchCrossCheckResponse = {
      evaluated_at: '2026-12-21 10:20:00',
      calc_duration_ms: 1.5,
      total_rows: 1,
      complete_rows: 1,
      incomplete_blocked_rows: 0,
      score_crosscheck: {
        n_compared: 1,
        exact_agreement_count: 1,
        percentage_agreement: 100,
        within_1_point_pct: 100,
        mae: 0,
        max_abs_error: 0,
        cohens_kappa_unweighted: 1,
        weighted_kappa_linear: 1,
        weighted_kappa_quadratic: 1,
        kappa_interpretation: 'Almost Perfect',
        discrepancies: [],
      },
      clinical_crosscheck: {
        n_compared: 1,
        alert_threshold: 5,
        confusion_matrix: { tp: 1, fp: 0, fn: 0, tn: 0 },
        accuracy: { value: 100, ci_low: 20.65, ci_high: 100 },
        sensitivity: { value: 100, ci_low: 20.65, ci_high: 100 },
        specificity: { value: null, ci_low: null, ci_high: null },
        ppv: { value: 100, ci_low: 20.65, ci_high: 100 },
        npv: { value: null, ci_low: null, ci_high: null },
        f1_score: 100,
        false_negative_cases: [],
        false_positive_cases: [],
      },
      rows: [
        {
          case_id: 'XC-04',
          hn: 'MOCK004',
          resp_rate: 26,
          spo2: 90,
          temperature: 39.2,
          sbp: 88,
          heart_rate: 132,
          gcs: 14,
          assessed_avpu: 'V',
          supplemental_oxygen: true,
          calculation_blocked: false,
          system_news_score: 19,
          system_risk_level: 'high',
          system_alerted: true,
          manual_news_score: 19,
          score_diff: 0,
          score_agreement: true,
          clinical_sepsis_diagnosis: true,
          clinical_outcome: 'TP',
          note: 'Severe Septic Shock',
        },
      ],
    };

    const rCsv = buildResearchCrossCheckCSV(researchRes);
    expect(rCsv).toContain('Clinical Outcome (TP/FP/FN/TN)');
    expect(rCsv).toContain('AGREE,Sepsis,TP');

    const iCsv = buildInterventionCrossCheckCSV([
      {
        source: 'active',
        hn: '000011430',
        vn: '691221100001',
        arrival_date: '2026-12-21',
        arrival_time: '10:00:00',
        news_score: 9,
        acknowledged_at: '2026-12-21T10:01:00',
        doctor_confirmed: true,
        countdown_started_at: '2026-12-21T10:02:00',
        blood_culture_at: '10:05:00',
        lactate_at: '10:12:00',
        antibiotic_at: '10:30:00',
        iv_fluid_at: '10:35:00',
        iv_fluid_detail: 'NSS 1000 ml',
        reassessment_times: 'R1: 11:00:00',
        treatment_completed_at: null,
        outcome_label: 'In Progress',
      },
    ]);
    expect(iCsv).toContain('LIS Reference Time (Manual Audit)');
    expect(iCsv).toContain('10:05:00,10:12:00,10:30:00,10:35:00,NSS 1000 ml');
  });
});
