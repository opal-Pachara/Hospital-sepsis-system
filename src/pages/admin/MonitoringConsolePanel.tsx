/**
 * MonitoringConsolePanel.tsx
 *
 * Real-Time 3-Tier Monitoring Console & Cross-Check Dashboard (IT Admin).
 * Displays:
 *   - Tier 1: HIS & Databases (HOSxP MySQL, rtsas_auth, rtsas_dashboard, timestamp_logs.db) with real ping latency
 *   - Tier 2: FastAPI Backend & 10s Scheduler Heartbeat (uptime, poll counters, fetch SLA <= 10s)
 *   - Tier 3: Alert Channel & WebSocket (active screens, broadcast stats, UI receipt delivery latency)
 *   - Real-Time Cross-Check KPIs + Per-Patient Parity/Engine/Delivery table + Audit Snapshot CSV export
 */

import { useState, useEffect, useCallback, useMemo } from 'react';
import { showToast } from '../../components/common/Toast';
import {
  downloadCrossCheckSnapshotCSV,
  extractLogSummaryBadges,
  type RealTimeCrossCheckState,
  type LogRecordLike,
} from '../../utils/logHelpers';

const API_BASE = import.meta.env.VITE_API_URL || '';

interface DbPingInfo {
  name: string;
  status: string;
  connected: boolean;
  latency_ms: number | null;
  host?: string;
  port?: number;
  database?: string;
  read_only?: boolean;
}

interface MonitoringConsoleData {
  timestamp: string;
  tier1_databases: {
    hosxp: DbPingInfo;
    auth_db: DbPingInfo;
    dashboard_db: DbPingInfo;
    log_db: {
      name: string;
      status: string;
      connected: boolean;
      total_logs: number;
      error_logs: number;
      warning_logs: number;
      cross_check_logs: number;
    };
  };
  tier2_api_scheduler: {
    status: string;
    started_at: string;
    uptime_seconds: number;
    poll_interval_seconds: number;
    poll_count: number;
    success_count: number;
    error_count: number;
    last_poll_at: string | null;
    last_error_message: string | null;
    last_fetch_duration_ms: number;
    within_10s_sla: boolean;
    cache: {
      last_seen_vitals_count: number;
      patients_cache_count: number;
      last_clear_date: string | null;
    };
  };
  tier3_alert_channel: {
    status: string;
    active_clients: number;
    last_broadcast_at: string | null;
    total_broadcasts: number;
  };
  realtime_crosscheck: RealTimeCrossCheckState | null;
}

interface MonitoringConsolePanelProps {
  onOpenFullLogs?: () => void;
}

function formatUptime(sec: number): string {
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (h > 0) return `${h} ชม. ${m} นาที`;
  if (m > 0) return `${m} นาที ${s} วินาที`;
  return `${s} วินาที`;
}

function deliveryLabelTh(status: string): { text: string; bg: string; color: string; border: string } {
  switch (status) {
    case 'DELIVERED_WITHIN_10S':
      return { text: '✅ แสดงบนจอแล้ว (≤10s)', bg: '#dcfce7', color: '#15803d', border: '#86efac' };
    case 'DELIVERED_SLOW_OVER_10S':
      return { text: '⚠️ แสดงช้า (>10s)', bg: '#fef3c7', color: '#b45309', border: '#fcd34d' };
    case 'DELIVERY_TIMEOUT_OVER_10S':
      return { text: '🚨 เกิน 10s ยังไม่ยืนยันรับ', bg: '#fee2e2', color: '#b91c1c', border: '#fca5a5' };
    case 'PENDING_DISPLAY':
      return { text: '⏳ รอหน้าจอยืนยันรับ', bg: '#e0f2fe', color: '#0369a1', border: '#7dd3fc' };
    case 'NO_WS_CLIENT_ONLINE':
      return { text: '💤 ไม่มีหน้าจอเปิดอยู่', bg: '#f1f5f9', color: '#475569', border: '#cbd5e1' };
    case 'SUPPRESSED_ALREADY_TREATED':
      return { text: '🛡️ รักษา/Rule Out แล้ว', bg: '#f3e8ff', color: '#6b21a8', border: '#d8b4fe' };
    case 'BLOCKED_INCOMPLETE':
      return { text: '🚫 ระงับคำนวณ (ข้อมูลไม่ครบ)', bg: '#fef2f2', color: '#991b1b', border: '#fecaca' };
    default:
      return { text: '— ไม่เข้าเกณฑ์แจ้งเตือน', bg: '#f8fafc', color: '#64748b', border: '#e2e8f0' };
  }
}

