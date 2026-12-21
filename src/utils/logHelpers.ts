export type LogCategory = 'ALL' | 'SYNC' | 'DATA_INTEGRITY' | 'CROSS_CHECK' | 'CLINICAL' | 'DB' | 'ADMIN';

export interface LogRecordLike {
  id?: string | number;
  timestamp: string;
  pid?: number;
  level: string;
  component?: string;
  message: string;
  details?: Record<string, any> | null;
}

export const LOG_CATEGORIES: { id: LogCategory; label: string; shortLabel: string }[] = [
  { id: 'ALL', label: 'ทุกหมวด', shortLabel: 'ทั้งหมด' },
  { id: 'SYNC', label: '🏥 ดึงข้อมูล HOSxP', shortLabel: '🏥 HOSxP Sync' },
  { id: 'DATA_INTEGRITY', label: '🔍 Data Integrity', shortLabel: '🔍 Data Integrity' },
  { id: 'CROSS_CHECK', label: '⚖️ Cross-Check', shortLabel: '⚖️ Cross-Check' },
  { id: 'CLINICAL', label: '🩺 การรักษา/คลินิก', shortLabel: '🩺 คลินิก' },
  { id: 'DB', label: '🔌 ฐานข้อมูล/Failover', shortLabel: '🔌 ฐานข้อมูล' },
  { id: 'ADMIN', label: '⚙️ ผู้ดูแลระบบ', shortLabel: '⚙️ Admin' },
];

const CATEGORY_COMPONENT_MAP: Record<Exclude<LogCategory, 'ALL'>, string[]> = {
  SYNC: ['HOSxP_Sync', 'Scheduler'],
  DATA_INTEGRITY: ['Data_Integrity', 'HOSxP_DB'],
  CROSS_CHECK: ['Cross_Check', 'Alert_UI', 'Data_Integrity'],
  CLINICAL: ['Clinical_Treatment', 'Dashboard_Archive'],
  DB: ['HOSxP_DB', 'Failover_Buffer'],
  ADMIN: ['Admin_DB_Insert', 'Admin_Dashboard', 'Admin'],
};

/** Match a log's component against a high-level category group. */
export function matchesLogCategory(component: string | undefined, category: LogCategory): boolean {
  if (category === 'ALL') return true;
  const targets = CATEGORY_COMPONENT_MAP[category];
  const comp = (component || '').trim();
  return targets.some((t) => t.toLowerCase() === comp.toLowerCase());
}

export interface LogSummaryBadge {
  key: string;
  text: string;
  tone: 'sky' | 'red' | 'amber' | 'green' | 'purple' | 'slate';
}

function formatHnBadge(rawHn: string): string {
  const s = String(rawHn).trim();
  const clean = s.toUpperCase().startsWith('HN') ? s.slice(2).trim() : s;
  return `🏥 HN ${clean}`;
}

