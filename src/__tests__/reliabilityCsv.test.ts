import { describe, it, expect } from 'vitest';
import {
  TEMPLATE_RELIABILITY_CSV,
  buildReliabilityResultCSV,
  type ReliabilityRunResponse,
} from '../utils/reliabilityCsv';

describe('Reliability CSV Template & Result Export', () => {
  it('provides a valid 10-case template CSV covering NEWS 2012 parameters', () => {
    const lines = TEMPLATE_RELIABILITY_CSV.trim().split(/\r?\n/);
    expect(lines.length).toBe(11); // 1 header + 10 cases
    expect(lines[0]).toContain('case_id');
    expect(lines[0]).toContain('resp_rate');
    expect(lines[0]).toContain('supplemental_oxygen');
    expect(lines[0]).toContain('expected_news_score');
    expect(lines[0]).toContain('expected_alert_status');
  });

  it('builds structured UTF-8 Result CSV with per-parameter scores and <= 10s SLA columns', () => {
    const mockRun: ReliabilityRunResponse = {
      run_id: 'REL-20261216-204500-ABC123',
      processed_at: '2026-12-16 20:45:00.120',
      isolated_mode: true,
      summary: {
        total_cases: 1,
        parse_duration_ms: 0.4,
        batch_total_calc_ms: 0.85,
        avg_row_calc_ms: 0.85,
        hosxp_fetch_status: 'connected',
        hosxp_fetch_duration_ms: 21.5,
        hosxp_er_rows_fetched: 88,
        combined_fetch_plus_calc_ms: 22.75,
        sla_limit_ms: 10000,
        within_10s_sla: true,
        sla_verdict: 'PASS',
        status_counts: { TRIGGERED_SEPSIS_ALERT: 1 },
        score_checked: 1,
        score_matched: 1,
        score_match_rate: 100,
        status_checked: 1,
        status_matched: 1,
        status_match_rate: 100,
      },
      results: [
        {
          row_index: 1,
          case_id: 'CASE-007',
          hn: 'MOCK-0007',
          processed_at: '2026-12-16 20:45:00.121',
          resp_rate: 26,
          spo2: 92,
          supplemental_oxygen: 1,
          temperature: 38.8,
          sbp: 95,
          dbp: 60,
          heart_rate: 115,
          gcs: 15,
          avpu: 'A',
          score_rr: 3,
          score_spo2: 2,
          score_o2: 2,
          score_temp: 1,
          score_sbp: 2,
          score_hr: 2,
          score_avpu: 0,
          calculated_news_score: 12,
          risk_level: 'high',
          is_complete: true,
          has_single_param_3: true,
          alert_status: 'TRIGGERED_SEPSIS_ALERT',
          alert_reason: 'NEWS >= 5 (12 คะแนน)',
          alert_message_expected: 'แจ้งเตือน — เสี่ยงติดเชื้อในกระแสเลือด (NEWS = 12 คะแนน)',
          expected_news_score: 12,
          score_match: true,
          expected_alert_status: 'TRIGGERED_SEPSIS_ALERT',
          status_match: true,
          row_calc_duration_ms: 0.85,
        },
      ],
    };

    const csv = buildReliabilityResultCSV(mockRun, 45.2);
    const lines = csv.split('\r\n');
    expect(lines.length).toBe(2);
    expect(lines[0]).toContain('score_rr,score_spo2,score_o2,score_temp,score_sbp,score_hr,score_avpu');
    expect(lines[0]).toContain('hosxp_fetch_duration_ms,combined_fetch_plus_calc_ms,client_round_trip_ms,within_10s_sla');
    expect(lines[1]).toContain('CASE-007');
    expect(lines[1]).toContain(',3,2,2,1,2,2,0,12,high,');
    expect(lines[1]).toContain('MATCH');
    expect(lines[1]).toContain('21.5,22.75,45.2,PASS');
  });
});
