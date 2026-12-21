# คู่มือตัวแปรและขั้นตอนการตรวจสอบไขว้ (Cross-Check Data Dictionary & Guide)
**ระบบแจ้งเตือนภาวะติดเชื้อในกระแสเลือดแบบเรียลไทม์ (RTSAS — Real-Time Sepsis Alert System)**

---

## 1. ภาพรวมกระบวนการทำ Cross-Check ในระบบ RTSAS

การตรวจสอบไขว้ (Cross-Check) ในระบบ RTSAS ออกแบบให้ครอบคลุมทั้ง **การตรวจสอบไขว้แบบเรียลไทม์ (Real-Time 3-Pair Cross-Check)** ที่รันอัตโนมัติทุก 10 วินาทีบนหน้าจอ `🖥️ Monitoring Console` และ **การตรวจสอบไขว้เชิงวิจัย 4 ระดับ (4-Level Clinical CDSS Cross-Check)** บนแท็บ `🔬 ตรวจสอบไขว้ (Cross-Check)` โดยส่งออกหลักฐานเป็นไฟล์ CSV (UTF-8 BOM รองรับ Excel ภาษาไทย) 3 ชุดหลัก:

1. **Real-Time Cross-Check Snapshot CSV** (`rtsas-realtime-crosscheck-*.csv`) — 23 ตัวแปร: พิสูจน์ความตรงกันของข้อมูล HOSxP ↔ API, ความถูกต้องของสูตร NEWS 2012 อิสระ และการส่งแจ้งเตือนถึงหน้าจอผู้ใช้ภายใน ≤ 10 วินาที
2. **Score & Clinical Cross-Check CSV** (`rtsas-research-crosscheck-template.csv` / `rtsas-score-clinical-crosscheck-*.csv`) — 13 ตัวแปรนำเข้า + 7 ตัวแปรผลลัพธ์: พิสูจน์ความสอดคล้องกับคะแนนผู้เชี่ยวชาญอิสระ (Agreement, MAE, Weighted Kappa) และประสิทธิภาพคัดกรองเทียบคำวินิจฉัยแพทย์ (Confusion Matrix + 95% Wilson CI)
3. **Intervention Cross-Check CSV** (`rtsas-intervention-crosscheck-*.csv`) — 23 ตัวแปร: พิสูจน์ความตรงกันของเวลากิจกรรม Sepsis Bundle เทียบกับ LIS / MAR / Nursing Record

---

## 2. พจนานุกรมตัวแปรชุดที่ 1: Real-Time Cross-Check Snapshot CSV (23 ตัวแปร)

> **1 แถว (Row) = ผู้ป่วย ER วันนี้ 1 รายจริงจาก HOSxP** (ส่งออกจากปุ่ม `📸 บันทึก Cross-Check Snapshot & Export CSV` ในแท็บ `🖥️ Monitoring Console`)

### กลุ่มที่ 1: ข้อมูลรอบการตรวจและเกณฑ์เวลา (Metadata & SLA)
| ลำดับ | ชื่อตัวแปร (คอลัมน์) | ความหมาย | ค่าที่เป็นไปได้ / ตัวอย่าง | เกณฑ์ผ่าน (Pass Criteria) |
| :-: | :--- | :--- | :--- | :--- |
| 1 | `Snapshot ID` | รหัสอ้างอิงรอบบันทึก Snapshot | `XC-20261221-213712` | ตรงกับ Log ใน `timestamp_logs.db` |
| 2 | `Checked At` | วันเวลาที่ทำการตรวจไขว้ (ระดับ ms) | `2026-12-21 21:37:12.450` | มี Timestamp ครบถ้วน |
| 3 | `Overall Status` | สถานะรวมของรอบตรวจทั้งระบบ | `HEALTHY`, `WARNING`, `MISMATCH` | `HEALTHY` |
| 4 | `Fetch Duration (ms)` | เวลาที่ใช้ดึงข้อมูล ER วันนี้จาก HOSxP | ตัวเลข (ms) เช่น `24.94` | `≤ 10,000.0` ms |
| 5 | `Within 10s SLA` | ผลประเมินเกณฑ์เวลาดึงข้อมูล ≤ 10 วินาที | `PASS`, `FAIL` | `PASS` |
| 6 | `Active WS Clients` | จำนวนหน้าจอพยาบาล/แพทย์ที่เชื่อมต่อ WebSocket สด | `0`, `1`, `2`, ... | แสดงจำนวนหน้าจอจริงขณะนั้น |

