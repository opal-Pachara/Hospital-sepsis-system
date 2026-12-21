import { useState, useRef } from 'react';
import { showToast } from '../../components/common/Toast';
import {
  TEMPLATE_RELIABILITY_CSV,
  downloadReliabilityTemplateCSV,
  downloadReliabilityResultCSV,
  type ReliabilityRunResponse,
} from '../../utils/reliabilityCsv';

const ALERT_STATUS_BADGE: Record<string, { bg: string; color: string; border: string; label: string }> = {
  TRIGGERED_SEPSIS_ALERT: {
    bg: '#fef2f2',
    color: '#b91c1c',
    border: '#fca5a5',
    label: '🚨 Sepsis Alert (NEWS ≥ 5)',
  },
  TRIGGERED_SINGLE_PARAM_3: {
    bg: '#fff7ed',
    color: '#c2410c',
    border: '#fdba74',
    label: '⚠️ Single Param (+3)',
  },
  PROMPT_AVPU_O2_REQUIRED: {
    bg: '#fefce8',
    color: '#a16207',
    border: '#fde047',
    label: '⏳ รอประเมิน AVPU/O₂',
  },
  NO_ALERT_LOW_RISK: {
    bg: '#f0fdf4',
    color: '#15803d',
    border: '#86efac',
    label: '✅ ปกติ / เสี่ยงต่ำ',
  },
};

