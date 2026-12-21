import json
import unittest
from datetime import datetime, timezone

from backend.config import settings
from backend.services import calculate_news_from_row, build_research_evaluation_audit
from backend.treatment_service import merge_checklist_json, merge_timeline_json


class TestReqCompliance(unittest.TestCase):
    # ── REQ-01: 8-Hour Shift JWT Expiry ──────────────────────────────────────
    def test_req01_jwt_expire_hours_is_8(self):
        self.assertEqual(settings.JWT_EXPIRE_HOURS, 8)

    # ── REQ-02: Multi-Device Item-Level Checklist & Timeline Merge ───────────
    def test_req02_merge_checklist_json_prevents_concurrent_overwrite(self):
        base_phases = [
            {
                "phase": "sepsis_bundle",
                "isCompleted": False,
                "items": [
                    {"id": "hemoculture_1", "status": "pending", "inputValue": None},
                    {"id": "iv_fluid", "status": "pending", "inputValue": None},
                ],
            }
        ]
        # Device A completes hemoculture_1
        device_a = json.loads(json.dumps(base_phases))
        device_a[0]["items"][0]["status"] = "completed"
        device_a[0]["items"][0]["inputValue"] = "แขนขวา"

        # Device B (stale snapshot) completes iv_fluid while hemoculture_1 is still pending locally
        device_b = json.loads(json.dumps(base_phases))
        device_b[0]["items"][1]["status"] = "completed"
        device_b[0]["items"][1]["inputValue"] = "NSS 1000 ml IV"

        merged_raw = merge_checklist_json(json.dumps(device_a), json.dumps(device_b))
        merged = json.loads(merged_raw)
        items = {it["id"]: it for it in merged[0]["items"]}

        self.assertEqual(items["hemoculture_1"]["status"], "completed")
        self.assertEqual(items["hemoculture_1"]["inputValue"], "แขนขวา")
        self.assertEqual(items["iv_fluid"]["status"], "completed")
        self.assertEqual(items["iv_fluid"]["inputValue"], "NSS 1000 ml IV")
        self.assertTrue(merged[0]["isCompleted"])

    def test_req02_merge_timeline_json_preserves_events_from_both_devices(self):
        dev_a = json.dumps([
            {"id": "ev1", "timestamp": "2026-12-15T10:01:00", "actionText": "✓ เจาะเลือดเพาะเชื้อ 1"},
        ])
        dev_b = json.dumps([
            {"id": "ev2", "timestamp": "2026-12-15T10:02:00", "actionText": "✓ ให้สารน้ำทางหลอดเลือดดำ"},
        ])
        merged = json.loads(merge_timeline_json(dev_a, dev_b))
        ids = [e["id"] for e in merged]
        self.assertEqual(ids, ["ev1", "ev2"])

    # ── REQ-03: 5-Element Research Audit Payload ─────────────────────────────
    def test_req03_research_evaluation_audit_all_alert_statuses(self):
        # 1. High risk (NEWS >= 5) -> TRIGGERED_SEPSIS_ALERT
        high_vitals = {
            "resp_rate": 26,
            "spo2": 92,
            "temperature": 38.8,
            "sbp": 95,
            "dbp": 60,
            "heart_rate": 115,
            "gcs": 15,
            "supplemental_oxygen": 1,
        }
        high_news = calculate_news_from_row(high_vitals)
        audit_high = build_research_evaluation_audit(
            hn="0001234",
            vn="691215142001",
            input_vitals=high_vitals,
            news_res=high_news,
            calc_completed_at="2026-12-15 14:20:05.123",
            calc_duration_ms=0.45,
        )
        self.assertEqual(audit_high["processing_timestamp"], "2026-12-15 14:20:05.123")
        self.assertEqual(audit_high["input_data"]["rr"], 26)
        self.assertEqual(audit_high["calculated_score"]["total_score"], high_news.totalScore)
        self.assertEqual(audit_high["alert_status"], "TRIGGERED_SEPSIS_ALERT")
        self.assertIn("เสี่ยงติดเชื้อในกระแสเลือด", audit_high["alert_message_expected"])

        # 2. Single param +3 with total < 5 -> TRIGGERED_SINGLE_PARAM_3
        single_vitals = {
            "resp_rate": 18,
            "spo2": 98,
            "temperature": 37.0,
            "sbp": 85,  # +3
            "dbp": 55,
            "heart_rate": 78,
            "gcs": 15,
            "supplemental_oxygen": 0,
        }
        single_news = calculate_news_from_row(single_vitals)
        audit_single = build_research_evaluation_audit(
            hn="0001235",
            vn="691215142002",
            input_vitals=single_vitals,
            news_res=single_news,
            calc_completed_at="2026-12-15 14:20:06.000",
            calc_duration_ms=0.32,
        )
        self.assertEqual(audit_single["alert_status"], "TRIGGERED_SINGLE_PARAM_3")
        self.assertIn("+3", audit_single["alert_message_expected"])

        # 3. Low risk -> NO_ALERT_LOW_RISK
        low_vitals = {
            "resp_rate": 16,
            "spo2": 99,
            "temperature": 36.8,
            "sbp": 120,
            "dbp": 80,
            "heart_rate": 72,
            "gcs": 15,
            "supplemental_oxygen": 0,
        }
        low_news = calculate_news_from_row(low_vitals)
        audit_low = build_research_evaluation_audit(
            hn="0001236",
            vn="691215142003",
            input_vitals=low_vitals,
            news_res=low_news,
            calc_completed_at="2026-12-15 14:20:07.000",
            calc_duration_ms=0.28,
        )
        self.assertEqual(audit_low["alert_status"], "NO_ALERT_LOW_RISK")

        # 4. Already treated -> SUPPRESSED_ALREADY_TREATED
        audit_suppressed = build_research_evaluation_audit(
            hn="0001234",
            vn="691215142001",
            input_vitals=high_vitals,
            news_res=high_news,
            calc_completed_at="2026-12-15 14:20:08.000",
            calc_duration_ms=0.30,
            is_finished_treatment=True,
        )
        self.assertEqual(audit_suppressed["alert_status"], "SUPPRESSED_ALREADY_TREATED")


if __name__ == "__main__":
    unittest.main()
