import { describe, it, expect, vi, beforeEach } from 'vitest';
import { useRTSASStore } from '../store/useRTSASStore';
import { parseJwtExpMs, getRemainingSessionMs, authFetch } from '../utils/authSession';
import { buildResearchEvidenceCSV } from '../utils/logHelpers';

function makeMockJwt(expSeconds: number): string {
  const header = Buffer.from(JSON.stringify({ alg: 'HS256', typ: 'JWT' })).toString('base64url');
  const payload = Buffer.from(JSON.stringify({ sub: '1', username: 'nurse1', exp: expSeconds })).toString('base64url');
  return `${header}.${payload}.signature`;
}

describe('REQ-01: 8-Hour Shift Auto-Logout & 401 Interceptor', () => {
  beforeEach(() => {
    useRTSASStore.setState({
      isAuthenticated: false,
      currentUser: null,
      isHNRevealed: false,
      ui: {
        ...useRTSASStore.getState().ui,
        modal: { activeModal: null, modalData: null },
      },
    });
  });

  it('decodes JWT exp accurately and calculates remaining shift milliseconds', () => {
    const nowSec = Math.floor(Date.now() / 1000);
    const eightHoursLater = nowSec + 8 * 3600;
    const token = makeMockJwt(eightHoursLater);

    expect(parseJwtExpMs(token)).toBe(eightHoursLater * 1000);
    const remaining = getRemainingSessionMs(token, nowSec * 1000);
    expect(remaining).toBe(8 * 3600 * 1000);
    expect(parseJwtExpMs('invalid-token')).toBeNull();
    expect(parseJwtExpMs(null)).toBeNull();
  });

  it('logoutUser("shift_expired") clears auth, masks HN (PDPA), and logs auto_logout_shift_expired', () => {
    const origFetch = globalThis.fetch;
    const mockFetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
    globalThis.fetch = mockFetch as unknown as typeof fetch;

    try {
      useRTSASStore.setState({
        isAuthenticated: true,
        currentUser: {
          username: 'nurse_er',
          firstname: 'สุกัญญา',
          lastname: 'ใจดี',
          role: 'nurse',
          name: 'สุกัญญา ใจดี',
        },
        isHNRevealed: true,
      });

      useRTSASStore.getState().logoutUser('shift_expired');

      const st = useRTSASStore.getState();
      expect(st.isAuthenticated).toBe(false);
      expect(st.currentUser).toBeNull();
      expect(st.isHNRevealed).toBe(false);

      const logCall = mockFetch.mock.calls.find(([url]) => url === '/api/logs/event');
      expect(logCall).toBeDefined();
      const body = JSON.parse(logCall![1].body);
      expect(body.details?.event).toBe('auto_logout_shift_expired');
      expect(body.details?.reason).toBe('shift_expired');
    } finally {
      globalThis.fetch = origFetch;
    }
  });

  it('authFetch intercepts 401 Unauthorized and forces logout + login modal', async () => {
    const origFetch = globalThis.fetch;
    const mockFetch = vi.fn().mockResolvedValue({ status: 401, ok: false });
    globalThis.fetch = mockFetch as unknown as typeof fetch;

    try {
      useRTSASStore.setState({
        isAuthenticated: true,
        currentUser: {
          username: 'admin1',
          firstname: 'IT',
          lastname: 'Admin',
          role: 'it_admin',
          name: 'IT Admin',
        },
        isHNRevealed: true,
      });

      const res = await authFetch('/auth/users');
      expect(res.status).toBe(401);

      const st = useRTSASStore.getState();
      expect(st.isAuthenticated).toBe(false);
      expect(st.isHNRevealed).toBe(false);
      expect(st.ui.modal.activeModal).toBe('auth');
    } finally {
      globalThis.fetch = origFetch;
    }
  });
});

