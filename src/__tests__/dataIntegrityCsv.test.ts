import { describe, it, expect } from 'vitest';
import {
  LOG_CATEGORIES,
  matchesLogCategory,
  extractLogSummaryBadges,
  buildDataIntegrityLogsCSV,
  buildDataIntegritySnapshotCSV,
  type DataIntegritySnapshotResponse,
} from '../utils/logHelpers';

describe('Data Integrity log helpers & CSV exports', () => {
  it('exposes DATA_INTEGRITY log category matching Data_Integrity and HOSxP_DB', () => {
    expect(LOG_CATEGORIES.some((c) => c.id === 'DATA_INTEGRITY')).toBe(true);
    expect(matchesLogCategory('Data_Integrity', 'DATA_INTEGRITY')).toBe(true);
    expect(matchesLogCategory('HOSxP_DB', 'DATA_INTEGRITY')).toBe(true);
    expect(matchesLogCategory('Clinical_Treatment', 'DATA_INTEGRITY')).toBe(false);
  });

  it('extracts Data Integrity completeness, fetch SLA, and anomaly badges', () => {
    const badges = extractLogSummaryBadges({
      hn: '000012345',
      vn: '691216100101',
      completeness_status: 'INCOMPLETE_MISSING_VITALS',
      fetch_metadata: { fetch_duration_ms: 12500, within_10s_sla: false },
      anomalies: ['SLOW_FETCH_OVER_10S', 'MISSING_CORE_VITALS'],
    });
    expect(badges.some((b) => b.key === 'di_blocked' && b.tone === 'red')).toBe(true);
    expect(badges.some((b) => b.key === 'di_fetch_ms' && b.text.includes('>10s'))).toBe(true);
    expect(badges.some((b) => b.key === 'di_anomalies' && b.text.includes('SLOW_FETCH_OVER_10S'))).toBe(true);
  });

  it('builds structured Data Integrity Logs CSV preserving pulled values and anomalies', () => {
    const csv = buildDataIntegrityLogsCSV([
      {
        id: 101,
        timestamp: '2026-12-16 10:15:05',
        level: 'Warning',
        component: 'Data_Integrity',
        message: 'Data Integrity [ข้อมูลสัญญาณชีพไม่ครบ] HN 000012345',
        details: {
          event: 'data_integrity_new_patient',
          fetch_metadata: {
            fetched_at: '2026-12-16 10:15:05.120',
            fetch_duration_ms: 38.4,
            within_10s_sla: true,
            connection_status: 'CONNECTED',
            source_tables: 'ovst + er_regist + opdscreen',
          },
          pulled_data: {
            hn: '000012345',
            vn: '691216100101',
            vstdate: '2026-12-16',
            vsttime: '10:15:00',
            age: 62,
            sex: 'male',
            chief_complaint: 'ไข้สูง, หนาวสั่น',
            sbp: 120,
            dbp: 80,
            resp_rate: null,
            heart_rate: 95,
            temperature: 38.8,
            spo2: 96,
            gcs: 15,
            avpu: 'A',
            supplemental_oxygen: false,
          },
          completeness: {
            completeness_status: 'INCOMPLETE_MISSING_VITALS',
            calculation_blocked: true,
            news_score: 0,
            risk_level: 'incomplete',
            present_fields: ['sbp', 'dbp', 'heart_rate', 'temperature', 'spo2', 'gcs'],
            missing_fields: ['อัตราการหายใจ (RR)'],
            missing_admission_fields: [],
          },
          anomalies: ['MISSING_CORE_VITALS'],
          anomaly_details: ['ขาดสัญญาณชีพหลัก (อัตราการหายใจ (RR))'],
        },
      },
    ]);

    const lines = csv.split('\r\n');
    expect(lines.length).toBe(2);
    expect(lines[0]).toContain('Fetched At,Fetch Duration (ms),Within 10s SLA,Connection Status');
    expect(lines[0]).toContain('Completeness Status,Calculation Blocked,NEWS Score');
    expect(lines[1]).toContain('38.4,PASS,CONNECTED');
    expect(lines[1]).toContain('"ไข้สูง, หนาวสั่น"');
    expect(lines[1]).toContain('INCOMPLETE_MISSING_VITALS,TRUE,0,incomplete');
    expect(lines[1]).toContain('MISSING_CORE_VITALS');
  });

  it('builds side-by-side Data Integrity Audit Snapshot CSV for all patients', () => {
    const snapshot: DataIntegritySnapshotResponse = {
      snapshot_id: 'DI-20261216-102000',
      fetched_at: '2026-12-16 10:20:00.000',
      fetch_duration_ms: 41.2,
      within_10s_sla: true,
      connection_status: 'CONNECTED',
      source_tables: 'ovst + er_regist + opdscreen + er_nursing_detail + vn_stat + patient',
      summary: {
        total_patients: 1,
        complete_count: 1,
        incomplete_missing_vitals_count: 0,
        incomplete_pending_avpu_o2_count: 0,
        calculation_blocked_count: 0,
        anomaly_count: 0,
        anomaly_counts: {},
        within_10s_sla: true,
      },
      records: [
        {
          fetch_metadata: {
            fetched_at: '2026-12-16 10:20:00.000',
            fetch_duration_ms: 41.2,
            within_10s_sla: true,
            connection_status: 'CONNECTED',
            source_tables: 'ovst + er_regist + opdscreen',
          },
          pulled_data: {
            hn: '000011430',
            vn: '691216100101',
            vstdate: '2026-12-16',
            vsttime: '10:00:00',
            age: 45,
            sex: 'female',
            chief_complaint: 'หายใจหอบเหนื่อย',
            weight: 55,
            height: 160,
            sbp: 110,
            dbp: 70,
            resp_rate: 22,
            heart_rate: 102,
            temperature: 38.2,
            spo2: 95,
            gcs: 15,
            avpu: 'A',
            supplemental_oxygen: true,
          },
          completeness: {
            completeness_status: 'COMPLETE',
            is_complete: true,
            present_fields: ['sbp', 'dbp', 'resp_rate', 'heart_rate', 'temperature', 'spo2', 'gcs', 'avpu', 'supplemental_oxygen'],
            missing_fields: [],
            missing_core_vitals: [],
            missing_admission_fields: [],
            calculation_blocked: false,
            news_score: 7,
            risk_level: 'high',
          },
          anomalies: [],
          anomaly_details: [],
          has_anomaly: false,
        },
      ],
    };

    const csv = buildDataIntegritySnapshotCSV(snapshot);
    const lines = csv.split('\r\n');
    expect(lines.length).toBe(2);
    expect(lines[0].startsWith('Snapshot ID,Fetched At,Fetch Duration (ms),Within 10s SLA')).toBe(true);
    expect(lines[1]).toContain('DI-20261216-102000');
    expect(lines[1]).toContain('000011430');
    expect(lines[1]).toContain('Supplemental O2,COMPLETE,FALSE,7,high');
  });
});