export default function ReliabilityTestPanel() {
  const [csvText, setCsvText] = useState<string>('');
  const [fileName, setFileName] = useState<string>('');
  const [includeHosxpBenchmark, setIncludeHosxpBenchmark] = useState<boolean>(true);
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [runResult, setRunResult] = useState<ReliabilityRunResponse | null>(null);
  const [clientRoundTripMs, setClientRoundTripMs] = useState<number | null>(null);
  const [showSchemaGuide, setShowSchemaGuide] = useState<boolean>(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const previewRowCount = csvText
    ? Math.max(0, csvText.trim().split(/\r?\n/).filter((l) => l.trim().length > 0).length - 1)
    : 0;

  const handleFileSelected = async (file: File | null) => {
    if (!file) return;
    try {
      const text = await file.text();
      setCsvText(text);
      setFileName(file.name);
      setRunResult(null);
      showToast(`โหลดไฟล์ "${file.name}" เรียบร้อย พร้อมประมวลผล`, 'info', 2500);
    } catch {
      showToast('ไม่สามารถอ่านไฟล์ CSV ได้', 'error');
    }
  };

  const handleLoadSample = () => {
    setCsvText(TEMPLATE_RELIABILITY_CSV);
    setFileName('sample-10-cases-template.csv');
    setRunResult(null);
    showToast('โหลดข้อมูลจำลอง 10 กรณีตัวอย่างแล้ว — กด "ประมวลผลคำนวณ NEWS" ได้เลย', 'info', 3000);
  };

  const handleRunEvaluation = async () => {
    if (!csvText.trim()) {
      showToast('กรุณาเลือกไฟล์ .csv หรือกดโหลดข้อมูลตัวอย่างก่อนประมวลผล', 'warning');
      return;
    }
    setIsRunning(true);
    const t0 = performance.now();
    try {
      const res = await fetch('/api/admin/reliability/evaluate-csv', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          csv_content: csvText,
          include_hosxp_fetch_benchmark: includeHosxpBenchmark,
        }),
      });
      const elapsedMs = Math.round((performance.now() - t0) * 100) / 100;
      if (!res.ok) {
        const errData = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(errData.detail || `HTTP ${res.status}`);
      }
      const data: ReliabilityRunResponse = await res.json();
      setRunResult(data);
      setClientRoundTripMs(elapsedMs);
      showToast(
        `ประมวลผลสำเร็จ ${data.summary.total_cases} เคส (${data.summary.combined_fetch_plus_calc_ms.toFixed(1)} ms — ${data.summary.sla_verdict})`,
        data.summary.within_10s_sla ? 'success' : 'warning',
        4500
      );
    } catch (err: any) {
      showToast(`ประมวลผลไม่สำเร็จ: ${err?.message || 'เกิดข้อผิดพลาด'}`, 'error', 5000);
    } finally {
      setIsRunning(false);
    }
  };

  const s = runResult?.summary;

  return (
    <div style={{ maxWidth: '1150px', margin: '0 auto', display: 'flex', flexDirection: 'column', gap: '16px' }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '12px' }}>
        <div>
          <h2 style={{ fontSize: '18px', fontWeight: 900, color: '#0f172a', margin: 0 }}>
            🧪 ทดสอบความเที่ยงของระบบ (Reliability & ≤10s Latency Test)
          </h2>
          <p style={{ fontSize: '12px', color: '#64748b', marginTop: '4px' }}>
            อัปโหลดไฟล์ Mockup Data (.csv) ให้เอนจินคำนวณ NEWS 2012 จริงของระบบประมวลผลและ Export ผลลัพธ์ออกเป็น CSV เพื่อตรวจสอบความคงที่และเวลาตอบสนอง ≤ 10 วินาที
          </p>
        </div>
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          <button
            type="button"
            id="btn-download-reliability-template"
            onClick={downloadReliabilityTemplateCSV}
            style={{
              padding: '8px 14px',
              borderRadius: '10px',
              fontSize: '12px',
              fontWeight: 700,
              background: '#ffffff',
              color: '#1d4ed8',
              border: '1.5px solid #93c5fd',
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
          >
            📥 ดาวน์โหลด Template CSV (10 เคส)
          </button>
          <button
            type="button"
            onClick={() => setShowSchemaGuide((v) => !v)}
            style={{
              padding: '8px 14px',
              borderRadius: '10px',
              fontSize: '12px',
              fontWeight: 700,
              background: '#f8fafc',
              color: '#334155',
              border: '1px solid #cbd5e1',
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
          >
            📖 {showSchemaGuide ? 'ซ่อนคู่มือโครงสร้าง CSV' : 'ดูโครงสร้างคอลัมน์ CSV'}
          </button>
        </div>
      </div>

      {/* Strict Isolation Notice */}
      <div
        style={{
          padding: '12px 16px',
          borderRadius: '12px',
          background: '#eff6ff',
          border: '1.5px solid #bfdbfe',
          color: '#1e3a8a',
          fontSize: '12px',
          display: 'flex',
          alignItems: 'center',
          gap: '10px',
        }}
      >
        <span style={{ fontSize: '18px' }}>🛡️</span>
        <span>
          <strong>โหมดแยกส่วน 100% (Stateless Sandbox):</strong> ข้อมูล Mockup CSV ที่อัปโหลดจะถูกคำนวณผ่านเอนจินจริงของ Backend โดย <strong>ไม่เขียนลงฐานข้อมูล HOSxP, ไม่เขียนลง rtsas_dashboard, ไม่กระทบ Cache ผู้ป่วย ER สด, ไม่ส่งแจ้งเตือน WebSocket และไม่บันทึกลง timestamp_logs.db</strong>
        </span>
      </div>

      {/* Collapsible CSV Schema Reference */}
      {showSchemaGuide && (
        <div
          style={{
            background: '#ffffff',
            borderRadius: '14px',
            border: '1px solid #e2e8f0',
            padding: '16px',
            boxShadow: '0 2px 8px rgba(15,23,42,0.04)',
          }}
        >
          <div style={{ fontSize: '13px', fontWeight: 800, color: '#0f172a', marginBottom: '10px' }}>
            📋 โครงสร้างคอลัมน์ไฟล์ CSV ขาเข้า (รองรับทั้งชื่อมาตรฐานและชื่อฟิลด์ HOSxP)
          </div>
          <div style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '11px' }}>
              <thead>
                <tr style={{ background: '#f8fafc', borderBottom: '1px solid #e2e8f0' }}>
                  <th style={{ padding: '8px', textAlign: 'left' }}>คอลัมน์</th>
                  <th style={{ padding: '8px', textAlign: 'left' }}>ชื่อแทนที่รองรับ</th>
                  <th style={{ padding: '8px', textAlign: 'left' }}>รูปแบบค่า / ตัวอย่าง</th>
                </tr>
              </thead>
              <tbody>
                {[
                  ['case_id', 'id, row_id', 'รหัสเคสทดสอบ เช่น CASE-001'],
                  ['hn', '-', 'รหัส HN สมมติ (ถ้าเว้นจะใช้ case_id)'],
                  ['resp_rate', 'rr', 'อัตราการหายใจ (ครั้ง/นาที) เช่น 26 (เว้นว่างได้เพื่อเทสข้อมูลไม่ครบ)'],
                  ['spo2', 'o2sat', 'SpO₂ (%) เช่น 92'],
                  ['supplemental_oxygen', 'has_oxygen_ventilator, o2', '0 / room_air = ไม่ใช้ O₂, 1 / supplemental = ใช้ออกซิเจนเสริม (+2), เว้นว่าง = ยังไม่ระบุ'],
                  ['temperature', 'temp, bt', 'อุณหภูมิร่างกาย (°C) เช่น 38.8'],
                  ['sbp / dbp', 'bps / bpd', 'ความดันโลหิตตัวบน/ล่าง (mmHg) เช่น 95 / 60'],
                  ['heart_rate', 'hr, pulse', 'ชีพจร (ครั้ง/นาที) เช่น 115'],
                  ['gcs', '-', 'คะแนน GCS (3–15) หรือเว้นว่าง'],
                  ['avpu', 'assessed_avpu', 'A / V / P / U หรือเว้นว่างเพื่อให้ระบบใช้กฎ GCS=15→A / GCS<15→รอประเมิน'],
                  ['expected_news_score (ทางเลือก)', 'expected_score', 'คะแนน NEWS ที่คาดหวัง เพื่อตรวจสอบ MATCH/MISMATCH อัตโนมัติ'],
                  ['expected_alert_status (ทางเลือก)', 'expected_status', 'TRIGGERED_SEPSIS_ALERT | TRIGGERED_SINGLE_PARAM_3 | PROMPT_AVPU_O2_REQUIRED | NO_ALERT_LOW_RISK'],
                ].map(([col, alias, desc]) => (
                  <tr key={col} style={{ borderBottom: '1px solid #f1f5f9' }}>
                    <td style={{ padding: '7px 8px', fontWeight: 700, fontFamily: 'monospace', color: '#1d4ed8' }}>{col}</td>
                    <td style={{ padding: '7px 8px', fontFamily: 'monospace', color: '#64748b' }}>{alias}</td>
                    <td style={{ padding: '7px 8px', color: '#334155' }}>{desc}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Upload & Execute Card */}
      <div
        style={{
          background: '#ffffff',
          borderRadius: '16px',
          border: '1px solid #e2e8f0',
          padding: '20px',
          boxShadow: '0 4px 16px rgba(15,23,42,0.04)',
          display: 'flex',
          flexDirection: 'column',
          gap: '14px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '12px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,text/csv"
              style={{ display: 'none' }}
              onChange={(e) => handleFileSelected(e.target.files?.[0] || null)}
            />
            <button
              type="button"
              id="btn-select-reliability-csv"
              onClick={() => fileInputRef.current?.click()}
              style={{
                padding: '10px 16px',
                borderRadius: '10px',
                fontSize: '13px',
                fontWeight: 700,
                background: '#f1f5f9',
                color: '#0f172a',
                border: '1.5px dashed #94a3b8',
                cursor: 'pointer',
                fontFamily: 'inherit',
              }}
            >
              📂 เลือกไฟล์ .csv จากเครื่อง
            </button>
            <button
              type="button"
              id="btn-load-sample-reliability-csv"
              onClick={handleLoadSample}
              style={{
                padding: '10px 14px',
                borderRadius: '10px',
                fontSize: '12px',
                fontWeight: 700,
                background: '#faf5ff',
                color: '#7e22ce',
                border: '1px solid #d8b4fe',
                cursor: 'pointer',
                fontFamily: 'inherit',
              }}
            >
              📋 โหลดข้อมูลตัวอย่าง 10 เคสทันที
            </button>
            {fileName && (
              <span
                style={{
                  padding: '5px 10px',
                  borderRadius: '8px',
                  background: '#ecfdf5',
                  color: '#047857',
                  border: '1px solid #a7f3d0',
                  fontSize: '12px',
                  fontWeight: 700,
                }}
              >
                📄 {fileName} ({previewRowCount} แถว)
              </span>
            )}
          </div>

          <button
            type="button"
            id="btn-run-reliability-eval"
            disabled={isRunning || !csvText.trim()}
            onClick={handleRunEvaluation}
            style={{
              padding: '11px 22px',
              borderRadius: '10px',
              fontSize: '14px',
              fontWeight: 800,
              border: 'none',
              background: isRunning || !csvText.trim()
                ? '#cbd5e1'
                : 'linear-gradient(135deg, #2563eb, #1d4ed8)',
              color: '#ffffff',
              cursor: isRunning || !csvText.trim() ? 'not-allowed' : 'pointer',
              boxShadow: isRunning || !csvText.trim() ? 'none' : '0 4px 12px rgba(37,99,235,0.3)',
              fontFamily: 'inherit',
            }}
          >
            {isRunning ? '⏳ กำลังประมวลผล...' : '🚀 ประมวลผลคำนวณ NEWS (1 รอบ)'}
          </button>
        </div>

        {/* HOSxP Fetch Benchmark Option */}
        <label
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
            fontSize: '12px',
            color: '#334155',
            cursor: 'pointer',
            userSelect: 'none',
          }}
        >
          <input
            type="checkbox"
            checked={includeHosxpBenchmark}
            onChange={(e) => setIncludeHosxpBenchmark(e.target.checked)}
          />
          <span>
            <strong>วัดเวลาดึงข้อมูลจริงจาก HOSxP (READ-ONLY SELECT Benchmark)</strong> ร่วมด้วยเพื่อพิสูจน์ว่า <code>เวลาดึงข้อมูล + เวลาคำนวณ ≤ 10 วินาที</code>
          </span>
        </label>
      </div>

      {/* Results Section */}
      {runResult && s && (
        <>
          {/* SLA <= 10s Banner */}
          <div
            id="reliability-sla-banner"
            style={{
              padding: '16px 20px',
              borderRadius: '14px',
              background: s.within_10s_sla
                ? 'linear-gradient(135deg, #ecfdf5, #d1fae5)'
                : 'linear-gradient(135deg, #fef2f2, #fee2e2)',
              border: s.within_10s_sla ? '2px solid #34d399' : '2px solid #f87171',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: '12px',
            }}
          >
            <div>
              <div
                style={{
                  fontSize: '16px',
                  fontWeight: 900,
                  color: s.within_10s_sla ? '#065f46' : '#991b1b',
                }}
              >
                {s.within_10s_sla
                  ? `✅ ผ่านเกณฑ์เวลาการดึงข้อมูลและคำนวณ ≤ 10 วินาที (${s.sla_verdict})`
                  : `❌ เกินเกณฑ์ 10 วินาที (${s.sla_verdict})`}
              </div>
              <div style={{ fontSize: '12px', color: '#334155', marginTop: '4px' }}>
                รหัสรอบทดสอบ: <strong>{runResult.run_id}</strong> | เวลาประมวลผล: <strong>{runResult.processed_at}</strong>
              </div>
            </div>
            <button
              type="button"
              id="btn-export-reliability-csv"
              onClick={() => downloadReliabilityResultCSV(runResult, clientRoundTripMs)}
              style={{
                padding: '10px 18px',
                borderRadius: '10px',
                fontSize: '13px',
                fontWeight: 800,
                background: '#047857',
                color: '#ffffff',
                border: 'none',
                cursor: 'pointer',
                boxShadow: '0 4px 12px rgba(4,120,87,0.28)',
                fontFamily: 'inherit',
              }}
            >
              📥 Export ผลลัพธ์เป็น CSV (รอบนี้)
            </button>
          </div>

          {/* Timing & Accuracy KPI Grid */}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: '12px' }}>
            <div style={{ background: '#fff', border: '1px solid #e2e8f0', borderRadius: '12px', padding: '14px' }}>
              <div style={{ fontSize: '11px', fontWeight: 700, color: '#64748b' }}>⏱️ เวลาดึงข้อมูลจริง HOSxP (READ-ONLY)</div>
              <div style={{ fontSize: '22px', fontWeight: 900, color: '#0369a1', marginTop: '4px' }}>
                {s.hosxp_fetch_duration_ms !== null ? `${s.hosxp_fetch_duration_ms.toFixed(2)} ms` : 'ไม่ได้วัด'}
              </div>
              <div style={{ fontSize: '11px', color: '#64748b', marginTop: '2px' }}>
                สถานะ: {s.hosxp_fetch_status}
                {s.hosxp_er_rows_fetched !== null ? ` (${s.hosxp_er_rows_fetched} แถว ER วันนี้)` : ''}
              </div>
            </div>

            <div style={{ background: '#fff', border: '1px solid #e2e8f0', borderRadius: '12px', padding: '14px' }}>
              <div style={{ fontSize: '11px', fontWeight: 700, color: '#64748b' }}>🧮 เวลาคำนวณ NEWS ทั้งชุด ({s.total_cases} เคส)</div>
              <div style={{ fontSize: '22px', fontWeight: 900, color: '#7c3aed', marginTop: '4px' }}>
                {s.batch_total_calc_ms.toFixed(2)} ms
              </div>
              <div style={{ fontSize: '11px', color: '#64748b', marginTop: '2px' }}>
                เฉลี่ย {s.avg_row_calc_ms.toFixed(3)} ms/เคส · อ่าน CSV {s.parse_duration_ms.toFixed(2)} ms
              </div>
            </div>

            <div style={{ background: '#fff', border: '1px solid #e2e8f0', borderRadius: '12px', padding: '14px' }}>
              <div style={{ fontSize: '11px', fontWeight: 700, color: '#64748b' }}>⚡ เวลารวม (Fetch + Parse + Calc)</div>
              <div style={{ fontSize: '22px', fontWeight: 900, color: s.within_10s_sla ? '#15803d' : '#dc2626', marginTop: '4px' }}>
                {(s.combined_fetch_plus_calc_ms / 1000).toFixed(4)} วินาที
              </div>
              <div style={{ fontSize: '11px', color: '#64748b', marginTop: '2px' }}>
                ({s.combined_fetch_plus_calc_ms.toFixed(2)} ms / เกณฑ์ ≤ 10,000 ms) · Round-Trip {clientRoundTripMs ?? '-'} ms
              </div>
            </div>

            <div style={{ background: '#fff', border: '1px solid #e2e8f0', borderRadius: '12px', padding: '14px' }}>
              <div style={{ fontSize: '11px', fontWeight: 700, color: '#64748b' }}>🎯 ผลเทียบ Expected (หากระบุใน CSV)</div>
              <div style={{ fontSize: '22px', fontWeight: 900, color: '#0f172a', marginTop: '4px' }}>
                {s.score_checked > 0 ? `${s.score_matched}/${s.score_checked} (${s.score_match_rate}%)` : `${s.total_cases} เคส`}
              </div>
              <div style={{ fontSize: '11px', color: '#64748b', marginTop: '2px' }}>
                {s.status_checked > 0
                  ? `สถานะแจ้งเตือนตรง: ${s.status_matched}/${s.status_checked} (${s.status_match_rate}%)`
                  : 'ไม่ได้ระบุคอลัมน์ expected_* ในไฟล์'}
              </div>
            </div>
          </div>

          {/* Results Table */}
          <div
            style={{
              background: '#ffffff',
              borderRadius: '14px',
              border: '1px solid #e2e8f0',
              overflow: 'hidden',
              boxShadow: '0 4px 16px rgba(15,23,42,0.04)',
            }}
          >
            <div
              style={{
                padding: '12px 16px',
                background: '#f8fafc',
                borderBottom: '1px solid #e2e8f0',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                flexWrap: 'wrap',
                gap: '8px',
              }}
            >
              <span style={{ fontSize: '13px', fontWeight: 800, color: '#0f172a' }}>
                📊 ตารางผลการคำนวณรายเคส ({runResult.results.length} รายการ)
              </span>
              <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                {Object.entries(s.status_counts).map(([k, count]) => {
                  const style = ALERT_STATUS_BADGE[k] || { bg: '#f1f5f9', color: '#334155', border: '#cbd5e1', label: k };
                  return (
                    <span
                      key={k}
                      style={{
                        fontSize: '11px',
                        fontWeight: 700,
                        padding: '3px 8px',
                        borderRadius: '999px',
                        background: style.bg,
                        color: style.color,
                        border: `1px solid ${style.border}`,
                      }}
                    >
                      {style.label}: {count}
                    </span>
                  );
                })}
              </div>
            </div>

            <div style={{ overflowX: 'auto', maxHeight: '460px' }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '11px' }}>
                <thead>
                  <tr style={{ background: '#f1f5f9', borderBottom: '1px solid #cbd5e1', position: 'sticky', top: 0 }}>
                    <th style={{ padding: '9px 8px', textAlign: 'left' }}>Case ID</th>
                    <th style={{ padding: '9px 8px', textAlign: 'left' }}>สัญญาณชีพนำเข้า</th>
                    <th style={{ padding: '9px 6px', textAlign: 'center' }}>RR</th>
                    <th style={{ padding: '9px 6px', textAlign: 'center' }}>SpO₂</th>
                    <th style={{ padding: '9px 6px', textAlign: 'center' }}>O₂</th>
                    <th style={{ padding: '9px 6px', textAlign: 'center' }}>Temp</th>
                    <th style={{ padding: '9px 6px', textAlign: 'center' }}>SBP</th>
                    <th style={{ padding: '9px 6px', textAlign: 'center' }}>HR</th>
                    <th style={{ padding: '9px 6px', textAlign: 'center' }}>AVPU</th>
                    <th style={{ padding: '9px 8px', textAlign: 'center' }}>NEWS รวม</th>
                    <th style={{ padding: '9px 8px', textAlign: 'left' }}>สถานะแจ้งเตือน</th>
                    <th style={{ padding: '9px 8px', textAlign: 'center' }}>เทียบ Expected</th>
                    <th style={{ padding: '9px 8px', textAlign: 'right' }}>เวลา (ms)</th>
                  </tr>
                </thead>
                <tbody>
                  {runResult.results.map((r) => {
                    const badge = ALERT_STATUS_BADGE[r.alert_status] || {
                      bg: '#f1f5f9',
                      color: '#334155',
                      border: '#cbd5e1',
                      label: r.alert_status,
                    };
                    const scoreCell = (val: number) => (
                      <td
                        style={{
                          padding: '8px 6px',
                          textAlign: 'center',
                          fontWeight: val > 0 ? 800 : 500,
                          color: val === 3 ? '#dc2626' : val >= 1 ? '#ea580c' : '#94a3b8',
                        }}
                      >
                        +{val}
                      </td>
                    );
                    return (
                      <tr key={`${r.row_index}_${r.case_id}`} style={{ borderBottom: '1px solid #f1f5f9' }}>
                        <td style={{ padding: '8px', fontWeight: 700, fontFamily: 'monospace', color: '#0f172a', whiteSpace: 'nowrap' }}>
                          {r.case_id}
                        </td>
                        <td style={{ padding: '8px', color: '#334155', fontSize: '10.5px', minWidth: '210px' }}>
                          RR:{r.resp_rate ?? '-'} | SpO₂:{r.spo2 ?? '-'}% | O₂:{r.supplemental_oxygen == null ? 'รอระบุ' : r.supplemental_oxygen === 1 ? 'เสริม' : 'Air'} | T:{r.temperature ?? '-'} | BP:{r.sbp ?? '-'}/{r.dbp ?? '-'} | HR:{r.heart_rate ?? '-'} | GCS:{r.gcs ?? '-'} ({r.avpu ?? '-'})
                        </td>
                        {scoreCell(r.score_rr)}
                        {scoreCell(r.score_spo2)}
                        {scoreCell(r.score_o2)}
                        {scoreCell(r.score_temp)}
                        {scoreCell(r.score_sbp)}
                        {scoreCell(r.score_hr)}
                        {scoreCell(r.score_avpu)}
                        <td style={{ padding: '8px', textAlign: 'center' }}>
                          <span
                            style={{
                              display: 'inline-block',
                              minWidth: '28px',
                              padding: '3px 8px',
                              borderRadius: '8px',
                              fontWeight: 900,
                              fontSize: '12px',
                              background: r.calculated_news_score >= 5 ? '#dc2626' : r.has_single_param_3 ? '#ea580c' : '#e2e8f0',
                              color: r.calculated_news_score >= 5 || r.has_single_param_3 ? '#ffffff' : '#1e293b',
                            }}
                          >
                            {r.calculated_news_score}
                          </span>
                        </td>
                        <td style={{ padding: '8px' }}>
                          <span
                            style={{
                              display: 'inline-block',
                              padding: '3px 8px',
                              borderRadius: '6px',
                              fontSize: '10.5px',
                              fontWeight: 700,
                              background: badge.bg,
                              color: badge.color,
                              border: `1px solid ${badge.border}`,
                              whiteSpace: 'nowrap',
                            }}
                            title={r.alert_reason}
                          >
                            {badge.label}
                          </span>
                        </td>
                        <td style={{ padding: '8px', textAlign: 'center', whiteSpace: 'nowrap' }}>
                          {r.score_match === null && r.status_match === null ? (
                            <span style={{ color: '#94a3b8' }}>—</span>
                          ) : (
                            <span
                              style={{
                                fontWeight: 700,
                                color:
                                  (r.score_match === null || r.score_match) &&
                                  (r.status_match === null || r.status_match)
                                    ? '#15803d'
                                    : '#dc2626',
                              }}
                            >
                              {(r.score_match === null || r.score_match) &&
                              (r.status_match === null || r.status_match)
                                ? '✅ ตรง'
                                : `❌ ต่าง (คาด ${r.expected_news_score ?? '-'})`}
                            </span>
                          )}
                        </td>
                        <td style={{ padding: '8px', textAlign: 'right', fontFamily: 'monospace', color: '#475569' }}>
                          {r.row_calc_duration_ms.toFixed(3)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