describe('REQ-02: Multi-Device Concurrency & Sync', () => {
  it('syncServerTreatmentStatus syncs assessment_schedule_json, merges timeline_json, and dismisses single_param_alert & reminder', () => {
    const mockPatient: any = {
      id: 'pt_sync_2dev',
      hn: '000012345',
      vn: '691215100001',
      fullName: 'ผู้ป่วย 2 เครื่อง',
      currentRiskLevel: 'high',
      hasSepsisAlert: true,
      latestNewsScore: 6,
      arrivalTime: '2026-12-15T10:00:00',
      latestVitals: {
        respiratoryRate: 24,
        spO2: 94,
        oxygenSupplementation: 'room_air',
        temperature: 38.5,
        systolicBP: 105,
        diastolicBP: 65,
        heartRate: 112,
        gcs: 15,
        avpu: 'A',
        avpuStatus: 'confirmed',
        isAvpuConfirmed: true,
      },
    };

    useRTSASStore.setState({
      patients: [mockPatient],
      selectedPatient: mockPatient,
      timeline: [
        {
          id: 'ev_local_1',
          timestamp: '2026-12-15T10:01:00.000Z',
          actionText: '✓ พยาบาลประเมินซ้ำ',
          color: 'blue',
          actor: 'พยาบาล A',
        },
      ],
      ui: {
        ...useRTSASStore.getState().ui,
        modal: { activeModal: 'single_param_alert', modalData: { hn: '000012345', newsScore: 3 } },
      },
    });

    const remoteSchedule = {
      patientId: 'pt_sync_2dev',
      generatedAt: '2026-12-15T10:05:00.000Z',
      originTime: '2026-12-15T10:05:00.000Z',
      entries: [
        {
          id: 'round_1',
          sequence: 1,
          intervalType: 'Q15',
          scheduledTime: '2026-12-15T10:20:00.000Z',
          isCompleted: true,
          completedAt: '2026-12-15T10:21:00.000Z',
          vitals: null,
          newsResult: null,
          reminderTriggered: true,
        },
      ],
    };

    const remoteTimeline = [
      {
        id: 'ev_remote_2',
        timestamp: '2026-12-15T10:21:00.000Z',
        actionText: '🩺 ประเมินสัญญาณชีพ (ครั้งที่ 1) — NEWS: 4 คะแนน',
        color: 'green',
        actor: 'พยาบาล B',
      },
    ];

    useRTSASStore.getState().syncServerTreatmentStatus({
      hn: '000012345',
      vn: '691215100001',
      acknowledged: true,
      doctor_confirmed: true,
      countdown_started_at: '2026-12-15T10:05:00.000Z',
      countdown_duration: 3600,
      treatment_completed: false,
      sepsis_ruled_out: false,
      assessment_schedule_json: JSON.stringify(remoteSchedule),
      timeline_json: JSON.stringify(remoteTimeline),
      single_param_dismissed: true,
    });

    const st = useRTSASStore.getState();
    // Phase 4 schedule synced
    expect(st.assessmentSchedule?.entries[0].isCompleted).toBe(true);
    // Live timeline merged (contains both local and remote events)
    expect(st.timeline.some((e) => e.id === 'ev_local_1')).toBe(true);
    expect(st.timeline.some((e) => e.id === 'ev_remote_2')).toBe(true);
    // Single-param (+3) modal closed and marked dismissed centrally
    expect(st.ui.modal.activeModal).toBeNull();
    expect(st.dismissedAlertKeys['single3_000012345']).toBe(true);
  });
});

describe('REQ-03: Research Verification CSV Export (5 Required Audit Elements)', () => {
  it('exports structured CSV containing processing time, input vitals, calculated NEWS score, alert status, and alert message shown', () => {
    const csv = buildResearchEvidenceCSV([
      {
        id: 101,
        timestamp: '2026-12-15 14:20:05',
        level: 'Warning',
        component: 'HOSxP_Sync',
        message: 'New patient ingested',
        details: {
          event: 'new_patient_ingested',
          processing_timestamp: '2026-12-15 14:20:05.123',
          calc_duration_ms: 0.45,
          hn: '0001234',
          vn: '691215142001',
          input_data: {
            rr: 26,
            spo2: 92,
            temperature: 38.5,
            sbp: 95,
            dbp: 60,
            heart_rate: 115,
            gcs: 15,
            avpu: 'A',
            supplemental_oxygen: true,
          },
          calculated_score: {
            total_score: 10,
            risk_level: 'high',
            breakdown: {
              respiratoryRate: '26 bpm (+3)',
              spO2: '92% (+2)',
            },
          },
          alert_status: 'TRIGGERED_SEPSIS_ALERT',
          alert_reason: 'NEWS >= 5 (10 คะแนน)',
          alert_message_expected: 'แจ้งเตือน — เสี่ยงติดเชื้อในกระแสเลือด (NEWS = 10 คะแนน)',
        },
      },
      {
        id: 102,
        timestamp: '2026-12-15 14:20:06',
        level: 'Warning',
        component: 'Alert_UI',
        message: 'Alert displayed to user',
        details: {
          event: 'alert_displayed_to_user',
          displayed_at: '2026-12-15T07:20:06.000Z',
          hn: '0001234',
          vn: '691215142001',
          news_score: 10,
          risk_level: 'high',
          alert_status: 'TRIGGERED_SEPSIS_ALERT',
          alert_reason: 'NEWS >= 5 (10 คะแนน)',
          alert_message_shown: 'แจ้งเตือน — เสี่ยงติดเชื้อในกระแสเลือด (NEWS = 10 คะแนน)',
        },
      },
    ]);

    const lines = csv.split('\r\n');
    expect(lines.length).toBe(3);
    expect(lines[0]).toContain('Processing Time');
    expect(lines[0]).toContain('Input Vitals');
    expect(lines[0]).toContain('NEWS Score');
    expect(lines[0]).toContain('Alert Status');
    expect(lines[0]).toContain('Alert Message Shown');

    expect(lines[1]).toContain('2026-12-15 14:20:05.123');
    expect(lines[1]).toContain('RR=26');
    expect(lines[1]).toContain('O2=Supplemental');
    expect(lines[1]).toContain('TRIGGERED_SEPSIS_ALERT');
    expect(lines[1]).toContain('เสี่ยงติดเชื้อในกระแสเลือด');
    expect(lines[2]).toContain('alert_displayed_to_user');
  });
});