### กลุ่มที่ 2: การตรวจสอบไขว้คู่ที่ 1 — ความถูกต้องและความครบถ้วนของข้อมูล (Data Parity & Completeness)
| ลำดับ | ชื่อตัวแปร (คอลัมน์) | ความหมาย | ค่าที่เป็นไปได้ / ตัวอย่าง | เกณฑ์ผ่าน (Pass Criteria) |
| :-: | :--- | :--- | :--- | :--- |
| 7 | `HN` | เลขประจำตัวผู้ป่วย (Hospital Number) | เช่น `000011430` | ตรงกับ HOSxP 100% |
| 8 | `VN` | เลขการมารับบริการล่าสุดวันนี้ (Visit Number) | เช่น `691221100001` | ตรงกับ Visit ล่าสุดใน HOSxP |
| 9 | `HOSxP-API Parity` | ผลเทียบสัญญาณชีพ 7 ค่า (SBP, DBP, RR, HR, Temp, SpO₂, GCS) + VN ระหว่าง HOSxP กับ API `/api/patients` | `MATCH`, `MISMATCH` | **`MATCH` ครบ 100% ทุกแถว** |
| 10 | `Parity Diffs` | รายละเอียดจุดที่ข้อมูลไม่ตรงกัน (ถ้ามี) | ว่าง หรือระบุฟิลด์ เช่น `sbp: HOSxP=120 ≠ API=118` | **ว่าง** (ไม่มีความต่าง) |
| 11 | `Completeness Status` | สถานะความครบถ้วนของข้อมูลที่ใช้คำนวณ NEWS | `COMPLETE`, `INCOMPLETE_PENDING_AVPU_O2`, `INCOMPLETE_MISSING_VITALS` | จำแนกตรงตามสภาพข้อมูลจริง |
| 12 | `Calculation Blocked` | ระงับการคำนวณคะแนน NEWS เมื่อขาดสัญญาณชีพหลักหรือไม่ | `TRUE`, `FALSE` | ต้องเป็น **`TRUE`** เสมอเมื่อ `INCOMPLETE_MISSING_VITALS` |

### กลุ่มที่ 3: การตรวจสอบไขว้คู่ที่ 2 — ความถูกต้องของสูตรคำนวณ (Independent NEWS Engine Verification)
| ลำดับ | ชื่อตัวแปร (คอลัมน์) | ความหมาย | ค่าที่เป็นไปได้ / ตัวอย่าง | เกณฑ์ผ่าน (Pass Criteria) |
| :-: | :--- | :--- | :--- | :--- |
| 13 | `API NEWS Score` | คะแนน NEWS จากระบบหลัก (`services.py`) | `0–20` (ถ้าถูกระงับ = `0`) | ต้องเท่ากับคอลัมน์ 14 |
| 14 | `Independent Ref Score` | คะแนน NEWS จากโมดูลคำนวณอิสระ (`independent_news_reference_check`) | `0–20` | ต้องเท่ากับคอลัมน์ 13 |
| 15 | `API Risk Level` | ระดับความเสี่ยงจากระบบหลัก | `low`, `low_medium`, `medium`, `high`, `incomplete` | ต้องตรงกับคอลัมน์ 16 |
| 16 | `Ref Risk Level` | ระดับความเสี่ยงจากโมดูลคำนวณอิสระ | `low`, `low_medium`, `medium`, `high`, `incomplete` | ต้องตรงกับคอลัมน์ 15 |
| 17 | `Engine Verification` | ผลตรวจไขว้ระหว่างระบบหลักกับสูตรอิสระ | `PASS`, `MISMATCH` | **`PASS` ครบ 100% ทุกแถว** |
| 18 | `Engine Diffs` | รายละเอียดจุดที่คะแนนหรือระดับความเสี่ยงต่างกัน | ว่าง หรือข้อความระบุความต่าง | **ว่าง** (ไม่มีความต่าง) |