/** Extract concise clinical and diagnostic summary badges from log.details JSON. */
export function extractLogSummaryBadges(details?: Record<string, any> | null): LogSummaryBadge[] {
  if (!details || typeof details !== 'object') return [];
  const badges: LogSummaryBadge[] = [];

  if (details.hn) {
    badges.push({ key: 'hn', text: formatHnBadge(details.hn), tone: 'sky' });
  }
  if (details.vn && details.vn !== '-') {
    badges.push({ key: 'vn', text: `VN ${details.vn}`, tone: 'slate' });
  }

  if (typeof details.news_score === 'number') {
    const score = details.news_score;
    const isComplete = details.is_complete !== false && details.news_is_complete !== false;
    badges.push({
      key: 'news',
      text: `📊 NEWS ${score} คะแนน${!isComplete ? ' (ยังไม่ครบ)' : ''}`,
      tone: score >= 7 ? 'red' : score >= 5 ? 'amber' : 'green',
    });
  }

  const missingList: string[] = Array.isArray(details.missing_parameters)
    ? details.missing_parameters
    : Array.isArray(details.news_missing_parameters)
    ? details.news_missing_parameters
    : [];
  if (missingList.length > 0) {
    const shortMissing = missingList
      .map((m) => (m.includes('AVPU') ? 'AVPU' : m.includes('ออกซิเจน') || m.includes('O₂') ? 'O₂' : m))
      .join(', ');
    badges.push({ key: 'missing', text: `⚠️ รอประเมิน: ${shortMissing}`, tone: 'amber' });
  }

  if (details.avpu) {
    const avpuScore = typeof details.avpu_score === 'number' ? details.avpu_score : details.avpu === 'A' ? 0 : 3;
    badges.push({
      key: 'avpu',
      text: `🧠 AVPU: ${details.avpu} (+${avpuScore})`,
      tone: avpuScore > 0 ? 'amber' : 'green',
    });
  }

  if (typeof details.supplemental_oxygen === 'boolean') {
    badges.push({
      key: 'o2',
      text: details.supplemental_oxygen ? '💨 O₂: ใช้ (+2)' : '🌿 Room Air (0)',
      tone: details.supplemental_oxygen ? 'sky' : 'green',
    });
  }

  const actor = details.actor || details.physician || details.confirmed_by || details.completed_by || details.acknowledged_by;
  if (actor) {
    badges.push({ key: 'actor', text: `👤 ${actor}`, tone: 'purple' });
  }

  if (details.checklist_item) {
    badges.push({
      key: 'chk',
      text: `☑️ ${details.checklist_item}${details.input_value ? `: ${details.input_value}` : ''}`,
      tone: details.event === 'checklist_item_skipped' ? 'amber' : 'green',
    });
  }

  if (typeof details.round_sequence === 'number' || typeof details.round_sequence === 'string') {
    badges.push({
      key: 'round',
      text: `🔄 รอบที่ ${details.round_sequence}`,
      tone: details.event === 'assessment_snoozed' ? 'amber' : 'sky',
    });
  }

  if (typeof details.snooze_minutes === 'number') {
    badges.push({
      key: 'snooze',
      text: `⏳ เลื่อน +${details.snooze_minutes} นาที`,
      tone: 'amber',
    });
  }

  if (typeof details.map === 'number') {
    badges.push({
      key: 'map',
      text: `🩸 MAP ${details.map} mmHg`,
      tone: details.map < 65 ? 'red' : 'green',
    });
  }

  if (typeof details.copied_steps === 'number') {
    badges.push({
      key: 'copy',
      text: `📋 คัดลอก ${details.copied_steps} ขั้นตอน`,
      tone: 'sky',
    });
  }

  if (details.countdown_started_at) {
    badges.push({ key: 'timer', text: `⏱️ เริ่มนับ 60 นาที: ${details.countdown_started_at}`, tone: 'red' });
  } else if (details.event === 'alert_acknowledged' && details.timer_started === false) {
    badges.push({ key: 'notimer', text: '⏳ รอแพทย์ยืนยันก่อนจับเวลา', tone: 'slate' });
  }

  if (details.outcome_label) {
    badges.push({ key: 'outcome', text: String(details.outcome_label), tone: 'green' });
  }

  if (details.written_by) {
    badges.push({ key: 'written_by', text: `✍️ เขียนโดย: ${details.written_by}`, tone: 'purple' });
  }

  if (details.er_note) {
    badges.push({ key: 'er_note', text: `📝 ${details.er_note}`, tone: 'sky' });
  }

  // Data Integrity badges
  const completenessStatus = details.completeness_status || details.completeness?.completeness_status;
  if (completenessStatus === 'COMPLETE') {
    badges.push({ key: 'di_complete', text: '✅ ข้อมูลครบถ้วน 100%', tone: 'green' });
  } else if (completenessStatus === 'INCOMPLETE_PENDING_AVPU_O2') {
    badges.push({ key: 'di_pending', text: '⏳ รอประเมิน AVPU/O₂', tone: 'amber' });
  } else if (completenessStatus === 'INCOMPLETE_MISSING_VITALS') {
    badges.push({ key: 'di_blocked', text: '🚫 ขาดสัญญาณชีพ (ระงับคำนวณ)', tone: 'red' });
  }

  const fetchMeta = details.fetch_metadata;
  if (fetchMeta && typeof fetchMeta.fetch_duration_ms === 'number') {
    const withinSla = fetchMeta.within_10s_sla !== false && fetchMeta.fetch_duration_ms <= 10000;
    badges.push({
      key: 'di_fetch_ms',
      text: `${withinSla ? '⚡' : '🐢'} ดึงข้อมูล ${fetchMeta.fetch_duration_ms.toFixed(1)} ms (${withinSla ? '≤10s' : '>10s'})`,
      tone: withinSla ? 'sky' : 'red',
    });
  }

  if (Array.isArray(details.anomalies) && details.anomalies.length > 0) {
    badges.push({
      key: 'di_anomalies',
      text: `🚨 ผิดปกติ: ${details.anomalies.join(', ')}`,
      tone: 'red',
    });
  }

  if (details.overall_status) {
    const st = String(details.overall_status);
    badges.push({
      key: 'xc_overall',
      text: `⚖️ Cross-Check: ${st}`,
      tone: st === 'HEALTHY' ? 'green' : st === 'WARNING' ? 'amber' : 'red',
    });
  }

  if (details.event === 'alert_displayed_to_user') {
    badges.push({
      key: 'alert_ui_rcpt',
      text: '🔔 ยืนยันแสดงบนหน้าจอผู้ใช้แล้ว',
      tone: 'purple',
    });
  }

  return badges;
}

export interface ClientLogEventPayload {
  level?: 'Note' | 'Warning' | 'ERROR';
  component?: string;
  message: string;
  details?: Record<string, any>;
}

/** Send a user/button action log event to the backend SQLite log database (non-blocking). */
export function logClientEvent(payload: ClientLogEventPayload): void {
  try {
    if (typeof fetch !== 'undefined') {
      fetch('/api/logs/event', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          level: payload.level || 'Note',
          component: payload.component || 'Clinical_Treatment',
          message: payload.message,
          details: payload.details || {},
        }),
      }).catch(() => {});
    }
  } catch {
    // Ignore logging transport errors so UI actions never fail
  }
}

function triggerFileDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

