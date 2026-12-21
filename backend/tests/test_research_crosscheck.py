import json
import unittest

from backend.research_crosscheck_service import (
    TEMPLATE_RESEARCH_CROSSCHECK_CSV,
    build_intervention_crosscheck_records,
    evaluate_research_crosscheck_csv,
)
from backend.scheduler import get_patients_cache


class TestResearchCrossCheck(unittest.TestCase):
    def test_template_csv_computes_score_and_clinical_crosscheck_metrics(self):
        cache_before = list(get_patients_cache())
        res = evaluate_research_crosscheck_csv(TEMPLATE_RESEARCH_CROSSCHECK_CSV, alert_threshold=5)

        self.assertEqual(res["total_rows"], 12)
        self.assertEqual(res["complete_rows"], 11)
        self.assertEqual(res["incomplete_blocked_rows"], 1)

        # Score Cross-Check
        sc = res["score_crosscheck"]
        self.assertEqual(sc["n_compared"], 11)
        self.assertIsNotNone(sc["percentage_agreement"])
        self.assertIsNotNone(sc["mae"])
        self.assertIsNotNone(sc["weighted_kappa_linear"])
        self.assertIsNotNone(sc["weighted_kappa_quadratic"])
        self.assertGreater(sc["weighted_kappa_quadratic"], 0.9)
        self.assertGreaterEqual(len(sc["discrepancies"]), 1)

        # Clinical Cross-Check
        cl = res["clinical_crosscheck"]
        self.assertEqual(cl["n_compared"], 11)
        cm = cl["confusion_matrix"]
        self.assertEqual(cm["tp"] + cm["fp"] + cm["fn"] + cm["tn"], 11)
        self.assertEqual(cm["fn"], 1)
        self.assertEqual(len(cl["false_negative_cases"]), 1)
        self.assertIsNotNone(cl["sensitivity"]["ci_low"])
        self.assertIsNotNone(cl["sensitivity"]["ci_high"])

        # Strict isolation check
        self.assertEqual(list(get_patients_cache()), cache_before)

    def test_exact_confusion_matrix_values_match_clinical_example(self):
        # Build synthetic 100-row CSV matching TP=36, FP=6, FN=4, TN=54 -> Acc=90%, Sens=90%, Spec=90%, F1=87.8%
        header = "case_id,hn,resp_rate,spo2,temperature,sbp,heart_rate,gcs,assessed_avpu,supplemental_oxygen,manual_news_score,clinical_sepsis_diagnosis\n"
        # High NEWS row (NEWS=19 >= 5 -> Alerted)
        high_vitals = "26,90,39.2,88,132,14,V,1,19"
        # Low NEWS row (NEWS=0 < 5 -> Not Alerted)
        low_vitals = "18,98,37.0,120,78,15,A,0,0"

        lines = [header]
        idx = 1
        for _ in range(36):
            lines.append(f"TP-{idx},HN{idx},{high_vitals},1\n")
            idx += 1
        for _ in range(6):
            lines.append(f"FP-{idx},HN{idx},{high_vitals},0\n")
            idx += 1
        for _ in range(4):
            lines.append(f"FN-{idx},HN{idx},{low_vitals},1\n")
            idx += 1
        for _ in range(54):
            lines.append(f"TN-{idx},HN{idx},{low_vitals},0\n")
            idx += 1

        res = evaluate_research_crosscheck_csv("".join(lines), alert_threshold=5)
        sc = res["score_crosscheck"]
        cl = res["clinical_crosscheck"]

        self.assertEqual(sc["percentage_agreement"], 100.0)
        self.assertEqual(sc["mae"], 0.0)
        self.assertEqual(sc["weighted_kappa_quadratic"], 1.0)

        self.assertEqual(cl["confusion_matrix"], {"tp": 36, "fp": 6, "fn": 4, "tn": 54})
        self.assertEqual(cl["accuracy"]["value"], 90.0)
        self.assertEqual(cl["sensitivity"]["value"], 90.0)
        self.assertEqual(cl["specificity"]["value"], 90.0)
        self.assertEqual(cl["f1_score"], 87.8)

    def test_build_intervention_crosscheck_extracts_bundle_timestamps(self):
        checklist = [
            {"id": "blood_culture", "title": "เจาะเลือดเพาะเชื้อ (Hemoculture)", "completedAt": "10:05:00"},
            {"id": "lactate", "title": "ตรวจ Lactate", "completedAt": "10:12:00"},
            {"id": "antibiotic", "title": "ให้ยาปฏิชีวนะทางหลอดเลือดดำ", "completedAt": "10:30:00"},
            {"id": "iv_fluid", "title": "ให้สารน้ำทางหลอดเลือดดำ", "completedAt": "10:35:00", "inputValue": "NSS 1000 ml"},
        ]
        sched = {"rounds": [{"round": 1, "completedAt": "11:00:00"}]}
        records = build_intervention_crosscheck_records(
            active_statuses=[
                {
                    "hn": "000011430",
                    "vn": "691221100001",
                    "acknowledged_at": "2026-12-21T10:01:00",
                    "doctor_confirmed": True,
                    "countdown_started_at": "2026-12-21T10:02:00",
                    "checklist_json": json.dumps(checklist, ensure_ascii=False),
                    "assessment_schedule_json": json.dumps(sched),
                }
            ],
            archived_rows=[],
        )
        self.assertEqual(len(records), 1)
        r = records[0]
        self.assertEqual(r["blood_culture_at"], "10:05:00")
        self.assertEqual(r["lactate_at"], "10:12:00")
        self.assertEqual(r["antibiotic_at"], "10:30:00")
        self.assertEqual(r["iv_fluid_at"], "10:35:00")
        self.assertEqual(r["iv_fluid_detail"], "NSS 1000 ml")
        self.assertIn("R1: 11:00:00", r["reassessment_times"])


if __name__ == "__main__":
    unittest.main()
