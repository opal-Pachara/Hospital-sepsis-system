import unittest

from backend.data_integrity_service import (
    SLA_FETCH_LIMIT_MS,
    build_audit_snapshot_payload,
    evaluate_row_data_integrity,
)
from backend.log_service import COMPONENT_GROUPS


class TestDataIntegrityService(unittest.TestCase):
    def _complete_row(self):
        return {
            "hn": "000012345",
            "vn": "691216100101",
            "vstdate": "2026-12-16",
            "vsttime": "10:15:00",
            "age": 62,
            "sex": "1",
            "chief_complaint": "ไข้สูง หนาวสั่น",
            "weight": 68.5,
            "height": 170,
            "sbp": 118,
            "dbp": 76,
            "resp_rate": 18,
            "heart_rate": 84,
            "temperature": 37.4,
            "spo2": 98,
            "gcs": 15,
            "supplemental_oxygen": 0,
        }

    def test_complete_row_no_anomalies_and_within_10s_sla(self):
        row = self._complete_row()
        rec = evaluate_row_data_integrity(
            row=row,
            fetched_at="2026-12-16 10:15:05.120",
            fetch_duration_ms=42.5,
            connection_status="CONNECTED",
        )
        self.assertEqual(rec["completeness"]["completeness_status"], "COMPLETE")
        self.assertTrue(rec["completeness"]["is_complete"])
        self.assertFalse(rec["completeness"]["calculation_blocked"])
        self.assertEqual(rec["completeness"]["news_score"], 0)
        self.assertTrue(rec["fetch_metadata"]["within_10s_sla"])
        self.assertFalse(rec["has_anomaly"])
        self.assertEqual(rec["anomalies"], [])
        self.assertEqual(rec["pulled_data"]["sbp"], 118.0)
        self.assertEqual(rec["pulled_data"]["avpu"], "A")
        self.assertFalse(rec["pulled_data"]["supplemental_oxygen"])

    def test_missing_core_vitals_blocks_calculation_strictly(self):
        row = self._complete_row()
        row["spo2"] = None
        row["resp_rate"] = None

        rec = evaluate_row_data_integrity(
            row=row,
            fetch_duration_ms=35.0,
        )
        self.assertEqual(rec["completeness"]["completeness_status"], "INCOMPLETE_MISSING_VITALS")
        self.assertFalse(rec["completeness"]["is_complete"])
        self.assertTrue(rec["completeness"]["calculation_blocked"])
        self.assertEqual(rec["completeness"]["news_score"], 0)
        self.assertEqual(rec["completeness"]["risk_level"], "incomplete")
        self.assertIn("MISSING_CORE_VITALS", rec["anomalies"])
        self.assertTrue(rec["has_anomaly"])

    def test_pending_avpu_or_o2_detected_accurately(self):
        row = self._complete_row()
        row["gcs"] = 13  # GCS < 15 without nurse AVPU assessment
        row["supplemental_oxygen"] = None

        rec = evaluate_row_data_integrity(
            row=row,
            fetch_duration_ms=28.0,
        )
        self.assertEqual(rec["completeness"]["completeness_status"], "INCOMPLETE_PENDING_AVPU_O2")
        self.assertFalse(rec["completeness"]["is_complete"])
        self.assertTrue(rec["completeness"]["calculation_blocked"])
        self.assertIn("PENDING_AVPU_O2", rec["anomalies"])

    def test_missing_admission_info_flagged(self):
        row = self._complete_row()
        row["age"] = None
        row["chief_complaint"] = ""

        rec = evaluate_row_data_integrity(
            row=row,
            fetch_duration_ms=20.0,
        )
        self.assertEqual(rec["completeness"]["completeness_status"], "COMPLETE")
        self.assertIn("MISSING_ADMISSION_INFO", rec["anomalies"])
        self.assertEqual(rec["completeness"]["missing_admission_fields"], ["age", "chief_complaint"])

    def test_out_of_range_vital_flagged_without_mutating_raw_source_value(self):
        row = self._complete_row()
        row["spo2"] = 105  # physiologically impossible (> 100%)
        row["temperature"] = 47.2  # > 45°C

        rec = evaluate_row_data_integrity(
            row=row,
            fetch_duration_ms=25.0,
        )
        self.assertIn("OUT_OF_RANGE_VITAL", rec["anomalies"])
        # Raw values from HOSxP MUST be preserved 100% faithfully without clipping/mutation
        self.assertEqual(rec["pulled_data"]["spo2"], 105.0)
        self.assertEqual(rec["pulled_data"]["temperature"], 47.2)
        self.assertEqual(row["spo2"], 105)
        self.assertEqual(row["temperature"], 47.2)

    def test_slow_fetch_threshold_is_strictly_10_seconds(self):
        self.assertEqual(SLA_FETCH_LIMIT_MS, 10_000.0)
        row = self._complete_row()

        at_limit = evaluate_row_data_integrity(row=row, fetch_duration_ms=10_000.0)
        self.assertTrue(at_limit["fetch_metadata"]["within_10s_sla"])
        self.assertNotIn("SLOW_FETCH_OVER_10S", at_limit["anomalies"])

        over_limit = evaluate_row_data_integrity(row=row, fetch_duration_ms=10_000.1)
        self.assertFalse(over_limit["fetch_metadata"]["within_10s_sla"])
        self.assertIn("SLOW_FETCH_OVER_10S", over_limit["anomalies"])

    def test_build_audit_snapshot_deduplicates_hn_and_aggregates_counts(self):
        row_ok = self._complete_row()
        row_dup = dict(row_ok, vn="691216090000")  # duplicate HN should be skipped
        row_missing = self._complete_row()
        row_missing["hn"] = "000099999"
        row_missing["vn"] = "691216100202"
        row_missing["sbp"] = None

        snapshot = build_audit_snapshot_payload(
            rows=[row_ok, row_dup, row_missing],
            treatment_statuses={},
            fetched_at="2026-12-16 10:20:00.000",
            fetch_duration_ms=55.5,
            connection_status="CONNECTED",
        )
        self.assertEqual(snapshot["summary"]["total_patients"], 2)
        self.assertEqual(snapshot["summary"]["complete_count"], 1)
        self.assertEqual(snapshot["summary"]["incomplete_missing_vitals_count"], 1)
        self.assertEqual(snapshot["summary"]["calculation_blocked_count"], 1)
        self.assertEqual(snapshot["summary"]["anomaly_count"], 1)
        self.assertTrue(snapshot["within_10s_sla"])

    def test_log_service_registers_data_integrity_group(self):
        self.assertIn("DATA_INTEGRITY", COMPONENT_GROUPS)
        self.assertIn("Data_Integrity", COMPONENT_GROUPS["DATA_INTEGRITY"])
        self.assertIn("HOSxP_DB", COMPONENT_GROUPS["DATA_INTEGRITY"])


if __name__ == "__main__":
    unittest.main()
