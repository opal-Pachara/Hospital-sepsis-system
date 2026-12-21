/**
 * CrossCheckWorkbenchPanel.tsx
 *
 * 4-Level Clinical CDSS Research Cross-Check Workbench (IT Admin — Stateless & Isolated):
 *   - Level 2: Score Cross-Check (Percentage Agreement, MAE, Weighted Cohen's Kappa, Discrepancies)
 *   - Level 3: Clinical Cross-Check (2x2 Confusion Matrix TP/FP/FN/TN, Sensitivity/Specificity/Accuracy/PPV/NPV/F1 + 95% CI, FN/FP analysis)
 *   - Level 4: Intervention Cross-Check (READ-ONLY Sepsis Bundle timestamps from rtsas_dashboard + Export CSV for LIS/MAR/Nursing audit)
 */

import { useState, useEffect, useCallback, useRef } from 'react';
import { showToast } from '../../components/common/Toast';
import {
  downloadResearchCrossCheckCSV,
  downloadInterventionCrossCheckCSV,
  type ResearchCrossCheckResponse,
  type InterventionCrossCheckRecord,
} from '../../utils/logHelpers';

const API_BASE = import.meta.env.VITE_API_URL || '';

function formatMetricCi(m: { value: number | null; ci_low: number | null; ci_high: number | null }): string {
  if (m.value === null) return '—';
  return `${m.value.toFixed(2)}% (95% CI: ${m.ci_low?.toFixed(1)}–${m.ci_high?.toFixed(1)}%)`;
}