export default function MonitoringConsolePanel({ onOpenFullLogs }: MonitoringConsolePanelProps) {
  const [data, setData] = useState<MonitoringConsoleData | null>(null);
  const [recentEvents, setRecentEvents] = useState<LogRecordLike[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isTakingSnapshot, setIsTakingSnapshot] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [rowFilter, setRowFilter] = useState<'ALL' | 'ISSUES' | 'ALERTS' | 'BLOCKED'>('ALL');
  const [searchQuery, setSearchQuery] = useState('');

  const loadConsole = useCallback(async () => {
    try {
      const [consoleRes, logsRes] = await Promise.all([
        fetch(`${API_BASE}/api/admin/monitoring/console`),
        fetch(`${API_BASE}/api/system/logs?component=CROSS_CHECK&limit=25`),
      ]);
      if (consoleRes.ok) {
        setData(await consoleRes.json());
      }
      if (logsRes.ok) {
        const lData = await logsRes.json();
        setRecentEvents(lData.logs || []);
      }
    } catch {
      /* offline */
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadConsole();
    if (!autoRefresh) return;
    const timer = setInterval(loadConsole, 5000);
    return () => clearInterval(timer);
  }, [loadConsole, autoRefresh]);

  const handleTakeSnapshot = async () => {
    setIsTakingSnapshot(true);
    try {
      const res = await fetch(`${API_BASE}/api/admin/monitoring/crosscheck-snapshot`, {
        method: 'POST',
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        showToast(err.detail || 'ไม่สามารถบันทึก Cross-Check Snapshot ได้', 'error');
        return;
      }
      const snap: RealTimeCrossCheckState = await res.json();
      downloadCrossCheckSnapshotCSV(snap);
      const s = snap.summary;
      showToast(
        `✅ บันทึก Cross-Check Snapshot (${snap.snapshot_id}) แล้ว: ตรวจ ${s.total_patients} ราย | Parity ${s.data_parity_pct}% · Engine ${s.engine_accuracy_pct}%`,
        snap.overall_status === 'HEALTHY' ? 'success' : 'warning'
      );
      await loadConsole();
    } catch {
      showToast('ไม่สามารถเชื่อมต่อ Backend เพื่อบันทึก Snapshot ได้', 'error');
    } finally {
      setIsTakingSnapshot(false);
    }
  };

  const xc = data?.realtime_crosscheck ?? null;

  const filteredPatients = useMemo(() => {
    const list = xc?.patient_checks || [];
    return list.filter((p) => {
      if (rowFilter === 'ISSUES' && !p.has_issue) return false;
      if (
        rowFilter === 'ALERTS' &&
        !['TRIGGERED_SEPSIS_ALERT', 'TRIGGERED_SINGLE_PARAM_3'].includes(p.expected_alert_status)
      ) {
        return false;
      }
      if (rowFilter === 'BLOCKED' && !p.calculation_blocked) return false;
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase();
        return (
          p.hn.toLowerCase().includes(q) ||
          (p.vn || '').toLowerCase().includes(q) ||
          p.delivery_status.toLowerCase().includes(q)
        );
      }
      return true;
    });
  }, [xc, rowFilter, searchQuery]);

  const overallColor =
    xc?.overall_status === 'MISMATCH'
      ? { bg: '#fee2e2', border: '#f87171', text: '#b91c1c', label: '🚨 พบความคลาดเคลื่อน (MISMATCH)' }
      : xc?.overall_status === 'WARNING'
      ? { bg: '#fef3c7', border: '#fbbf24', text: '#b45309', label: '⚠️ ต้องตรวจสอบ (WARNING)' }
      : { bg: '#dcfce7', border: '#4ade80', text: '#15803d', label: '✅ ระบบปกติ 100% (HEALTHY)' };

  return (
    <div style={{ maxWidth: '1120px', margin: '0 auto', display: 'flex', flexDirection: 'column', gap: '18px' }}>
      {/* ─── Header Bar ─── */}
      <div
        style={{
          background: 'linear-gradient(135deg, #0f172a 0%, #1e293b 100%)',
          color: '#f8fafc',
          borderRadius: '16px',
          padding: '18px 22px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: '12px',
          boxShadow: '0 8px 24px rgba(15, 23, 42, 0.18)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <div
            style={{
              width: '44px',
              height: '44px',
              borderRadius: '12px',
              background: 'linear-gradient(135deg, #0284c7, #2563eb)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: '22px',
            }}
          >
            🖥️
          </div>
          <div>
            <div style={{ fontSize: '16px', fontWeight: 900 }}>
              Monitoring Console & Real-Time 3-Tier Cross-Check
            </div>
            <div style={{ fontSize: '11.5px', color: '#94a3b8', marginTop: '2px' }}>
              ติดตามการเชื่อมต่อครบ 3 ชั้น (HOSxP ↔ API/Scheduler ↔ Alert/WebSocket) และตรวจสอบไขว้สดทุก 10 วินาที
              {data?.timestamp ? ` · อัปเดตล่าสุด ${data.timestamp}` : ''}
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
          <label
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '6px',
              fontSize: '11px',
              fontWeight: 700,
              color: '#cbd5e1',
              background: 'rgba(255,255,255,0.08)',
              padding: '6px 10px',
              borderRadius: '8px',
              cursor: 'pointer',
            }}
          >
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
            />
            <span>Auto-refresh (5s)</span>
          </label>

          <button
            type="button"
            onClick={loadConsole}
            style={{
              padding: '7px 12px',
              borderRadius: '8px',
              fontSize: '11.5px',
              fontWeight: 700,
              cursor: 'pointer',
              border: '1px solid #334155',
              background: '#1e293b',
              color: '#e2e8f0',
              fontFamily: 'inherit',
            }}
          >
            🔄 รีเฟรช
          </button>

          <button
            type="button"
            id="btn-monitoring-crosscheck-snapshot"
            onClick={handleTakeSnapshot}
            disabled={isTakingSnapshot}
            style={{
              padding: '7px 14px',
              borderRadius: '8px',
              fontSize: '11.5px',
              fontWeight: 800,
              cursor: isTakingSnapshot ? 'not-allowed' : 'pointer',
              border: 'none',
              background: isTakingSnapshot ? '#64748b' : 'linear-gradient(135deg, #7c3aed, #4f46e5)',
              color: '#fff',
              fontFamily: 'inherit',
            }}
          >
            {isTakingSnapshot ? '⏳ กำลังบันทึก...' : '📸 บันทึก Cross-Check Snapshot & Export CSV'}
          </button>

          {onOpenFullLogs && (
            <button
              type="button"
              onClick={onOpenFullLogs}
              style={{
                padding: '7px 12px',
                borderRadius: '8px',
                fontSize: '11.5px',
                fontWeight: 700,
                cursor: 'pointer',
                border: '1px solid #0284c7',
                background: '#0369a1',
                color: '#fff',
                fontFamily: 'inherit',
              }}
            >
              📜 Logs เต็มจอ
            </button>
          )}
        </div>
      </div>

      {isLoading && !data ? (
        <div style={{ padding: '48px', textAlign: 'center', color: '#64748b', fontSize: '13px' }}>
          ⏳ กำลังโหลดสถานะระบบทั้ง 3 ชั้น...
        </div>
      ) : (
        <>
          {/* ─── 3-Tier Architecture Status Cards ─── */}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: '14px' }}>
            {/* Tier 1: HIS & Databases */}
            <div
              style={{
                background: '#fff',
                border: '1px solid #e2e8f0',
                borderRadius: '14px',
                padding: '16px',
                boxShadow: '0 2px 8px rgba(0,0,0,0.04)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '10px' }}>
                <span style={{ fontSize: '12.5px', fontWeight: 800, color: '#0f172a' }}>
                  🏥 ชั้นที่ 1: HIS & ฐานข้อมูล
                </span>
                <span
                  style={{
                    fontSize: '10px',
                    fontWeight: 800,
                    padding: '2px 8px',
                    borderRadius: '999px',
                    background: data?.tier1_databases.hosxp.connected ? '#dcfce7' : '#fee2e2',
                    color: data?.tier1_databases.hosxp.connected ? '#15803d' : '#b91c1c',
                  }}
                >
                  {data?.tier1_databases.hosxp.connected ? 'CONNECTED' : 'DEGRADED'}
                </span>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '7px', fontSize: '11.5px' }}>
                {[
                  {
                    label: `HOSxP (${data?.tier1_databases.hosxp.host || '192.168.2.230'}) [RO]`,
                    ok: data?.tier1_databases.hosxp.connected,
                    ms: data?.tier1_databases.hosxp.latency_ms,
                  },
                  {
                    label: 'Auth DB (rtsas_auth)',
                    ok: data?.tier1_databases.auth_db.connected,
                    ms: data?.tier1_databases.auth_db.latency_ms,
                  },
                  {
                    label: 'Dashboard DB (rtsas_dashboard)',
                    ok: data?.tier1_databases.dashboard_db.connected,
                    ms: data?.tier1_databases.dashboard_db.latency_ms,
                  },
                ].map((db) => (
                  <div
                    key={db.label}
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      padding: '6px 9px',
                      borderRadius: '8px',
                      background: '#f8fafc',
                      border: '1px solid #f1f5f9',
                    }}
                  >
                    <span style={{ color: '#334155', fontWeight: 600 }}>
                      {db.ok ? '🟢' : '🔴'} {db.label}
                    </span>
                    <span style={{ fontFamily: 'monospace', fontWeight: 700, color: db.ok ? '#0369a1' : '#dc2626' }}>
                      {db.ms != null ? `${db.ms.toFixed(1)} ms` : 'OFFLINE'}
                    </span>
                  </div>
                ))}
                <div style={{ fontSize: '10.5px', color: '#64748b', marginTop: '2px' }}>
                  💾 Log DB: <strong>{(data?.tier1_databases.log_db.total_logs ?? 0).toLocaleString()}</strong> แถว ·
                  Cross-Check/Integrity: <strong>{(data?.tier1_databases.log_db.cross_check_logs ?? 0).toLocaleString()}</strong>
                </div>
              </div>
            </div>

            {/* Tier 2: API & 10s Scheduler */}
            <div
              style={{
                background: '#fff',
                border: '1px solid #e2e8f0',
                borderRadius: '14px',
                padding: '16px',
                boxShadow: '0 2px 8px rgba(0,0,0,0.04)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '10px' }}>
                <span style={{ fontSize: '12.5px', fontWeight: 800, color: '#0f172a' }}>
                  ⚡ ชั้นที่ 2: API & 10s Scheduler
                </span>
                <span
                  style={{
                    fontSize: '10px',
                    fontWeight: 800,
                    padding: '2px 8px',
                    borderRadius: '999px',
                    background: data?.tier2_api_scheduler.within_10s_sla ? '#dcfce7' : '#fee2e2',
                    color: data?.tier2_api_scheduler.within_10s_sla ? '#15803d' : '#b91c1c',
                  }}
                >
                  {data?.tier2_api_scheduler.within_10s_sla ? 'SLA ≤ 10s PASS' : 'SLA > 10s FAIL'}
                </span>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px', fontSize: '11px' }}>
                <div style={{ padding: '7px 9px', borderRadius: '8px', background: '#f8fafc' }}>
                  <div style={{ color: '#64748b', fontSize: '10px' }}>เวลาดึงข้อมูลล่าสุด</div>
                  <div style={{ fontWeight: 800, color: '#0284c7', fontSize: '14px', marginTop: '2px' }}>
                    {(data?.tier2_api_scheduler.last_fetch_duration_ms ?? 0).toFixed(1)} ms
                  </div>
                </div>
                <div style={{ padding: '7px 9px', borderRadius: '8px', background: '#f8fafc' }}>
                  <div style={{ color: '#64748b', fontSize: '10px' }}>Uptime ระบบ API</div>
                  <div style={{ fontWeight: 800, color: '#1e293b', fontSize: '12.5px', marginTop: '3px' }}>
                    {formatUptime(data?.tier2_api_scheduler.uptime_seconds ?? 0)}
                  </div>
                </div>
                <div style={{ padding: '7px 9px', borderRadius: '8px', background: '#f8fafc' }}>
                  <div style={{ color: '#64748b', fontSize: '10px' }}>รอบ Polling (สำเร็จ/พลาด)</div>
                  <div style={{ fontWeight: 800, color: '#15803d', fontSize: '12.5px', marginTop: '2px' }}>
                    {data?.tier2_api_scheduler.success_count ?? 0} /{' '}
                    <span style={{ color: (data?.tier2_api_scheduler.error_count ?? 0) > 0 ? '#dc2626' : '#64748b' }}>
                      {data?.tier2_api_scheduler.error_count ?? 0}
                    </span>
                  </div>
                </div>
                <div style={{ padding: '7px 9px', borderRadius: '8px', background: '#f8fafc' }}>
                  <div style={{ color: '#64748b', fontSize: '10px' }}>ผู้ป่วยใน API Cache</div>
                  <div style={{ fontWeight: 800, color: '#1e293b', fontSize: '13px', marginTop: '2px' }}>
                    {data?.tier2_api_scheduler.cache.patients_cache_count ?? 0} ราย
                  </div>
                </div>
              </div>
              <div style={{ fontSize: '10.5px', color: '#64748b', marginTop: '8px' }}>
                🕒 Heartbeat ล่าสุด: {data?.tier2_api_scheduler.last_poll_at || 'รอเริ่มรอบแรก'}
              </div>
            </div>

            {/* Tier 3: Alert Channel & WebSocket */}
            <div
              style={{
                background: '#fff',
                border: '1px solid #e2e8f0',
                borderRadius: '14px',
                padding: '16px',
                boxShadow: '0 2px 8px rgba(0,0,0,0.04)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '10px' }}>
                <span style={{ fontSize: '12.5px', fontWeight: 800, color: '#0f172a' }}>
                  🔔 ชั้นที่ 3: ระบบแจ้งเตือน & WebSocket
                </span>
                <span
                  style={{
                    fontSize: '10px',
                    fontWeight: 800,
                    padding: '2px 8px',
                    borderRadius: '999px',
                    background: (data?.tier3_alert_channel.active_clients ?? 0) > 0 ? '#dcfce7' : '#f1f5f9',
                    color: (data?.tier3_alert_channel.active_clients ?? 0) > 0 ? '#15803d' : '#475569',
                  }}
                >
                  {(data?.tier3_alert_channel.active_clients ?? 0) > 0 ? 'ONLINE' : 'STANDBY'}
                </span>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px', fontSize: '11px' }}>
                <div style={{ padding: '7px 9px', borderRadius: '8px', background: '#f8fafc' }}>
                  <div style={{ color: '#64748b', fontSize: '10px' }}>หน้าจอเชื่อมต่อสด (WS)</div>
                  <div style={{ fontWeight: 800, color: '#6d28d9', fontSize: '15px', marginTop: '2px' }}>
                    {data?.tier3_alert_channel.active_clients ?? 0} จอ
                  </div>
                </div>
                <div style={{ padding: '7px 9px', borderRadius: '8px', background: '#f8fafc' }}>
                  <div style={{ color: '#64748b', fontSize: '10px' }}>Broadcast สะสม</div>
                  <div style={{ fontWeight: 800, color: '#1e293b', fontSize: '14px', marginTop: '2px' }}>
                    {data?.tier3_alert_channel.total_broadcasts ?? 0} ครั้ง
                  </div>
                </div>
                <div style={{ padding: '7px 9px', borderRadius: '8px', background: '#f8fafc' }}>
                  <div style={{ color: '#64748b', fontSize: '10px' }}>Alert ยืนยันแสดงบนจอ</div>
                  <div style={{ fontWeight: 800, color: '#15803d', fontSize: '13px', marginTop: '2px' }}>
                    {xc?.summary.alerts_delivered_within_10s ?? 0} / {xc?.summary.alerts_triggered_count ?? 0}
                  </div>
                </div>
                <div style={{ padding: '7px 9px', borderRadius: '8px', background: '#f8fafc' }}>
                  <div style={{ color: '#64748b', fontSize: '10px' }}>ความหน่วงเฉลี่ยถึงจอ</div>
                  <div style={{ fontWeight: 800, color: '#0369a1', fontSize: '13px', marginTop: '2px' }}>
                    {xc?.summary.avg_delivery_latency_ms != null ? `${xc.summary.avg_delivery_latency_ms} ms` : '—'}
                  </div>
                </div>
              </div>
              <div style={{ fontSize: '10.5px', color: '#64748b', marginTop: '8px' }}>
                📡 Broadcast ล่าสุด: {data?.tier3_alert_channel.last_broadcast_at || 'ยังไม่มีการส่ง'}
              </div>
            </div>
          </div>

          {/* ─── Real-Time Cross-Check KPI Strip ─── */}
          <div
            style={{
              background: '#fff',
              border: `1px solid ${overallColor.border}`,
              borderRadius: '16px',
              padding: '18px 20px',
              boxShadow: '0 2px 10px rgba(0,0,0,0.04)',
              display: 'flex',
              flexDirection: 'column',
              gap: '14px',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
              <div>
                <div style={{ fontSize: '14px', fontWeight: 800, color: '#0f172a' }}>
                  ⚖️ ผลการตรวจสอบไขว้แบบเรียลไทม์ (Real-Time 3-Pair Cross-Check)
                </div>
                <div style={{ fontSize: '11px', color: '#64748b', marginTop: '2px' }}>
                  ตรวจอัตโนมัติในหน่วยความจำทุก 10 วินาที · ล่าสุด: {xc?.checked_at || 'รอจบรอบ Polling แรก'}
                </div>
              </div>
              <span
                style={{
                  padding: '5px 12px',
                  borderRadius: '999px',
                  fontSize: '11.5px',
                  fontWeight: 800,
                  background: overallColor.bg,
                  color: overallColor.text,
                  border: `1px solid ${overallColor.border}`,
                }}
              >
                {overallColor.label}
              </span>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: '12px' }}>
              <div style={{ padding: '12px', borderRadius: '12px', background: '#f0fdf4', border: '1px solid #bbf7d0' }}>
                <div style={{ fontSize: '10.5px', fontWeight: 700, color: '#166534' }}>1. HOSxP ↔ API Data Parity</div>
                <div style={{ fontSize: '20px', fontWeight: 900, color: '#15803d', marginTop: '4px' }}>
                  {xc ? `${xc.summary.data_parity_pct}%` : '—'}
                </div>
                <div style={{ fontSize: '10.5px', color: '#166534' }}>
                  ตรงกัน {xc?.summary.parity_match_count ?? 0}/{xc?.summary.total_patients ?? 0} ราย (เพี้ยน {xc?.summary.parity_mismatch_count ?? 0})
                </div>
              </div>

              <div style={{ padding: '12px', borderRadius: '12px', background: '#eff6ff', border: '1px solid #bfdbfe' }}>
                <div style={{ fontSize: '10.5px', fontWeight: 700, color: '#1e40af' }}>2. NEWS Independent Engine</div>
                <div style={{ fontSize: '20px', fontWeight: 900, color: '#1d4ed8', marginTop: '4px' }}>
                  {xc ? `${xc.summary.engine_accuracy_pct}%` : '—'}
                </div>
                <div style={{ fontSize: '10.5px', color: '#1e40af' }}>
                  ผ่าน {xc?.summary.engine_pass_count ?? 0}/{xc?.summary.total_patients ?? 0} ราย (คลาดเคลื่อน {xc?.summary.engine_mismatch_count ?? 0})
                </div>
              </div>

              <div style={{ padding: '12px', borderRadius: '12px', background: '#f5f3ff', border: '1px solid #ddd6fe' }}>
                <div style={{ fontSize: '10.5px', fontWeight: 700, color: '#5b21b6' }}>3. Alert Triggered ↔ UI Receipt</div>
                <div style={{ fontSize: '20px', fontWeight: 900, color: '#6d28d9', marginTop: '4px' }}>
                  {xc?.summary.alerts_delivered_within_10s ?? 0} / {xc?.summary.alerts_triggered_count ?? 0}
                </div>
                <div style={{ fontSize: '10.5px', color: '#5b21b6' }}>
                  Timeout &gt;10s: {xc?.summary.alerts_timeout_over_10s ?? 0} · รอรับ: {xc?.summary.alerts_pending_display ?? 0}
                </div>
              </div>

              <div style={{ padding: '12px', borderRadius: '12px', background: '#fffbeb', border: '1px solid #fde68a' }}>
                <div style={{ fontSize: '10.5px', fontWeight: 700, color: '#92400e' }}>4. Data Completeness Guard</div>
                <div style={{ fontSize: '15px', fontWeight: 900, color: '#b45309', marginTop: '6px' }}>
                  ครบ {xc?.summary.complete_count ?? 0} · รอ O₂/AVPU {xc?.summary.pending_avpu_o2_count ?? 0}
                </div>
                <div style={{ fontSize: '10.5px', color: '#92400e', marginTop: '2px' }}>
                  ระงับคำนวณ (ขาดสัญญาณชีพ): <strong>{xc?.summary.blocked_missing_vitals_count ?? 0} ราย</strong>
                </div>
              </div>
            </div>

            {/* Filter & Search Bar */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
              <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                {(
                  [
                    { id: 'ALL', label: `ทั้งหมด (${xc?.patient_checks.length ?? 0})` },
                    { id: 'ISSUES', label: `🚨 Mismatch/Timeout (${(xc?.patient_checks || []).filter((p) => p.has_issue).length})` },
                    {
                      id: 'ALERTS',
                      label: `🔔 มีแจ้งเตือน (${(xc?.patient_checks || []).filter((p) => ['TRIGGERED_SEPSIS_ALERT', 'TRIGGERED_SINGLE_PARAM_3'].includes(p.expected_alert_status)).length})`,
                    },
                    { id: 'BLOCKED', label: `🚫 ระงับคำนวณ (${(xc?.patient_checks || []).filter((p) => p.calculation_blocked).length})` },
                  ] as const
                ).map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    onClick={() => setRowFilter(f.id)}
                    style={{
                      padding: '5px 10px',
                      borderRadius: '8px',
                      fontSize: '11px',
                      fontWeight: 700,
                      cursor: 'pointer',
                      fontFamily: 'inherit',
                      border: `1px solid ${rowFilter === f.id ? '#2563eb' : '#e2e8f0'}`,
                      background: rowFilter === f.id ? '#eff6ff' : '#f8fafc',
                      color: rowFilter === f.id ? '#1d4ed8' : '#475569',
                    }}
                  >
                    {f.label}
                  </button>
                ))}
              </div>

              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="ค้นหา HN, VN, สถานะ..."
                style={{
                  padding: '6px 10px',
                  borderRadius: '8px',
                  border: '1px solid #cbd5e1',
                  fontSize: '11.5px',
                  width: '220px',
                  fontFamily: 'inherit',
                }}
              />
            </div>

            {/* Per-Patient Real-Time Cross-Check Table */}
            <div style={{ maxHeight: '340px', overflowY: 'auto', border: '1px solid #e2e8f0', borderRadius: '10px' }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '11px', textAlign: 'left' }}>
                <thead style={{ position: 'sticky', top: 0, background: '#f1f5f9', zIndex: 1 }}>
                  <tr>
                    <th style={{ padding: '8px 10px', color: '#334155', fontWeight: 800 }}>HN / VN</th>
                    <th style={{ padding: '8px 10px', color: '#334155', fontWeight: 800 }}>HOSxP ↔ API</th>
                    <th style={{ padding: '8px 10px', color: '#334155', fontWeight: 800 }}>ความครบถ้วน</th>
                    <th style={{ padding: '8px 10px', color: '#334155', fontWeight: 800 }}>NEWS (API vs Ref)</th>
                    <th style={{ padding: '8px 10px', color: '#334155', fontWeight: 800 }}>การส่งแจ้งเตือนถึงจอ UI</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredPatients.length === 0 ? (
                    <tr>
                      <td colSpan={5} style={{ padding: '28px', textAlign: 'center', color: '#94a3b8' }}>
                        ไม่พบรายการที่ตรงกับเงื่อนไข
                      </td>
                    </tr>
                  ) : (
                    filteredPatients.map((p) => {
                      const delBadge = deliveryLabelTh(p.delivery_status);
                      return (
                        <tr
                          key={`${p.hn}_${p.vn || ''}`}
                          style={{
                            borderTop: '1px solid #f1f5f9',
                            background: p.has_issue ? '#fef2f2' : '#ffffff',
                          }}
                        >
                          <td style={{ padding: '8px 10px', fontFamily: 'monospace' }}>
                            <div style={{ fontWeight: 800, color: '#0f172a' }}>{p.hn}</div>
                            <div style={{ fontSize: '10px', color: '#64748b' }}>VN: {p.vn || '-'}</div>
                          </td>
                          <td style={{ padding: '8px 10px' }}>
                            <span
                              style={{
                                padding: '2px 7px',
                                borderRadius: '6px',
                                fontWeight: 800,
                                fontSize: '10.5px',
                                background: p.parity_status === 'MATCH' ? '#dcfce7' : '#fee2e2',
                                color: p.parity_status === 'MATCH' ? '#15803d' : '#b91c1c',
                              }}
                            >
                              {p.parity_status === 'MATCH' ? '✓ MATCH' : '✕ MISMATCH'}
                            </span>
                            {p.parity_diffs.length > 0 && (
                              <div style={{ fontSize: '10px', color: '#b91c1c', marginTop: '2px' }}>
                                {p.parity_diffs.join(', ')}
                              </div>
                            )}
                          </td>
                          <td style={{ padding: '8px 10px' }}>
                            <span
                              style={{
                                fontSize: '10.5px',
                                fontWeight: 700,
                                color:
                                  p.completeness_status === 'COMPLETE'
                                    ? '#15803d'
                                    : p.completeness_status === 'INCOMPLETE_PENDING_AVPU_O2'
                                    ? '#b45309'
                                    : '#b91c1c',
                              }}
                            >
                              {p.completeness_status === 'COMPLETE'
                                ? '✅ ครบถ้วน'
                                : p.completeness_status === 'INCOMPLETE_PENDING_AVPU_O2'
                                ? '⏳ รอ AVPU/O₂'
                                : '🚫 ขาดสัญญาณชีพ (ระงับ)'}
                            </span>
                          </td>
                          <td style={{ padding: '8px 10px' }}>
                            <span
                              style={{
                                padding: '2px 7px',
                                borderRadius: '6px',
                                fontWeight: 800,
                                fontSize: '10.5px',
                                background: p.engine_status === 'PASS' ? '#eff6ff' : '#fee2e2',
                                color: p.engine_status === 'PASS' ? '#1d4ed8' : '#b91c1c',
                              }}
                            >
                              {p.engine_status === 'PASS' ? '✓' : '✕'} {p.api_news_score} vs {p.ref_news_score} ({p.api_risk_level})
                            </span>
                          </td>
                          <td style={{ padding: '8px 10px' }}>
                            <span
                              style={{
                                padding: '2px 7px',
                                borderRadius: '6px',
                                fontWeight: 700,
                                fontSize: '10px',
                                background: delBadge.bg,
                                color: delBadge.color,
                                border: `1px solid ${delBadge.border}`,
                              }}
                            >
                              {delBadge.text}
                              {p.delivery_latency_ms != null && p.delivery_status.startsWith('DELIVERED')
                                ? ` (${p.delivery_latency_ms} ms)`
                                : ''}
                            </span>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* ─── Live Cross-Check & Integrity Event Feed ─── */}
          <div
            style={{
              background: '#fff',
              border: '1px solid #e2e8f0',
              borderRadius: '14px',
              padding: '16px 20px',
              boxShadow: '0 2px 8px rgba(0,0,0,0.04)',
            }}
          >
            <div style={{ fontSize: '13px', fontWeight: 800, color: '#0f172a', marginBottom: '10px' }}>
              📜 เหตุการณ์ Cross-Check, Alert UI และ Data Integrity ล่าสุด (Event-Driven)
            </div>
            {recentEvents.length === 0 ? (
              <div style={{ fontSize: '12px', color: '#94a3b8', textAlign: 'center', padding: '18px' }}>
                ยังไม่มีบันทึกเหตุการณ์ในหมวด Cross-Check
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '6px', maxHeight: '220px', overflowY: 'auto' }}>
                {recentEvents.map((ev, idx) => {
                  const badges = extractLogSummaryBadges(ev.details);
                  const isErr = ev.level.toUpperCase() === 'ERROR';
                  const isWarn = ev.level.toUpperCase().includes('WARN');
                  return (
                    <div
                      key={ev.id ?? idx}
                      style={{
                        padding: '8px 10px',
                        borderRadius: '8px',
                        background: isErr ? '#fef2f2' : isWarn ? '#fffbeb' : '#f8fafc',
                        borderLeft: `3px solid ${isErr ? '#dc2626' : isWarn ? '#d97706' : '#0284c7'}`,
                        fontSize: '11px',
                      }}
                    >
                      <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' }}>
                        <span style={{ fontFamily: 'monospace', color: '#64748b', fontWeight: 600 }}>{ev.timestamp}</span>
                        <span style={{ fontWeight: 800, color: '#5b21b6' }}>{ev.component}</span>
                        <span style={{ color: '#1e293b', fontWeight: 600 }}>{ev.message}</span>
                      </div>
                      {badges.length > 0 && (
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '5px', marginTop: '4px' }}>
                          {badges.slice(0, 5).map((b) => (
                            <span
                              key={b.key}
                              style={{
                                fontSize: '10px',
                                fontWeight: 700,
                                padding: '1px 6px',
                                borderRadius: '5px',
                                background: '#ffffff',
                                border: '1px solid #e2e8f0',
                                color: '#334155',
                              }}
                            >
                              {b.text}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