function getExportDateStamp(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

function escapeCsvCell(val: unknown): string {
  const str = val == null ? '' : String(val);
  if (/[",\n\r]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

/** Export visible logs as UTF-8 BOM CSV file for Excel / hospital audit. */
export function exportLogsAsCSV(logs: LogRecordLike[]): void {
  const headers = ['ID', 'Timestamp', 'PID', 'Level', 'Component', 'Message', 'Details JSON'];
  const lines = [
    headers.join(','),
    ...logs.map((l) =>
      [
        escapeCsvCell(l.id ?? ''),
        escapeCsvCell(l.timestamp),
        escapeCsvCell(l.pid ?? 0),
        escapeCsvCell(l.level),
        escapeCsvCell(l.component || 'System'),
        escapeCsvCell(l.message),
        escapeCsvCell(l.details ? JSON.stringify(l.details) : ''),
      ].join(',')
    ),
  ];
  const blob = new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
  triggerFileDownload(blob, `rtsas-logs-${getExportDateStamp()}.csv`);
}

/**
 * Build Research Evidence CSV (REQ-03) extracting the 5 required audit columns directly for Excel analysis:
 * 1. Processing Time, 2. Input Vitals, 3. Calculated NEWS Score & Breakdown, 4. Alert Status & Reason, 5. Alert Message Shown.
 */
export function buildResearchEvidenceCSV(logs: LogRecordLike[]): string {
  const headers = [
    'Log ID',
    'Processing Time',
    'Calc Duration (ms)',
    'HN',
    'VN',
    'Event',
    'Input Vitals (RR, SpO2, Temp, SBP/DBP, HR, GCS, AVPU, O2)',
    'NEWS Score',
    'Score Breakdown',
    'Risk Level',
    'Alert Status',
    'Alert Reason',
    'Alert Message Shown',
  ];

  const rows = logs.map((l) => {
    const d = (l.details || {}) as Record<string, any>;
    const input = (d.input_data || d.vitals || {}) as Record<string, any>;
    const calc = (d.calculated_score || {}) as Record<string, any>;

    const processingTime = d.processing_timestamp || d.calc_completed_at || d.displayed_at || l.timestamp || '';
    const durationMs = d.calc_duration_ms ?? '';
    const hn = d.hn ?? '';
    const vn = d.vn ?? '';
    const eventName = d.event ?? l.component ?? '';

    const vitalParts: string[] = [];
    const rr = input.rr ?? input.resp_rate;
    const spo2 = input.spo2;
    const temp = input.temperature;
    const sbp = input.sbp;
    const dbp = input.dbp;
    const hr = input.heart_rate;
    const gcs = input.gcs ?? d.gcs;
    const avpu = input.avpu ?? d.avpu;
    const suppO2 = input.supplemental_oxygen ?? d.supplemental_oxygen;

    if (rr != null) vitalParts.push(`RR=${rr}`);
    if (spo2 != null) vitalParts.push(`SpO2=${spo2}%`);
    if (temp != null) vitalParts.push(`Temp=${temp}°C`);
    if (sbp != null || dbp != null) vitalParts.push(`BP=${sbp ?? '-'}/${dbp ?? '-'}`);
    if (hr != null) vitalParts.push(`HR=${hr}`);
    if (gcs != null) vitalParts.push(`GCS=${gcs}`);
    if (avpu != null) vitalParts.push(`AVPU=${avpu}`);
    if (suppO2 !== undefined && suppO2 !== null) vitalParts.push(`O2=${suppO2 ? 'Supplemental' : 'RoomAir'}`);

    const inputVitalsStr = vitalParts.length > 0 ? vitalParts.join(', ') : (d.vitals_summary || '');
    const newsScore = calc.total_score ?? d.news_score ?? '';
    const riskLevel = calc.risk_level ?? d.risk_level ?? '';

    const rawBreakdown = calc.breakdown || d.parameters_breakdown;
    const breakdownStr =
      rawBreakdown && typeof rawBreakdown === 'object'
        ? Object.entries(rawBreakdown)
            .map(([k, v]) => `${k}: ${v}`)
            .join(' | ')
        : '';

    const alertStatus = d.alert_status ?? '';
    const alertReason = d.alert_reason ?? '';
    const alertMsgShown = d.alert_message_shown ?? d.alert_message_expected ?? '';

    return [
      escapeCsvCell(l.id ?? ''),
      escapeCsvCell(processingTime),
      escapeCsvCell(durationMs),
      escapeCsvCell(hn),
      escapeCsvCell(vn),
      escapeCsvCell(eventName),
      escapeCsvCell(inputVitalsStr),
      escapeCsvCell(newsScore),
      escapeCsvCell(breakdownStr),
      escapeCsvCell(riskLevel),
      escapeCsvCell(alertStatus),
      escapeCsvCell(alertReason),
      escapeCsvCell(alertMsgShown),
    ].join(',');
  });

  return [headers.join(','), ...rows].join('\r\n');
}

/** Download structured Research Evidence CSV (UTF-8 BOM for Thai Excel compatibility). */
export function exportResearchEvidenceCSV(logs: LogRecordLike[]): void {
  const csvBody = buildResearchEvidenceCSV(logs);
  const blob = new Blob(['\uFEFF' + csvBody], { type: 'text/csv;charset=utf-8;' });
  triggerFileDownload(blob, `rtsas-research-evidence-${getExportDateStamp()}.csv`);
}

/** Export visible logs as formatted JSON file. */
export function exportLogsAsJSON(logs: LogRecordLike[]): void {
  const payload = JSON.stringify(
    {
      exported_at: new Date().toISOString(),
      total_count: logs.length,
      logs,
    },
    null,
    2
  );
  const blob = new Blob([payload], { type: 'application/json;charset=utf-8;' });
  triggerFileDownload(blob, `rtsas-logs-${getExportDateStamp()}.json`);
}

// ---------------------------------------------------------------------------
// Data Integrity Audit Logs & Snapshot CSV Helpers
// ---------------------------------------------------------------------------

export interface DataIntegrityRecord {
  fetch_metadata: {
    fetched_at: string;
    fetch_duration_ms: number;
    within_10s_sla: boolean;
    connection_status: string;
    source_tables: string;
  };
  pulled_data: {
    hn: string;
    vn: string | null;
    vstdate: string | null;
    vsttime: string | null;
    age: number | null;
    sex: string | null;
    chief_complaint: string | null;
    weight: number | null;
    height: number | null;
    sbp: number | null;
    dbp: number | null;
    resp_rate: number | null;
    heart_rate: number | null;
    temperature: number | null;
    spo2: number | null;
    gcs: number | null;
    avpu: string | null;
    supplemental_oxygen: boolean | null;
  };
  completeness: {
    completeness_status: 'COMPLETE' | 'INCOMPLETE_PENDING_AVPU_O2' | 'INCOMPLETE_MISSING_VITALS' | string;
    is_complete: boolean;
    present_fields: string[];
    missing_fields: string[];
    missing_core_vitals: string[];
    missing_admission_fields: string[];
    calculation_blocked: boolean;
    news_score: number;
    risk_level: string;
  };
  anomalies: string[];
  anomaly_details: string[];
  has_anomaly: boolean;
}

export interface DataIntegritySnapshotResponse {
  snapshot_id: string;
  fetched_at: string;
  fetch_duration_ms: number;
  within_10s_sla: boolean;
  connection_status: string;
  source_tables: string;
  summary: {
    total_patients: number;
    complete_count: number;
    incomplete_missing_vitals_count: number;
    incomplete_pending_avpu_o2_count: number;
    calculation_blocked_count: number;
    anomaly_count: number;
    anomaly_counts: Record<string, number>;
    within_10s_sla: boolean;
  };
  records: DataIntegrityRecord[];
}

function getExportDateTimeStamp(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  const hh = String(now.getHours()).padStart(2, '0');
  const mm = String(now.getMinutes()).padStart(2, '0');
  const ss = String(now.getSeconds()).padStart(2, '0');
  return `${y}-${m}-${d}-${hh}${mm}${ss}`;
}

function formatSuppO2Cell(val: unknown): string {
  if (val === true || val === 1 || val === '1' || val === 'supplemental') return 'Supplemental O2';
  if (val === false || val === 0 || val === '0' || val === 'room_air') return 'Room Air';
  return '';
}

/**
 * Build structured Data Integrity Logs CSV from system log entries (supports Data_Integrity,
 * HOSxP_DB, and HOSxP_Sync records for traceability verification against HOSxP EHR).
 */
export function buildDataIntegrityLogsCSV(logs: LogRecordLike[]): string {
  const headers = [
    'Log ID',
    'Timestamp',
    'Level',
    'Component',
    'Event',
    'Fetched At',
    'Fetch Duration (ms)',
    'Within 10s SLA',
    'Connection Status',
    'Source Tables',
    'HN',
    'VN',
    'Visit Date',
    'Visit Time',
    'Age',
    'Sex',
    'Chief Complaint',
    'Weight',
    'Height',
    'SBP',
    'DBP',
    'RR',
    'HR',
    'Temp',
    'SpO2',
    'GCS',
    'AVPU',
    'Supplemental O2',
    'Completeness Status',
    'Calculation Blocked',
    'NEWS Score',
    'Risk Level',
    'Present Fields',
    'Missing Fields',
    'Missing Admission Info',
    'Anomalies',
    'Anomaly Details',
    'Message',
  ];

  const rows = logs.map((l) => {
    const d = (l.details || {}) as Record<string, any>;
    const meta = (d.fetch_metadata || {}) as Record<string, any>;
    const pulled = (d.pulled_data || d.vitals || d.input_data || {}) as Record<string, any>;
    const comp = (d.completeness || {}) as Record<string, any>;

    const fetchedAt = meta.fetched_at || d.fetched_at || l.timestamp || '';
    const fetchDurationMs = meta.fetch_duration_ms ?? '';
    const withinSla =
      typeof meta.within_10s_sla === 'boolean'
        ? meta.within_10s_sla
          ? 'PASS'
          : 'FAIL'
        : '';
    const connStatus = meta.connection_status || d.connection_status || d.status || '';
    const sourceTables = meta.source_tables || d.source_table || '';

    const hn = pulled.hn ?? d.hn ?? '';
    const vn = pulled.vn ?? d.vn ?? '';
    const vstdate = pulled.vstdate ?? d.vstdate ?? '';
    const vsttime = pulled.vsttime ?? d.vsttime ?? '';

    const completenessStatus =
      comp.completeness_status ??
      d.completeness_status ??
      (typeof d.is_complete === 'boolean' ? (d.is_complete ? 'COMPLETE' : 'INCOMPLETE') : '');
    const calcBlocked =
      typeof comp.calculation_blocked === 'boolean'
        ? comp.calculation_blocked
          ? 'TRUE'
          : 'FALSE'
        : typeof d.calculation_blocked === 'boolean'
        ? d.calculation_blocked
          ? 'TRUE'
          : 'FALSE'
        : '';

    const newsScore = comp.news_score ?? d.news_score ?? '';
    const riskLevel = comp.risk_level ?? d.risk_level ?? '';

    const presentFields = Array.isArray(comp.present_fields)
      ? comp.present_fields.join('; ')
      : Array.isArray(d.present_fields)
      ? d.present_fields.join('; ')
      : '';
    const missingFields = Array.isArray(comp.missing_fields)
      ? comp.missing_fields.join('; ')
      : Array.isArray(d.missing_parameters)
      ? d.missing_parameters.join('; ')
      : Array.isArray(d.missing_fields)
      ? d.missing_fields.join('; ')
      : '';
    const missingAdmission = Array.isArray(comp.missing_admission_fields)
      ? comp.missing_admission_fields.join('; ')
      : '';
    const anomalies = Array.isArray(d.anomalies) ? d.anomalies.join('; ') : '';
    const anomalyDetails = Array.isArray(d.anomaly_details) ? d.anomaly_details.join(' | ') : '';

    return [
      escapeCsvCell(l.id ?? ''),
      escapeCsvCell(l.timestamp),
      escapeCsvCell(l.level),
      escapeCsvCell(l.component || ''),
      escapeCsvCell(d.event || ''),
      escapeCsvCell(fetchedAt),
      escapeCsvCell(fetchDurationMs),
      escapeCsvCell(withinSla),
      escapeCsvCell(connStatus),
      escapeCsvCell(sourceTables),
      escapeCsvCell(hn),
      escapeCsvCell(vn),
      escapeCsvCell(vstdate),
      escapeCsvCell(vsttime),
      escapeCsvCell(pulled.age ?? ''),
      escapeCsvCell(pulled.sex ?? ''),
      escapeCsvCell(pulled.chief_complaint ?? ''),
      escapeCsvCell(pulled.weight ?? ''),
      escapeCsvCell(pulled.height ?? ''),
      escapeCsvCell(pulled.sbp ?? ''),
      escapeCsvCell(pulled.dbp ?? ''),
      escapeCsvCell(pulled.resp_rate ?? pulled.rr ?? ''),
      escapeCsvCell(pulled.heart_rate ?? ''),
      escapeCsvCell(pulled.temperature ?? ''),
      escapeCsvCell(pulled.spo2 ?? ''),
      escapeCsvCell(pulled.gcs ?? ''),
      escapeCsvCell(pulled.avpu ?? d.avpu ?? ''),
      escapeCsvCell(formatSuppO2Cell(pulled.supplemental_oxygen ?? d.supplemental_oxygen)),
      escapeCsvCell(completenessStatus),
      escapeCsvCell(calcBlocked),
      escapeCsvCell(newsScore),
      escapeCsvCell(riskLevel),
      escapeCsvCell(presentFields),
      escapeCsvCell(missingFields),
      escapeCsvCell(missingAdmission),
      escapeCsvCell(anomalies),
      escapeCsvCell(anomalyDetails),
      escapeCsvCell(l.message),
    ].join(',');
  });

  return [headers.join(','), ...rows].join('\r\n');
}

/** Download Data Integrity Logs CSV (UTF-8 BOM for Thai Excel compatibility). */
export function exportDataIntegrityLogsCSV(logs: LogRecordLike[]): void {
  const csvBody = buildDataIntegrityLogsCSV(logs);
  const blob = new Blob(['\uFEFF' + csvBody], { type: 'text/csv;charset=utf-8;' });
  triggerFileDownload(blob, `rtsas-data-integrity-logs-${getExportDateStamp()}.csv`);
}

/**
 * Build side-by-side Data Integrity Audit Snapshot CSV covering all live ER patients
 * returned by POST /api/admin/data-integrity/snapshot.
 */
export function buildDataIntegritySnapshotCSV(snapshot: DataIntegritySnapshotResponse): string {
  const headers = [
    'Snapshot ID',
    'Fetched At',
    'Fetch Duration (ms)',
    'Within 10s SLA',
    'Connection Status',
    'Source Tables',
    'HN',
    'VN',
    'Visit Date',
    'Visit Time',
    'Age',
    'Sex',
    'Chief Complaint',
    'Weight',
    'Height',
    'SBP',
    'DBP',
    'RR',
    'HR',
    'Temp',
    'SpO2',
    'GCS',
    'AVPU',
    'Supplemental O2',
    'Completeness Status',
    'Calculation Blocked',
    'NEWS Score',
    'Risk Level',
    'Present Fields',
    'Missing Fields',
    'Missing Admission Info',
    'Anomalies',
    'Anomaly Details',
  ];

  const rows = (snapshot.records || []).map((rec) => {
    const m = rec.fetch_metadata;
    const p = rec.pulled_data;
    const c = rec.completeness;
    return [
      escapeCsvCell(snapshot.snapshot_id),
      escapeCsvCell(m.fetched_at),
      escapeCsvCell(m.fetch_duration_ms),
      escapeCsvCell(m.within_10s_sla ? 'PASS' : 'FAIL'),
      escapeCsvCell(m.connection_status),
      escapeCsvCell(m.source_tables),
      escapeCsvCell(p.hn),
      escapeCsvCell(p.vn ?? ''),
      escapeCsvCell(p.vstdate ?? ''),
      escapeCsvCell(p.vsttime ?? ''),
      escapeCsvCell(p.age ?? ''),
      escapeCsvCell(p.sex ?? ''),
      escapeCsvCell(p.chief_complaint ?? ''),
      escapeCsvCell(p.weight ?? ''),
      escapeCsvCell(p.height ?? ''),
      escapeCsvCell(p.sbp ?? ''),
      escapeCsvCell(p.dbp ?? ''),
      escapeCsvCell(p.resp_rate ?? ''),
      escapeCsvCell(p.heart_rate ?? ''),
      escapeCsvCell(p.temperature ?? ''),
      escapeCsvCell(p.spo2 ?? ''),
      escapeCsvCell(p.gcs ?? ''),
      escapeCsvCell(p.avpu ?? ''),
      escapeCsvCell(formatSuppO2Cell(p.supplemental_oxygen)),
      escapeCsvCell(c.completeness_status),
      escapeCsvCell(c.calculation_blocked ? 'TRUE' : 'FALSE'),
      escapeCsvCell(c.news_score),
      escapeCsvCell(c.risk_level),
      escapeCsvCell((c.present_fields || []).join('; ')),
      escapeCsvCell((c.missing_fields || []).join('; ')),
      escapeCsvCell((c.missing_admission_fields || []).join('; ')),
      escapeCsvCell((rec.anomalies || []).join('; ')),
      escapeCsvCell((rec.anomaly_details || []).join(' | ')),
    ].join(',');
  });

  return [headers.join(','), ...rows].join('\r\n');
}

/** Download Data Integrity Audit Snapshot CSV (UTF-8 BOM for Thai Excel compatibility). */
export function downloadDataIntegritySnapshotCSV(snapshot: DataIntegritySnapshotResponse): void {
  const csvBody = buildDataIntegritySnapshotCSV(snapshot);
  const blob = new Blob(['\uFEFF' + csvBody], { type: 'text/csv;charset=utf-8;' });
  triggerFileDownload(blob, `rtsas-data-integrity-snapshot-${getExportDateTimeStamp()}.csv`);
}

// ---------------------------------------------------------------------------
// Real-Time Cross-Check Snapshot & 4-Level Research Cross-Check CSV Helpers
// ---------------------------------------------------------------------------

export interface RealTimeCrossCheckPatientRow {
  hn: string;
  vn: string | null;
  parity_status: 'MATCH' | 'MISMATCH' | string;
  parity_diffs: string[];
  completeness_status: string;
  calculation_blocked: boolean;
  api_news_score: number;
  ref_news_score: number;
  api_risk_level: string;
  ref_risk_level: string;
  engine_status: 'PASS' | 'MISMATCH' | string;
  engine_diffs: string[];
  expected_alert_status: string;
  delivery_status: string;
  dispatched_at: string | null;
  displayed_at: string | null;
  delivery_latency_ms: number | null;
  has_issue: boolean;
}

export interface RealTimeCrossCheckState {
  snapshot_id?: string;
  checked_at: string;
  overall_status: 'HEALTHY' | 'WARNING' | 'MISMATCH' | string;
  fetch_duration_ms: number;
  within_10s_sla: boolean;
  source_tables: string;
  active_ws_clients: number;
  summary: {
    total_patients: number;
    parity_match_count: number;
    parity_mismatch_count: number;
    data_parity_pct: number;
    engine_pass_count: number;
    engine_mismatch_count: number;
    engine_accuracy_pct: number;
    complete_count: number;
    pending_avpu_o2_count: number;
    blocked_missing_vitals_count: number;
    alerts_triggered_count: number;
    alerts_delivered_within_10s: number;
    alerts_delivered_slow: number;
    alerts_pending_display: number;
    alerts_timeout_over_10s: number;
    alerts_no_client_online: number;
    avg_delivery_latency_ms: number | null;
  };
  patient_checks: RealTimeCrossCheckPatientRow[];
}

export function buildCrossCheckSnapshotCSV(snapshot: RealTimeCrossCheckState): string {
  const headers = [
    'Snapshot ID',
    'Checked At',
    'Overall Status',
    'Fetch Duration (ms)',
    'Within 10s SLA',
    'Active WS Clients',
    'HN',
    'VN',
    'HOSxP-API Parity',
    'Parity Diffs',
    'Completeness Status',
    'Calculation Blocked',
    'API NEWS Score',
    'Independent Ref Score',
    'API Risk Level',
    'Ref Risk Level',
    'Engine Verification',
    'Engine Diffs',
    'Expected Alert Status',
    'UI Delivery Status',
    'Dispatched At',
    'Displayed At',
    'Delivery Latency (ms)',
  ];

  const rows = (snapshot.patient_checks || []).map((p) =>
    [
      escapeCsvCell(snapshot.snapshot_id || 'LIVE'),
      escapeCsvCell(snapshot.checked_at),
      escapeCsvCell(snapshot.overall_status),
      escapeCsvCell(snapshot.fetch_duration_ms),
      escapeCsvCell(snapshot.within_10s_sla ? 'PASS' : 'FAIL'),
      escapeCsvCell(snapshot.active_ws_clients),
      escapeCsvCell(p.hn),
      escapeCsvCell(p.vn ?? ''),
      escapeCsvCell(p.parity_status),
      escapeCsvCell((p.parity_diffs || []).join(' | ')),
      escapeCsvCell(p.completeness_status),
      escapeCsvCell(p.calculation_blocked ? 'TRUE' : 'FALSE'),
      escapeCsvCell(p.api_news_score),
      escapeCsvCell(p.ref_news_score),
      escapeCsvCell(p.api_risk_level),
      escapeCsvCell(p.ref_risk_level),
      escapeCsvCell(p.engine_status),
      escapeCsvCell((p.engine_diffs || []).join(' | ')),
      escapeCsvCell(p.expected_alert_status),
      escapeCsvCell(p.delivery_status),
      escapeCsvCell(p.dispatched_at ?? ''),
      escapeCsvCell(p.displayed_at ?? ''),
      escapeCsvCell(p.delivery_latency_ms ?? ''),
    ].join(',')
  );

  return [headers.join(','), ...rows].join('\r\n');
}

export function downloadCrossCheckSnapshotCSV(snapshot: RealTimeCrossCheckState): void {
  const csvBody = buildCrossCheckSnapshotCSV(snapshot);
  const blob = new Blob(['\uFEFF' + csvBody], { type: 'text/csv;charset=utf-8;' });
  triggerFileDownload(blob, `rtsas-realtime-crosscheck-${getExportDateTimeStamp()}.csv`);
}

export interface ResearchCrossCheckRow {
  case_id: string;
  hn: string;
  resp_rate: number | null;
  spo2: number | null;
  temperature: number | null;
  sbp: number | null;
  heart_rate: number | null;
  gcs: number | null;
  assessed_avpu: string | null;
  supplemental_oxygen: boolean | null;
  calculation_blocked: boolean;
  system_news_score: number;
  system_risk_level: string;
  system_alerted: boolean;
  manual_news_score: number | null;
  score_diff: number | null;
  score_agreement: boolean | null;
  clinical_sepsis_diagnosis: boolean | null;
  clinical_outcome: string | null;
  note: string;
}

export interface ResearchCrossCheckResponse {
  evaluated_at: string;
  calc_duration_ms: number;
  total_rows: number;
  complete_rows: number;
  incomplete_blocked_rows: number;
  score_crosscheck: {
    n_compared: number;
    exact_agreement_count: number;
    percentage_agreement: number | null;
    within_1_point_pct: number | null;
    mae: number | null;
    max_abs_error: number | null;
    cohens_kappa_unweighted: number | null;
    weighted_kappa_linear: number | null;
    weighted_kappa_quadratic: number | null;
    kappa_interpretation: string;
    discrepancies: Array<{
      case_id: string;
      hn: string;
      manual_news_score: number;
      system_news_score: number;
      diff: number;
      vitals_summary: string;
      note: string;
    }>;
  };
  clinical_crosscheck: {
    n_compared: number;
    alert_threshold: number;
    confusion_matrix: { tp: number; fp: number; fn: number; tn: number };
    accuracy: { value: number | null; ci_low: number | null; ci_high: number | null };
    sensitivity: { value: number | null; ci_low: number | null; ci_high: number | null };
    specificity: { value: number | null; ci_low: number | null; ci_high: number | null };
    ppv: { value: number | null; ci_low: number | null; ci_high: number | null };
    npv: { value: number | null; ci_low: number | null; ci_high: number | null };
    f1_score: number | null;
    false_negative_cases: Array<{
      case_id: string;
      hn: string;
      system_news_score: number;
      system_risk_level: string;
      manual_news_score: number | null;
      note: string;
    }>;
    false_positive_cases: Array<{
      case_id: string;
      hn: string;
      system_news_score: number;
      system_risk_level: string;
      manual_news_score: number | null;
      note: string;
    }>;
  };
  rows: ResearchCrossCheckRow[];
}

export function buildResearchCrossCheckCSV(result: ResearchCrossCheckResponse): string {
  const headers = [
    'Case ID',
    'HN',
    'RR',
    'SpO2',
    'Temp',
    'SBP',
    'HR',
    'GCS',
    'AVPU',
    'Supplemental O2',
    'Calculation Blocked',
    'System NEWS Score',
    'System Risk Level',
    'System Alerted',
    'Manual NEWS Score',
    'Score Diff (Sys-Manual)',
    'Score Agreement',
    'Clinical Sepsis Diagnosis',
    'Clinical Outcome (TP/FP/FN/TN)',
    'Note',
  ];

  const lines = (result.rows || []).map((r) =>
    [
      escapeCsvCell(r.case_id),
      escapeCsvCell(r.hn),
      escapeCsvCell(r.resp_rate ?? ''),
      escapeCsvCell(r.spo2 ?? ''),
      escapeCsvCell(r.temperature ?? ''),
      escapeCsvCell(r.sbp ?? ''),
      escapeCsvCell(r.heart_rate ?? ''),
      escapeCsvCell(r.gcs ?? ''),
      escapeCsvCell(r.assessed_avpu ?? ''),
      escapeCsvCell(formatSuppO2Cell(r.supplemental_oxygen)),
      escapeCsvCell(r.calculation_blocked ? 'TRUE' : 'FALSE'),
      escapeCsvCell(r.system_news_score),
      escapeCsvCell(r.system_risk_level),
      escapeCsvCell(r.system_alerted ? 'YES' : 'NO'),
      escapeCsvCell(r.manual_news_score ?? ''),
      escapeCsvCell(r.score_diff ?? ''),
      escapeCsvCell(r.score_agreement === null ? '' : r.score_agreement ? 'AGREE' : 'DISAGREE'),
      escapeCsvCell(
        r.clinical_sepsis_diagnosis === null ? '' : r.clinical_sepsis_diagnosis ? 'Sepsis' : 'Non-Sepsis'
      ),
      escapeCsvCell(r.clinical_outcome ?? ''),
      escapeCsvCell(r.note),
    ].join(',')
  );

  return [headers.join(','), ...lines].join('\r\n');
}

export function downloadResearchCrossCheckCSV(result: ResearchCrossCheckResponse): void {
  const csvBody = buildResearchCrossCheckCSV(result);
  const blob = new Blob(['\uFEFF' + csvBody], { type: 'text/csv;charset=utf-8;' });
  triggerFileDownload(blob, `rtsas-score-clinical-crosscheck-${getExportDateTimeStamp()}.csv`);
}

export interface InterventionCrossCheckRecord {
  source: 'active' | 'archived' | string;
  hn: string;
  vn: string | null;
  arrival_date: string | null;
  arrival_time: string | null;
  news_score: number | null;
  acknowledged_at: string | null;
  doctor_confirmed: boolean;
  countdown_started_at: string | null;
  blood_culture_at: string | null;
  lactate_at: string | null;
  antibiotic_at: string | null;
  iv_fluid_at: string | null;
  iv_fluid_detail: string | null;
  reassessment_times: string | null;
  treatment_completed_at: string | null;
  outcome_label: string;
}

export function buildInterventionCrossCheckCSV(records: InterventionCrossCheckRecord[]): string {
  const headers = [
    'Source',
    'HN',
    'VN',
    'Arrival Date',
    'Arrival Time',
    'NEWS Score',
    'Alert Acknowledged At',
    'Doctor Confirmed',
    'Countdown Started At',
    'Blood Culture Time (RTSAS)',
    'Lactate Time (RTSAS)',
    'IV Antibiotic Time (RTSAS)',
    'IV Fluid Time (RTSAS)',
    'IV Fluid Detail',
    'Reassessment Times (RTSAS)',
    'Treatment Completed At',
    'Outcome',
    'LIS Reference Time (Manual Audit)',
    'MAR Reference Time (Manual Audit)',
    'Nursing Record Time (Manual Audit)',
    'Time Diff Min',
    'Agreement Status (PASS/DIFF)',
    'Auditor Note',
  ];

  const rows = (records || []).map((r) =>
    [
      escapeCsvCell(r.source),
      escapeCsvCell(r.hn),
      escapeCsvCell(r.vn ?? ''),
      escapeCsvCell(r.arrival_date ?? ''),
      escapeCsvCell(r.arrival_time ?? ''),
      escapeCsvCell(r.news_score ?? ''),
      escapeCsvCell(r.acknowledged_at ?? ''),
      escapeCsvCell(r.doctor_confirmed ? 'YES' : 'NO'),
      escapeCsvCell(r.countdown_started_at ?? ''),
      escapeCsvCell(r.blood_culture_at ?? ''),
      escapeCsvCell(r.lactate_at ?? ''),
      escapeCsvCell(r.antibiotic_at ?? ''),
      escapeCsvCell(r.iv_fluid_at ?? ''),
      escapeCsvCell(r.iv_fluid_detail ?? ''),
      escapeCsvCell(r.reassessment_times ?? ''),
      escapeCsvCell(r.treatment_completed_at ?? ''),
      escapeCsvCell(r.outcome_label),
      '',
      '',
      '',
      '',
      '',
      '',
    ].join(',')
  );

  return [headers.join(','), ...rows].join('\r\n');
}

export function downloadInterventionCrossCheckCSV(records: InterventionCrossCheckRecord[]): void {
  const csvBody = buildInterventionCrossCheckCSV(records);
  const blob = new Blob(['\uFEFF' + csvBody], { type: 'text/csv;charset=utf-8;' });
  triggerFileDownload(blob, `rtsas-intervention-crosscheck-${getExportDateTimeStamp()}.csv`);
}
