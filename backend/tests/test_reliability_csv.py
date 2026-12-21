import unittest

from backend.reliability_service import (
    TEMPLATE_RELIABILITY_CSV,
    parse_reliability_csv,
    evaluate_reliability_csv,
)
import backend.scheduler as scheduler


class TestReliabilityCsvEvaluation(unittest.TestCase):
    def test_template_csv_matches_all_10_expected_scores_and_alert_statuses(self):
        out = evaluate_reliability_csv(
            TEMPLATE_RELIABILITY_CSV,
            hosxp_fetch_benchmark={"status": "connected", "fetch_duration_ms": 22.5, "row_count": 45},
        )
        s = out["summary"]
        self.assertEqual(s["total_cases"], 10)
        self.assertEqual(s["score_checked"], 10)
        self.assertEqual(s["score_matched"], 10)
        self.assertEqual(s["score_match_rate"], 100.0)
        self.assertEqual(s["status_checked"], 10)
        self.assertEqual(s["status_matched"], 10)
        self.assertEqual(s["status_match_rate"], 100.0)
        self.assertTrue(s["within_10s_sla"])
        self.assertEqual(s["sla_verdict"], "PASS")
        self.assertGreaterEqual(s["combined_fetch_plus_calc_ms"], 22.5)
        self.assertLess(s["combined_fetch_plus_calc_ms"], 10000.0)

    def test_test_retest_reliability_produces_100_percent_identical_outputs(self):
        run1 = evaluate_reliability_csv(TEMPLATE_RELIABILITY_CSV)
        run2 = evaluate_reliability_csv(TEMPLATE_RELIABILITY_CSV)

        self.assertNotEqual(run1["run_id"], run2["run_id"])
        self.assertEqual(len(run1["results"]), len(run2["results"]))

        for r1, r2 in zip(run1["results"], run2["results"]):
            self.assertEqual(r1["case_id"], r2["case_id"])
            self.assertEqual(r1["calculated_news_score"], r2["calculated_news_score"])
            self.assertEqual(r1["risk_level"], r2["risk_level"])
            self.assertEqual(r1["alert_status"], r2["alert_status"])
            for field in ("score_rr", "score_spo2", "score_o2", "score_temp", "score_sbp", "score_hr", "score_avpu"):
                self.assertEqual(r1[field], r2[field])

    def test_hosxp_alias_columns_and_sla_fail_threshold(self):
        hosxp_csv = "\ufeffhn,rr,o2sat,has_oxygen_ventilator,temperature,bps,bpd,pulse,gcs\n000099999,26,91,Y,38.8,88,55,118,15\n"
        parsed = parse_reliability_csv(hosxp_csv)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["resp_rate"], 26.0)
        self.assertEqual(parsed[0]["spo2"], 91.0)
        self.assertEqual(parsed[0]["supplemental_oxygen"], 1)
        self.assertEqual(parsed[0]["sbp"], 88.0)
        self.assertEqual(parsed[0]["heart_rate"], 118.0)

        # Simulate > 10s latency -> FAIL verdict
        slow_out = evaluate_reliability_csv(
            hosxp_csv,
            hosxp_fetch_benchmark={"status": "connected", "fetch_duration_ms": 10500.0, "row_count": 50},
        )
        self.assertFalse(slow_out["summary"]["within_10s_sla"])
        self.assertEqual(slow_out["summary"]["sla_verdict"], "FAIL")
        self.assertEqual(slow_out["results"][0]["alert_status"], "TRIGGERED_SEPSIS_ALERT")

    def test_strict_isolation_does_not_touch_live_patients_cache(self):
        before_cache = list(scheduler._patients_cache)
        evaluate_reliability_csv(TEMPLATE_RELIABILITY_CSV)
        self.assertEqual(scheduler._patients_cache, before_cache)


if __name__ == "__main__":
    unittest.main()
