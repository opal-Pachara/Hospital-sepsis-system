import unittest

from backend.log_service import COMPONENT_GROUPS
from backend.monitoring_crosscheck_service import (
    independent_news_reference_check,
    record_alert_display_receipt,
    reset_crosscheck_state,
    run_realtime_crosscheck,
)
from backend.scheduler import build_patient_list
from backend.services import calculate_news_from_row


class TestMonitoringCrossCheck(unittest.TestCase):
    def setUp(self):
        reset_crosscheck_state()

    def tearDown(self):
        reset_crosscheck_state()

    def _row(self, **overrides):
        base = {
            "hn": "000050001",
            "vn": "691221100001",
            "vstdate": "2026-12-21",
            "vsttime": "10:00:00",
            "age": 60,
            "sex": "1",
            "chief_complaint": "ไข้สูง",
            "sbp": 120,
            "dbp": 80,
            "resp_rate": 18,
            "heart_rate": 80,
            "temperature": 37.0,
            "spo2": 98,
            "gcs": 15,
            "supplemental_oxygen": 0,
        }
        base.update(overrides)
        return base

    def test_independent_verifier_matches_main_news_engine_across_scenarios(self):
        scenarios = [
            self._row(),  # normal low
            self._row(resp_rate=26, spo2=90, temperature=39.2, sbp=88, heart_rate=132, gcs=14, assessed_avpu="V", supplemental_oxygen=1),  # high
            self._row(spo2=90, supplemental_oxygen=0),  # single param +3 while total < 5
            self._row(resp_rate=None),  # missing core vital -> blocked
            self._row(gcs=13, supplemental_oxygen=None),  # pending AVPU/O2
        ]
        for row in scenarios:
            main_res = calculate_news_from_row(row)
            ref = independent_news_reference_check(row)
            self.assertEqual(ref["totalScore"], main_res.totalScore)
            self.assertEqual(ref["riskLevel"], main_res.riskLevel)
            self.assertEqual(ref["isComplete"], main_res.isComplete)
            self.assertEqual(ref["hasSingleParameterAlert"], main_res.hasSingleParameterAlert)

    def test_realtime_crosscheck_100_percent_match_and_parity_mismatch_detection(self):
        r1 = self._row(hn="000050001")
        r2 = self._row(hn="000050002", resp_rate=None)
        built = build_patient_list([r1, r2])

        state_ok = run_realtime_crosscheck(
            raw_rows=[r1, r2],
            built_patients=built,
            treatment_statuses={},
            fetch_meta={"fetch_duration_ms": 35.0},
            active_ws_clients=1,
            record_anomalies=False,
        )
        self.assertEqual(state_ok["overall_status"], "HEALTHY")
        self.assertEqual(state_ok["summary"]["data_parity_pct"], 100.0)
        self.assertEqual(state_ok["summary"]["engine_accuracy_pct"], 100.0)
        self.assertEqual(state_ok["summary"]["blocked_missing_vitals_count"], 1)

        # Tamper API cache SBP to prove Data Parity Mismatch detection
        built_tampered = [dict(p) for p in built]
        built_tampered[0]["sbp"] = 999.0
        state_bad = run_realtime_crosscheck(
            raw_rows=[r1, r2],
            built_patients=built_tampered,
            treatment_statuses={},
            fetch_meta={"fetch_duration_ms": 35.0},
            active_ws_clients=1,
            record_anomalies=False,
        )
        self.assertEqual(state_bad["overall_status"], "MISMATCH")
        self.assertEqual(state_bad["summary"]["parity_mismatch_count"], 1)
        self.assertEqual(state_bad["patient_checks"][0]["parity_status"], "MISMATCH")

    def test_alert_delivery_reconciliation_within_10s_and_timeout_and_no_ws_client(self):
        high_row = self._row(
            hn="000050009",
            vn="691221100009",
            resp_rate=26,
            spo2=90,
            temperature=39.2,
            sbp=88,
            heart_rate=132,
            gcs=15,
            supplemental_oxygen=1,
        )
        built = build_patient_list([high_row])

        # 1. No WS client online -> NO_WS_CLIENT_ONLINE (not treated as delivery timeout)
        st_no_ws = run_realtime_crosscheck(
            raw_rows=[high_row],
            built_patients=built,
            treatment_statuses={},
            fetch_meta={"fetch_duration_ms": 30.0},
            active_ws_clients=0,
            record_anomalies=False,
            now_mono=100.0,
        )
        self.assertEqual(st_no_ws["patient_checks"][0]["delivery_status"], "NO_WS_CLIENT_ONLINE")
        self.assertEqual(st_no_ws["overall_status"], "HEALTHY")

        # 2. Client online and > 10s elapsed without receipt -> DELIVERY_TIMEOUT_OVER_10S
        st_timeout = run_realtime_crosscheck(
            raw_rows=[high_row],
            built_patients=built,
            treatment_statuses={},
            fetch_meta={"fetch_duration_ms": 30.0},
            active_ws_clients=2,
            record_anomalies=False,
            now_mono=112.5,
        )
        self.assertEqual(st_timeout["patient_checks"][0]["delivery_status"], "DELIVERY_TIMEOUT_OVER_10S")
        self.assertEqual(st_timeout["overall_status"], "WARNING")

        # 3. Reset and simulate receipt arriving within 1.2s -> DELIVERED_WITHIN_10S
        reset_crosscheck_state()
        run_realtime_crosscheck(
            raw_rows=[high_row],
            built_patients=built,
            treatment_statuses={},
            fetch_meta={"fetch_duration_ms": 30.0},
            active_ws_clients=2,
            record_anomalies=False,
            now_mono=200.0,
        )
        record_alert_display_receipt(
            {
                "event": "alert_displayed_to_user",
                "alert_type": "sepsis_alert",
                "alert_status": "TRIGGERED_SEPSIS_ALERT",
                "hn": "000050009",
                "vn": "691221100009",
                "news_score": 16,
            },
            received_mono=201.2,
        )
        st_delivered = run_realtime_crosscheck(
            raw_rows=[high_row],
            built_patients=built,
            treatment_statuses={},
            fetch_meta={"fetch_duration_ms": 30.0},
            active_ws_clients=2,
            record_anomalies=False,
            now_mono=202.0,
        )
        self.assertEqual(st_delivered["patient_checks"][0]["delivery_status"], "DELIVERED_WITHIN_10S")
        self.assertEqual(st_delivered["patient_checks"][0]["delivery_latency_ms"], 1200.0)
        self.assertEqual(st_delivered["overall_status"], "HEALTHY")

    def test_log_service_has_cross_check_group(self):
        self.assertIn("CROSS_CHECK", COMPONENT_GROUPS)
        self.assertIn("Cross_Check", COMPONENT_GROUPS["CROSS_CHECK"])
        self.assertIn("Alert_UI", COMPONENT_GROUPS["CROSS_CHECK"])


if __name__ == "__main__":
    unittest.main()