export default function CrossCheckWorkbenchPanel() {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [alertThreshold, setAlertThreshold] = useState<number>(5);
  const [isEvaluating, setIsEvaluating] = useState(false);
  const [uploadedFileName, setUploadedFileName] = useState<string>('');
  const [result, setResult] = useState<ResearchCrossCheckResponse | null>(null);

  // Level 4: Intervention Cross-Check records
  const [interventions, setInterventions] = useState<InterventionCrossCheckRecord[]>([]);
  const [isLoadingInterventions, setIsLoadingInterventions] = useState(false);

  const loadInterventions = useCallback(async () => {
    setIsLoadingInterventions(true);
    try {
      const res = await fetch(`${API_BASE}/api/admin/crosscheck/interventions?limit=200`);
      if (res.ok) {
        const data = await res.json();
        setInterventions(data.records || []);
      }
    } catch {
      /* offline */
    } finally {
      setIsLoadingInterventions(false);
    }
  }, []);

  useEffect(() => {
    loadInterventions();
  }, [loadInterventions]);

  const runEvaluation = async (csvContent: string, label: string) => {
    setIsEvaluating(true);
    try {
      const res = await fetch(`${API_BASE}/api/admin/crosscheck/evaluate-csv`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ csv_content: csvContent, alert_threshold: alertThreshold }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        showToast(err.detail || 'ไม่สามารถประมวลผลไฟล์ CSV ได้', 'error');
        return;
      }
      const data: ResearchCrossCheckResponse = await res.json();
      setResult(data);
      setUploadedFileName(label);
      showToast(
        `✅ ประมวลผล Cross-Check เสร็จสิ้น (${data.total_rows} แถว ใน ${data.calc_duration_ms} ms) — ไม่กระทบข้อมูลระบบหลัก`,
        'success'
      );
    } catch {
      showToast('ไม่สามารถเชื่อมต่อ Backend ได้', 'error');
    } finally {
      setIsEvaluating(false);
    }
  };

  const handleDownloadTemplate = () => {
    window.open(`${API_BASE}/api/admin/crosscheck/template-csv`, '_blank');
  };

  const handleRunTemplateDirectly = async () => {
    setIsEvaluating(true);
    try {
      const res = await fetch(`${API_BASE}/api/admin/crosscheck/template-csv`);
      if (!res.ok) {
        showToast('ไม่สามารถโหลด Template CSV ได้', 'error');
        return;
      }
      const csvText = await res.text();
      await runEvaluation(csvText, 'rtsas-research-crosscheck-template.csv (12 กรณีตัวอย่าง)');
    } catch {
      showToast('ไม่สามารถโหลด Template CSV ได้', 'error');
      setIsEvaluating(false);
    }
  };

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    await runEvaluation(text, file.name);
    e.target.value = '';
  };

  const sc = result?.score_crosscheck;
  const cl = result?.clinical_crosscheck;

  return (
    <div style={{ maxWidth: '1120px', margin: '0 auto', display: 'flex', flexDirection: 'column', gap: '20px' }}>
      {/* ─── Header Banner ─── */}
      <div
        style={{
          background: 'linear-gradient(135deg, #312e81 0%, #1d4ed8 100%)',
          color: '#ffffff',
          borderRadius: '16px',
          padding: '18px 22px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: '12px',
          boxShadow: '0 8px 24px rgba(49, 46, 129, 0.2)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <div
            style={{
              width: '44px',
              height: '44px',
              borderRadius: '12px',
              background: 'rgba(255,255,255,0.16)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: '22px',
            }}
          >
            🔬
          </div>
          <div>
            <div style={{ fontSize: '16px', fontWeight: 900 }}>
              เครื่องมือตรวจสอบไขว้งานวิจัย (Score · Clinical · Intervention Cross-Check)
            </div>
            <div style={{ fontSize: '11.5px', color: '#c7d2fe', marginTop: '2px' }}>
              ทำงานแบบ Stateless แยกส่วน 100% ไม่กระทบ Cache, WebSocket, HOSxP หรือข้อมูลผู้ป่วยจริง
            </div>
          </div>
        </div>
        <span
          style={{
            padding: '5px 12px',
            borderRadius: '999px',
            fontSize: '11px',
            fontWeight: 800,
            background: 'rgba(255,255,255,0.16)',
            color: '#e0e7ff',
          }}
        >
          🛡️ Isolated Research Sandbox
        </span>
      </div>

      {/* ─── Section A: Score & Clinical Cross-Check (Upload CSV) ─── */}
      <div
        style={{
          background: '#fff',
          border: '1px solid #e2e8f0',
          borderRadius: '16px',
          padding: '20px',
          boxShadow: '0 2px 10px rgba(0,0,0,0.04)',
          display: 'flex',
          flexDirection: 'column',
          gap: '16px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
          <div>
            <div style={{ fontSize: '14.5px', fontWeight: 800, color: '#0f172a' }}>
              📊 ส่วนที่ 1: Score Cross-Check & Clinical Cross-Check (อัปโหลดไฟล์ CSV ผลประเมินอิสระ)
            </div>
            <div style={{ fontSize: '11.5px', color: '#64748b', marginTop: '2px' }}>
              รองรับคอลัมน์สัญญาณชีพ + <code>manual_news_score</code> (คำนวณ Agreement, MAE, Weighted Kappa) +{' '}
              <code>clinical_sepsis_diagnosis</code> (คำนวณ Confusion Matrix, Sensitivity, Specificity, F1 พร้อม 95% CI)
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
            <label style={{ fontSize: '11.5px', fontWeight: 700, color: '#334155', display: 'flex', alignItems: 'center', gap: '6px' }}>
              <span>เกณฑ์แจ้งเตือน NEWS ≥</span>
              <input
                type="number"
                min={1}
                max={15}
                value={alertThreshold}
                onChange={(e) => setAlertThreshold(Math.max(1, Number(e.target.value) || 5))}
                style={{
                  width: '54px',
                  padding: '5px 8px',
                  borderRadius: '8px',
                  border: '1px solid #cbd5e1',
                  fontSize: '12px',
                  fontWeight: 800,
                  textAlign: 'center',
                }}
              />
            </label>

            <button
              type="button"
              onClick={handleDownloadTemplate}
              style={{
                padding: '8px 12px',
                borderRadius: '9px',
                fontSize: '11.5px',
                fontWeight: 700,
                cursor: 'pointer',
                fontFamily: 'inherit',
                border: '1px solid #cbd5e1',
                background: '#f8fafc',
                color: '#334155',
              }}
            >
              📥 ดาวน์โหลด Template CSV
            </button>

            <button
              type="button"
              id="btn-run-crosscheck-template"
              onClick={handleRunTemplateDirectly}
              disabled={isEvaluating}
              style={{
                padding: '8px 12px',
                borderRadius: '9px',
                fontSize: '11.5px',
                fontWeight: 700,
                cursor: isEvaluating ? 'not-allowed' : 'pointer',
                fontFamily: 'inherit',
                border: '1px solid #bfdbfe',
                background: '#eff6ff',
                color: '#1d4ed8',
              }}
            >
              ⚡ ทดสอบด้วยข้อมูลตัวอย่าง (12 กรณี)
            </button>

            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,text/csv"
              onChange={handleFileChange}
              style={{ display: 'none' }}
            />
            <button
              type="button"
              id="btn-upload-crosscheck-csv"
              onClick={() => fileInputRef.current?.click()}
              disabled={isEvaluating}
              style={{
                padding: '8px 14px',
                borderRadius: '9px',
                fontSize: '11.5px',
                fontWeight: 800,
                cursor: isEvaluating ? 'not-allowed' : 'pointer',
                fontFamily: 'inherit',
                border: 'none',
                background: 'linear-gradient(135deg, #4f46e5, #2563eb)',
                color: '#fff',
              }}
            >
              {isEvaluating ? '⏳ กำลังวิเคราะห์...' : '📂 อัปโหลดไฟล์ .CSV'}
            </button>

            {result && (
              <button
                type="button"
                onClick={() => downloadResearchCrossCheckCSV(result)}
                style={{
                  padding: '8px 12px',
                  borderRadius: '9px',
                  fontSize: '11.5px',
                  fontWeight: 800,
                  cursor: 'pointer',
                  fontFamily: 'inherit',
                  border: '1px solid #86efac',
                  background: '#dcfce7',
                  color: '#15803d',
                }}
              >
                📥 Export ผลวิเคราะห์ (CSV)
              </button>
            )}
          </div>
        </div>

        {result && (
          <>
            <div
              style={{
                padding: '10px 14px',
                borderRadius: '10px',
                background: '#f8fafc',
                border: '1px solid #e2e8f0',
                fontSize: '11.5px',
                color: '#334155',
                display: 'flex',
                justifyContent: 'space-between',
                flexWrap: 'wrap',
                gap: '8px',
              }}
            >
              <span>
                📄 ไฟล์ที่วิเคราะห์: <strong>{uploadedFileName}</strong> · ทั้งหมด <strong>{result.total_rows}</strong> แถว (ประมวลผล{' '}
                <strong>{result.complete_rows}</strong> · ระงับเพราะข้อมูลไม่ครบ <strong>{result.incomplete_blocked_rows}</strong>)
              </span>
              <span>⚡ ใช้เวลาคำนวณ {result.calc_duration_ms} ms</span>
            </div>

            {/* ── Score Cross-Check + Clinical Cross-Check 2-column Grid ── */}
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px' }}>
              {/* Score Cross-Check Card */}
              <div style={{ padding: '16px', borderRadius: '12px', background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <div style={{ fontSize: '13px', fontWeight: 800, color: '#0f172a', marginBottom: '10px' }}>
                  🎯 Score Cross-Check (Manual vs System NEWS)
                </div>
                {sc && sc.n_compared > 0 ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', fontSize: '11.5px' }}>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px' }}>
                      <div style={{ padding: '10px', borderRadius: '8px', background: '#fff', border: '1px solid #e2e8f0' }}>
                        <div style={{ fontSize: '10px', color: '#64748b' }}>Percentage Agreement</div>
                        <div style={{ fontSize: '18px', fontWeight: 900, color: '#15803d' }}>
                          {sc.percentage_agreement}% ({sc.exact_agreement_count}/{sc.n_compared})
                        </div>
                      </div>
                      <div style={{ padding: '10px', borderRadius: '8px', background: '#fff', border: '1px solid #e2e8f0' }}>
                        <div style={{ fontSize: '10px', color: '#64748b' }}>Mean Absolute Error (MAE)</div>
                        <div style={{ fontSize: '18px', fontWeight: 900, color: '#0284c7' }}>
                          {sc.mae} คะแนน
                        </div>
                      </div>
                      <div style={{ padding: '10px', borderRadius: '8px', background: '#fff', border: '1px solid #e2e8f0' }}>
                        <div style={{ fontSize: '10px', color: '#64748b' }}>Weighted Kappa (Linear)</div>
                        <div style={{ fontSize: '16px', fontWeight: 900, color: '#6d28d9' }}>
                          κ = {sc.weighted_kappa_linear ?? '—'}
                        </div>
                      </div>
                      <div style={{ padding: '10px', borderRadius: '8px', background: '#fff', border: '1px solid #e2e8f0' }}>
                        <div style={{ fontSize: '10px', color: '#64748b' }}>Weighted Kappa (Quadratic)</div>
                        <div style={{ fontSize: '16px', fontWeight: 900, color: '#4f46e5' }}>
                          κ = {sc.weighted_kappa_quadratic ?? '—'}
                        </div>
                      </div>
                    </div>
                    <div
                      style={{
                        padding: '8px 10px',
                        borderRadius: '8px',
                        background: '#eff6ff',
                        border: '1px solid #bfdbfe',
                        color: '#1e40af',
                        fontWeight: 700,
                      }}
                    >
                      แปลผลความสอดคล้อง (Landis &amp; Koch): {sc.kappa_interpretation} · Within ±1 pt: {sc.within_1_point_pct}%
                    </div>

                    {sc.discrepancies.length > 0 && (
                      <div style={{ marginTop: '4px' }}>
                        <div style={{ fontSize: '11px', fontWeight: 800, color: '#b45309', marginBottom: '4px' }}>
                          ⚠️ รายการคะแนนไม่ตรงกัน (Score Discrepancy: {sc.discrepancies.length} ราย)
                        </div>
                        {sc.discrepancies.map((d) => (
                          <div
                            key={d.case_id}
                            style={{
                              padding: '6px 8px',
                              borderRadius: '6px',
                              background: '#fffbeb',
                              border: '1px solid #fde68a',
                              marginBottom: '4px',
                              fontSize: '10.5px',
                            }}
                          >
                            <strong>{d.case_id} ({d.hn})</strong>: Manual = {d.manual_news_score} vs System = {d.system_news_score}{' '}
                            (ต่าง {d.diff > 0 ? `+${d.diff}` : d.diff}) {d.note ? `· ${d.note}` : ''}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ) : (
                  <div style={{ color: '#94a3b8', fontSize: '12px' }}>ไม่พบคอลัมน์ manual_news_score ในไฟล์นี้</div>
                )}
              </div>

              {/* Clinical Cross-Check Card */}
              <div style={{ padding: '16px', borderRadius: '12px', background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <div style={{ fontSize: '13px', fontWeight: 800, color: '#0f172a', marginBottom: '10px' }}>
                  🩺 Clinical Cross-Check (Confusion Matrix · NEWS ≥ {cl?.alert_threshold})
                </div>
                {cl && cl.n_compared > 0 ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', fontSize: '11.5px' }}>
                    {/* 2x2 Confusion Matrix */}
                    <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'center', background: '#fff' }}>
                      <thead>
                        <tr style={{ background: '#e2e8f0' }}>
                          <th style={{ padding: '6px', border: '1px solid #cbd5e1' }}>ผลระบบ \ วินิจฉัยแพทย์</th>
                          <th style={{ padding: '6px', border: '1px solid #cbd5e1' }}>Sepsis (+)</th>
                          <th style={{ padding: '6px', border: '1px solid #cbd5e1' }}>Non-Sepsis (−)</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr>
                          <td style={{ padding: '6px', border: '1px solid #cbd5e1', fontWeight: 700 }}>แจ้งเตือน (+)</td>
                          <td style={{ padding: '8px', border: '1px solid #cbd5e1', background: '#dcfce7', fontWeight: 900, color: '#15803d' }}>
                            TP = {cl.confusion_matrix.tp}
                          </td>
                          <td style={{ padding: '8px', border: '1px solid #cbd5e1', background: '#fef3c7', fontWeight: 800, color: '#b45309' }}>
                            FP = {cl.confusion_matrix.fp}
                          </td>
                        </tr>
                        <tr>
                          <td style={{ padding: '6px', border: '1px solid #cbd5e1', fontWeight: 700 }}>ไม่แจ้งเตือน (−)</td>
                          <td
                            style={{
                              padding: '8px',
                              border: '1px solid #cbd5e1',
                              background: cl.confusion_matrix.fn > 0 ? '#fee2e2' : '#f8fafc',
                              fontWeight: 900,
                              color: cl.confusion_matrix.fn > 0 ? '#b91c1c' : '#475569',
                            }}
                          >
                            FN = {cl.confusion_matrix.fn}
                          </td>
                          <td style={{ padding: '8px', border: '1px solid #cbd5e1', background: '#eff6ff', fontWeight: 900, color: '#1d4ed8' }}>
                            TN = {cl.confusion_matrix.tn}
                          </td>
                        </tr>
                      </tbody>
                    </table>

                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '6px', fontSize: '11px' }}>
                      <div style={{ padding: '6px 8px', borderRadius: '6px', background: '#fff', border: '1px solid #e2e8f0' }}>
                        <strong>Accuracy:</strong> {formatMetricCi(cl.accuracy)}
                      </div>
                      <div style={{ padding: '6px 8px', borderRadius: '6px', background: '#fff', border: '1px solid #e2e8f0' }}>
                        <strong>Sensitivity:</strong> {formatMetricCi(cl.sensitivity)}
                      </div>
                      <div style={{ padding: '6px 8px', borderRadius: '6px', background: '#fff', border: '1px solid #e2e8f0' }}>
                        <strong>Specificity:</strong> {formatMetricCi(cl.specificity)}
                      </div>
                      <div style={{ padding: '6px 8px', borderRadius: '6px', background: '#fff', border: '1px solid #e2e8f0' }}>
                        <strong>F1-Score:</strong> {cl.f1_score != null ? `${cl.f1_score.toFixed(2)}%` : '—'}
                      </div>
                      <div style={{ padding: '6px 8px', borderRadius: '6px', background: '#fff', border: '1px solid #e2e8f0' }}>
                        <strong>PPV:</strong> {formatMetricCi(cl.ppv)}
                      </div>
                      <div style={{ padding: '6px 8px', borderRadius: '6px', background: '#fff', border: '1px solid #e2e8f0' }}>
                        <strong>NPV:</strong> {formatMetricCi(cl.npv)}
                      </div>
                    </div>

                    {cl.false_negative_cases.length > 0 && (
                      <div style={{ padding: '8px 10px', borderRadius: '8px', background: '#fef2f2', border: '1px solid #fecaca' }}>
                        <div style={{ fontSize: '11px', fontWeight: 800, color: '#b91c1c', marginBottom: '4px' }}>
                          🚨 False Negative (FN — ไม่แจ้งเตือนแต่แพทย์วินิจฉัย Sepsis: {cl.false_negative_cases.length} ราย)
                        </div>
                        {cl.false_negative_cases.map((c) => (
                          <div key={c.case_id} style={{ fontSize: '10.5px', color: '#991b1b' }}>
                            • <strong>{c.case_id} ({c.hn})</strong>: System NEWS = {c.system_news_score} [{c.system_risk_level}]{' '}
                            {c.note ? `— ${c.note}` : ''}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ) : (
                  <div style={{ color: '#94a3b8', fontSize: '12px' }}>ไม่พบคอลัมน์ clinical_sepsis_diagnosis ในไฟล์นี้</div>
                )}
              </div>
            </div>
          </>
        )}
      </div>

      {/* ─── Section B: Level 4 — Intervention Cross-Check (READ-ONLY from rtsas_dashboard) ─── */}
      <div
        style={{
          background: '#fff',
          border: '1px solid #e2e8f0',
          borderRadius: '16px',
          padding: '20px',
          boxShadow: '0 2px 10px rgba(0,0,0,0.04)',
          display: 'flex',
          flexDirection: 'column',
          gap: '12px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '10px' }}>
          <div>
            <div style={{ fontSize: '14.5px', fontWeight: 800, color: '#0f172a' }}>
              💉 ส่วนที่ 2: Intervention Cross-Check (เวลาดำเนินการ Sepsis Bundle เทียบ LIS / MAR / Nursing Record)
            </div>
            <div style={{ fontSize: '11.5px', color: '#64748b', marginTop: '2px' }}>
              ดึงเวลาบันทึกกิจกรรมจริงจาก <code>rtsas_dashboard</code> (ทั้งผู้ป่วยกำลังรักษาและประวัติย้อนหลัง {interventions.length} ราย) พร้อมคอลัมน์ว่างสำหรับลงเวลาอ้างอิงใน Excel
            </div>
          </div>

          <div style={{ display: 'flex', gap: '8px' }}>
            <button
              type="button"
              onClick={loadInterventions}
              disabled={isLoadingInterventions}
              style={{
                padding: '7px 12px',
                borderRadius: '8px',
                fontSize: '11.5px',
                fontWeight: 700,
                cursor: 'pointer',
                fontFamily: 'inherit',
                border: '1px solid #cbd5e1',
                background: '#f8fafc',
                color: '#334155',
              }}
            >
              🔄 {isLoadingInterventions ? 'กำลังโหลด...' : 'รีเฟรช'}
            </button>

            <button
              type="button"
              id="btn-export-intervention-crosscheck-csv"
              onClick={() => downloadInterventionCrossCheckCSV(interventions)}
              disabled={interventions.length === 0}
              style={{
                padding: '7px 14px',
                borderRadius: '8px',
                fontSize: '11.5px',
                fontWeight: 800,
                cursor: interventions.length === 0 ? 'not-allowed' : 'pointer',
                fontFamily: 'inherit',
                border: 'none',
                background: interventions.length === 0 ? '#94a3b8' : 'linear-gradient(135deg, #059669, #047857)',
                color: '#fff',
              }}
            >
              📥 Export Intervention Cross-Check (CSV)
            </button>
          </div>
        </div>

        <div style={{ maxHeight: '280px', overflowY: 'auto', border: '1px solid #e2e8f0', borderRadius: '10px' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '11px', textAlign: 'left' }}>
            <thead style={{ position: 'sticky', top: 0, background: '#f1f5f9' }}>
              <tr>
                <th style={{ padding: '8px 10px', fontWeight: 800, color: '#334155' }}>HN / VN</th>
                <th style={{ padding: '8px 10px', fontWeight: 800, color: '#334155' }}>รับทราบ Alert</th>
                <th style={{ padding: '8px 10px', fontWeight: 800, color: '#334155' }}>เจาะเลือด / Lactate</th>
                <th style={{ padding: '8px 10px', fontWeight: 800, color: '#334155' }}>ยาปฏิชีวนะ IV</th>
                <th style={{ padding: '8px 10px', fontWeight: 800, color: '#334155' }}>สารน้ำ IV</th>
                <th style={{ padding: '8px 10px', fontWeight: 800, color: '#334155' }}>ผลลัพธ์</th>
              </tr>
            </thead>
            <tbody>
              {interventions.length === 0 ? (
                <tr>
                  <td colSpan={6} style={{ padding: '24px', textAlign: 'center', color: '#94a3b8' }}>
                    ยังไม่มีบันทึกกิจกรรม Sepsis Bundle ใน rtsas_dashboard
                  </td>
                </tr>
              ) : (
                interventions.map((r, idx) => (
                  <tr key={`${r.hn}_${r.vn || idx}`} style={{ borderTop: '1px solid #f1f5f9' }}>
                    <td style={{ padding: '7px 10px', fontFamily: 'monospace' }}>
                      <strong>{r.hn}</strong>
                      <div style={{ fontSize: '10px', color: '#64748b' }}>VN: {r.vn || '-'} ({r.source})</div>
                    </td>
                    <td style={{ padding: '7px 10px' }}>{r.acknowledged_at || '—'}</td>
                    <td style={{ padding: '7px 10px' }}>
                      <div>H/C: {r.blood_culture_at || '—'}</div>
                      <div style={{ color: '#64748b' }}>Lac: {r.lactate_at || '—'}</div>
                    </td>
                    <td style={{ padding: '7px 10px' }}>{r.antibiotic_at || '—'}</td>
                    <td style={{ padding: '7px 10px' }}>
                      <div>{r.iv_fluid_at || '—'}</div>
                      {r.iv_fluid_detail && <div style={{ fontSize: '10px', color: '#0369a1' }}>{r.iv_fluid_detail}</div>}
                    </td>
                    <td style={{ padding: '7px 10px', fontWeight: 700, color: '#1e293b' }}>{r.outcome_label}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