### กลุ่มที่ 4: การตรวจสอบไขว้คู่ที่ 3 — การส่งแจ้งเตือนถึงหน้าจอผู้ใช้ (End-to-End Alert Delivery)
| ลำดับ | ชื่อตัวแปร (คอลัมน์) | ความหมาย | ค่าที่เป็นไปได้ / ตัวอย่าง | เกณฑ์ผ่าน (Pass Criteria) |
| :-: | :--- | :--- | :--- | :--- |
| 19 | `Expected Alert Status` | สถานะแจ้งเตือนที่ควรเกิดขึ้นตามเกณฑ์ NEWS 2012 | `TRIGGERED_SEPSIS_ALERT`, `TRIGGERED_SINGLE_PARAM_3`, `BLOCKED_INCOMPLETE`, `NO_ALERT_LOW_RISK`, `SUPPRESSED_ALREADY_TREATED` | ตรงตามเกณฑ์ NEWS 2012 |
| 20 | `UI Delivery Status` | สถานะการรับและแสดง Popup จริงบนหน้าจอพยาบาล/แพทย์ | `DELIVERED_WITHIN_10S`, `DELIVERED_SLOW_OVER_10S`, `PENDING_DISPLAY`, `DELIVERY_TIMEOUT_OVER_10S`, `NO_WS_CLIENT_ONLINE`, `BLOCKED_INCOMPLETE`, `NOT_APPLICABLE` | ไม่มี `DELIVERY_TIMEOUT_OVER_10S` (เคสแจ้งเตือนควรเป็น `DELIVERED_WITHIN_10S`) |
| 21 | `Dispatched At` | เวลาที่ Backend ตรวจพบและยิงแจ้งเตือนออก | Timestamp (เฉพาะรายที่เข้าเกณฑ์แจ้งเตือน) | มีค่าเมื่อเข้าเกณฑ์แจ้งเตือน |
| 22 | `Displayed At` | เวลาที่หน้าจอผู้ใช้ส่งใบตอบรับ `alert_displayed_to_user` | Timestamp | มีค่าเมื่อหน้าจอแสดง Popup จริง |
| 23 | `Delivery Latency (ms)` | ระยะเวลาตั้งแต่ Backend ยิงแจ้งเตือนจนถึงหน้าจอแสดงผลจริง | ตัวเลข (ms) เช่น `820` | `≤ 10,000` ms |

---

## 3. พจนานุกรมตัวแปรชุดที่ 2: Score & Clinical Cross-Check CSV

> ใช้งานในแท็บ **`🔬 ตรวจสอบไขว้ (Cross-Check)` → ส่วนที่ 1** (ทำงานแบบ **Stateless แยกส่วน 100%** ไม่กระทบข้อมูลจริง)

### ก. ตัวแปรนำเข้า (Input Columns — 13 คอลัมน์)
| คอลัมน์ | ความหมาย / รูปแบบค่าที่รองรับ | บทบาทในการคำนวณ |
| :--- | :--- | :--- |
| `case_id`, `hn` | รหัสกรณีทดสอบ และ HN | ระบุตัวตนกรณีศึกษา |
| `resp_rate`, `spo2`, `temperature`, `sbp`, `heart_rate` | สัญญาณชีพหลัก 5 ตัว (ตัวเลข; หากว่างจะถูกระงับคำนวณ) | คำนวณ `System NEWS Score` |
| `gcs`, `assessed_avpu` | GCS (`3–15`) และ AVPU (`A`, `V`, `P`, `U`) | คะแนนความรู้สึกตัว (`A=0`, `V/P/U=+3`) |
| `supplemental_oxygen` | `0` / `room_air` = 0 คะแนน, `1` / `supplemental` = +2 คะแนน | คะแนนออกซิเจนเสริม |
| `manual_news_score` | คะแนน NEWS ที่ผู้เชี่ยวชาญคำนวณอิสระ (Blinded) | **Score Cross-Check**: % Agreement, MAE, Weighted Kappa |
| `clinical_sepsis_diagnosis` | ผลวินิจฉัยแพทย์ (`1`/`sepsis` หรือ `0`/`non_sepsis`) | **Clinical Cross-Check**: Confusion Matrix, Sensitivity, Specificity, Accuracy, PPV, NPV, F1 + 95% CI |
| `note` | หมายเหตุประกอบกรณีศึกษา | แสดงในตาราง Discrepancy / FN Analysis |

### ข. ตัวแปรผลลัพธ์ที่ระบบเติมให้เมื่อ Export (Output Columns — 7 คอลัมน์)
- `Calculation Blocked` (`TRUE`/`FALSE`) — ยืนยันการระงับคำนวณเมื่อสัญญาณชีพหลักไม่ครบ
- `System NEWS Score` — คะแนน NEWS ที่ระบบ RTSAS คำนวณได้
- `System Risk Level` — ระดับความเสี่ยง (`low`, `low_medium`, `medium`, `high`, `incomplete`)
- `System Alerted` (`YES`/`NO`) — ระบบตัดสินว่าต้องแจ้งเตือนตามเกณฑ์ (`NEWS ≥ 5` หรือเกณฑ์ที่กำหนด) หรือไม่
- `Score Diff (Sys-Manual)` — ผลต่างคะแนน (`System - Manual`)
- `Score Agreement` (`AGREE`/`DISAGREE`) — ตรงกับผู้เชี่ยวชาญหรือไม่
- `Clinical Outcome (TP/FP/FN/TN)` — จำแนกเข้าช่อง Confusion Matrix

