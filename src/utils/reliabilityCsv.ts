// =============================================================================
// Reliability CSV Test Utilities (Template & UTF-8 BOM Result Export)
// =============================================================================

export interface ReliabilityRowResult {
  row_index: number;
  case_id: string;
  hn: string;
  processed_at: string;
  resp_rate: number | null;
  spo2: number | null;
  supplemental_oxygen: number | null;
  temperature: number | null;
  sbp: number | null;
  dbp: number | null;
  heart_rate: number | null;
  gcs: number | null;
  avpu: string | null;
  score_rr: number;
  score_spo2: number;
  score_o2: number;
  score_temp: number;
  score_sbp: number;
  score_hr: number;
  score_avpu: number;
  calculated_news_score: number;
  risk_level: string;
  is_complete: boolean;
  has_single_param_3: boolean;
  alert_status: string;
  alert_reason: string;
  alert_message_expected: string;
  expected_news_score: number | null;
  score_match: boolean | null;
  expected_alert_status: string | null;
  status_match: boolean | null;
  row_calc_duration_ms: number;
}

export interface ReliabilitySummary {
  total_cases: number;
  parse_duration_ms: number;
  batch_total_calc_ms: number;
  avg_row_calc_ms: number;
  hosxp_fetch_status: string;
  hosxp_fetch_duration_ms: number | null;
  hosxp_er_rows_fetched: number | null;
  combined_fetch_plus_calc_ms: number;
  sla_limit_ms: number;
  within_10s_sla: boolean;
  sla_verdict: 'PASS' | 'FAIL';
  status_counts: Record<string, number>;
  score_checked: number;
  score_matched: number;
  score_match_rate: number | null;
  status_checked: number;
  status_matched: number;
  status_match_rate: number | null;
}

export interface ReliabilityRunResponse {
  run_id: string;
  processed_at: string;
  isolated_mode: boolean;
  summary: ReliabilitySummary;
  results: ReliabilityRowResult[];
}

export const TEMPLATE_RELIABILITY_CSV = [
  'case_id,hn,resp_rate,spo2,supplemental_oxygen,temperature,sbp,dbp,heart_rate,gcs,avpu,expected_news_score,expected_alert_status',
  'CASE-001,MOCK-0001,16,99,0,36.8,120,80,74,15,A,0,NO_ALERT_LOW_RISK',
  'CASE-002,MOCK-0002,18,97,0,38.4,118,76,96,15,A,2,NO_ALERT_LOW_RISK',
  'CASE-003,MOCK-0003,22,95,,38.2,115,72,88,15,A,4,PROMPT_AVPU_O2_REQUIRED',
  'CASE-004,MOCK-0004,22,95,0,38.2,115,72,88,15,A,4,NO_ALERT_LOW_RISK',
  'CASE-005,MOCK-0005,22,95,1,38.2,115,72,88,15,A,6,TRIGGERED_SEPSIS_ALERT',
  'CASE-006,MOCK-0006,18,98,0,37.0,85,55,78,15,A,3,TRIGGERED_SINGLE_PARAM_3',
  'CASE-007,MOCK-0007,26,92,1,38.8,95,60,115,15,A,12,TRIGGERED_SEPSIS_ALERT',
  'CASE-008,MOCK-0008,18,97,0,37.2,118,75,85,12,,0,PROMPT_AVPU_O2_REQUIRED',
  'CASE-009,MOCK-0009,18,97,0,38.5,115,72,98,12,V,5,TRIGGERED_SEPSIS_ALERT',
  'CASE-010,MOCK-0010,,98,0,,120,80,80,15,A,0,PROMPT_AVPU_O2_REQUIRED',
].join('\r\n');