### ค. เกณฑ์แปลผลค่าสถิติในระบบ
- **Weighted Cohen's Kappa (Landis & Koch, 1977):** `0.81–1.00` Almost Perfect · `0.61–0.80` Substantial · `0.41–0.60` Moderate · `0.21–0.40` Fair · `0.00–0.20` Slight
- **95% Confidence Interval:** ใช้สูตร **Wilson Score CI** สำหรับ Accuracy, Sensitivity, Specificity, PPV, NPV
- **False Negative (FN):** ไฮไลต์สีแดงเตือนพิเศษในหน้าจอ เนื่องจากเป็นกรณีที่ผู้ป่วยมีภาวะ Sepsis จริงแต่ระบบไม่แจ้งเตือน

---

## 4. พจนานุกรมตัวแปรชุดที่ 3: Intervention Cross-Check CSV (23 ตัวแปร)

> ใช้งานในแท็บ **`🔬 ตรวจสอบไขว้ (Cross-Check)` → ส่วนที่ 2** (ดึงแบบ READ-ONLY จาก `rtsas_dashboard`)

### ก. คอลัมน์เวลาจริงที่ระบบ RTSAS บันทึกไว้ (17 คอลัมน์)
`Source (active/archived)`, `HN`, `VN`, `Arrival Date`, `Arrival Time`, `NEWS Score`, `Alert Acknowledged At`, `Doctor Confirmed`, `Countdown Started At`, `Blood Culture Time (RTSAS)`, `Lactate Time (RTSAS)`, `IV Antibiotic Time (RTSAS)`, `IV Fluid Time (RTSAS)`, `IV Fluid Detail`, `Reassessment Times (RTSAS)`, `Treatment Completed At`, `Outcome`

### ข. คอลัมน์ว่างสำหรับผู้วิจัยลงหลักฐานอ้างอิงจากเวชระเบียน (6 คอลัมน์)
| คอลัมน์ | แหล่งอ้างอิงสำหรับตรวจเทียบ |
| :--- | :--- |
| `LIS Reference Time (Manual Audit)` | เวลารับสิ่งส่งตรวจ / ผลตรวจจากระบบ **LIS** (เทียบ Blood Culture / Lactate) |
| `MAR Reference Time (Manual Audit)` | เวลาให้ยาจริงจาก **Medication Administration Record (MAR)** (เทียบ IV Antibiotic) |
| `Nursing Record Time (Manual Audit)` | เวลาบันทึกการพยาบาลจาก **Nursing Record** (เทียบ IV Fluid / Reassessment) |
| `Time Diff Min` | ผลต่างเวลาเป็นนาทีระหว่างระบบ RTSAS กับหลักฐานอ้างอิง |
| `Agreement Status (PASS/DIFF)` | สรุปผลความสอดคล้องของเวลา (`PASS` หรือ `DIFF`) |
| `Auditor Note` | หมายเหตุผู้ตรวจสอบ / สาเหตุความต่างของเวลา |

---

## 5. ขั้นตอนการตรวจและสรุปผลผ่านเกณฑ์ (Audit Checklist)

1. **ตรวจ Data Parity (100%):** เปิดไฟล์ `rtsas-realtime-crosscheck-*.csv` ตรวจสอบว่าคอลัมน์ `HOSxP-API Parity` เป็น `MATCH` ทุกแถว และ `Parity Diffs` ว่างทุกแถว
2. **ตรวจ Algorithm & Completeness Rule (100%):** ตรวจสอบว่า `Engine Verification` เป็น `PASS` ทุกแถว และทุกแถวที่ `Completeness Status = INCOMPLETE_MISSING_VITALS` มี `Calculation Blocked = TRUE`
3. **ตรวจความเร็วและระบบแจ้งเตือน (≤ 10 วินาที):** ตรวจสอบว่า `Within 10s SLA = PASS`, `Fetch Duration (ms) ≤ 10000` และเคสที่แจ้งเตือนขณะมีหน้าจอเปิดอยู่มี `UI Delivery Status = DELIVERED_WITHIN_10S`
4. **ตรวจ Score & Clinical Cross-Check:** อัปโหลดชุดข้อมูลผู้ป่วยที่ผ่านการประเมินอิสระจากผู้เชี่ยวชาญ/แพทย์ในแท็บ `🔬 ตรวจสอบไขว้` เพื่อรายงานค่า % Agreement, MAE, Weighted Kappa, Confusion Matrix พร้อม 95% CI และวิเคราะห์รายกรณี Discrepancy/FN
5. **ตรวจ Intervention Cross-Check:** ส่งออกไฟล์ `rtsas-intervention-crosscheck-*.csv` แล้วลงเวลาอ้างอิงจาก LIS, MAR และ Nursing Record เพื่อยืนยันความถูกต้องของเวลาการรักษา Sepsis 1-Hour Bundle