function escapeCsvCell(val: unknown): string {
  const str = val == null ? '' : String(val);
  if (/[",\n\r]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

function getTimestampSuffix(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
}

function triggerDownload(contentWithBom: string, filename: string): void {
  const blob = new Blob([contentWithBom], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

/**
 * Builds the UTF-8 CSV string containing every evaluated mockup row, per-parameter scores,
 * alert status/message, optional ground-truth match verdict, and <= 10s SLA timing metrics.
 */
export function buildReliabilityResultCSV(
  run: ReliabilityRunResponse,
  clientRoundTripMs?: number | null
): string {
  const headers = [
    'run_id',
    'processed_at',
    'case_id',
    'hn',
    'resp_rate',
    'spo2',
    'supplemental_oxygen',
    'temperature',
    'sbp',
    'dbp',
    'heart_rate',
    'gcs',
    'avpu',
    'score_rr',
    'score_spo2',
    'score_o2',
    'score_temp',
    'score_sbp',
    'score_hr',
    'score_avpu',
    'calculated_news_score',
    'risk_level',
    'is_complete',
    'has_single_param_3',
    'alert_status',
    'alert_reason',
    'alert_message_expected',
    'expected_news_score',
    'score_match',
    'expected_alert_status',
    'status_match',
    'row_calc_duration_ms',
    'batch_total_calc_ms',
    'hosxp_fetch_duration_ms',
    'combined_fetch_plus_calc_ms',
    'client_round_trip_ms',
    'within_10s_sla',
  ];

  const s = run.summary;
  const rows = run.results.map((r) =>
    [
      escapeCsvCell(run.run_id),
      escapeCsvCell(r.processed_at),
      escapeCsvCell(r.case_id),
      escapeCsvCell(r.hn),
      escapeCsvCell(r.resp_rate),
      escapeCsvCell(r.spo2),
      escapeCsvCell(r.supplemental_oxygen == null ? '' : r.supplemental_oxygen === 1 ? 'Supplemental (1)' : 'Room Air (0)'),
      escapeCsvCell(r.temperature),
      escapeCsvCell(r.sbp),
      escapeCsvCell(r.dbp),
      escapeCsvCell(r.heart_rate),
      escapeCsvCell(r.gcs),
      escapeCsvCell(r.avpu),
      escapeCsvCell(r.score_rr),
      escapeCsvCell(r.score_spo2),
      escapeCsvCell(r.score_o2),
      escapeCsvCell(r.score_temp),
      escapeCsvCell(r.score_sbp),
      escapeCsvCell(r.score_hr),
      escapeCsvCell(r.score_avpu),
      escapeCsvCell(r.calculated_news_score),
      escapeCsvCell(r.risk_level),
      escapeCsvCell(r.is_complete ? 'TRUE' : 'FALSE'),
      escapeCsvCell(r.has_single_param_3 ? 'TRUE' : 'FALSE'),
      escapeCsvCell(r.alert_status),
      escapeCsvCell(r.alert_reason),
      escapeCsvCell(r.alert_message_expected),
      escapeCsvCell(r.expected_news_score),
      escapeCsvCell(r.score_match === null ? '' : r.score_match ? 'MATCH' : 'MISMATCH'),
      escapeCsvCell(r.expected_alert_status),
      escapeCsvCell(r.status_match === null ? '' : r.status_match ? 'MATCH' : 'MISMATCH'),
      escapeCsvCell(r.row_calc_duration_ms),
      escapeCsvCell(s.batch_total_calc_ms),
      escapeCsvCell(s.hosxp_fetch_duration_ms),
      escapeCsvCell(s.combined_fetch_plus_calc_ms),
      escapeCsvCell(clientRoundTripMs ?? ''),
      escapeCsvCell(s.sla_verdict),
    ].join(',')
  );

  return [headers.join(','), ...rows].join('\r\n');
}

export function downloadReliabilityResultCSV(
  run: ReliabilityRunResponse,
  clientRoundTripMs?: number | null
): void {
  const csv = buildReliabilityResultCSV(run, clientRoundTripMs);
  triggerDownload('\uFEFF' + csv, `rtsas-reliability-run-${getTimestampSuffix()}.csv`);
}

export function downloadReliabilityTemplateCSV(): void {
  triggerDownload('\uFEFF' + TEMPLATE_RELIABILITY_CSV, 'rtsas-reliability-template.csv');
}
