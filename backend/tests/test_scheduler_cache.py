import unittest
import backend.scheduler as scheduler


class TestSchedulerCache(unittest.TestCase):
    def setUp(self):
        # Seed cache with known mock data
        scheduler.last_seen_vitals = {
            "HN001_10:00:00": True,
            "HN001_10:15:00": True,
            "HN002_09:30:00": True,
            "HN003_08:00:00": True,
        }
        scheduler._patients_cache = [
            {"hn": "HN001", "patient_name": "Patient One"},
            {"hn": "HN002", "patient_name": "Patient Two"},
            {"hn": "HN003", "patient_name": "Patient Three"},
        ]

    def test_clear_cache_with_active_treatment_preservation(self):
        # Preserve HN001 (in active sepsis treatment), purge HN002 and HN003
        stats = scheduler.clear_cache(preserve_hns=["HN001"])

        self.assertEqual(stats["cleared_patients"], 2)
        self.assertEqual(stats["retained_patients"], 1)
        self.assertEqual(stats["cleared_vitals"], 2)
        self.assertEqual(stats["retained_vitals"], 2)

        # Assert HN001 is still in cache
        cached_hns = [p["hn"] for p in scheduler._patients_cache]
        self.assertIn("HN001", cached_hns)
        self.assertNotIn("HN002", cached_hns)
        self.assertNotIn("HN003", cached_hns)

        # Assert vitals for HN001 preserved
        self.assertIn("HN001_10:00:00", scheduler.last_seen_vitals)
        self.assertIn("HN001_10:15:00", scheduler.last_seen_vitals)
        self.assertNotIn("HN002_09:30:00", scheduler.last_seen_vitals)
        self.assertNotIn("HN003_08:00:00", scheduler.last_seen_vitals)

    def test_clear_cache_all_when_no_preservation(self):
        stats = scheduler.clear_cache(preserve_hns=[])

        self.assertEqual(stats["cleared_patients"], 3)
        self.assertEqual(stats["retained_patients"], 0)
        self.assertEqual(stats["cleared_vitals"], 4)
        self.assertEqual(stats["retained_vitals"], 0)
        self.assertEqual(len(scheduler._patients_cache), 0)
        self.assertEqual(len(scheduler.last_seen_vitals), 0)

    def test_get_cache_stats(self):
        stats = scheduler.get_cache_stats()
        self.assertEqual(stats["patients_cache_count"], 3)
        self.assertEqual(stats["last_seen_vitals_count"], 4)
        self.assertIn("last_clear_date", stats)


class TestSchedulerDuplicateVisitDeduplication(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._orig_cache = list(scheduler._patients_cache)
        self._orig_seen_vitals = dict(scheduler.last_seen_vitals)
        self._orig_snapshots = dict(scheduler.last_seen_patient_snapshots)
        scheduler._patients_cache = []
        scheduler.last_seen_vitals = {"SEED_00:00:00": True}
        scheduler.last_seen_patient_snapshots = {}

    async def asyncTearDown(self):
        scheduler._patients_cache = self._orig_cache
        scheduler.last_seen_vitals = self._orig_seen_vitals
        scheduler.last_seen_patient_snapshots = self._orig_snapshots

    async def test_process_vitals_deduplicates_multi_visit_rows_for_same_hn(self):
        from unittest.mock import AsyncMock, patch

        # Simulate HOSxP returning 3 historical visits for the same HN (latest first)
        duplicate_rows = [
            {
                "hn": "000006589",
                "vn": "691210093000",
                "vstdate": "2026-12-10",
                "vsttime": "09:30:00",
                "sex": "1",
                "age": 62,
                "chief_complaint": "ไข้สูง หายใจเหนื่อย",
                "sbp": 115,
                "dbp": 70,
                "heart_rate": 105,
                "resp_rate": 24,
                "temperature": 38.8,
                "spo2": 95,
                "gcs": 15,
                "_source_table": "hosxp_er",
            },
            {
                "hn": "000006589",
                "vn": "691105141200",
                "vstdate": "2026-11-05",
                "vsttime": "14:12:00",
                "sex": "1",
                "age": 62,
                "chief_complaint": "เจ็บแน่นหน้าอกซ้ายมา 1 วัน ขอใบรับรองการรักษาเพิ่มเติม",
                "sbp": 141,
                "dbp": 85,
                "heart_rate": 80,
                "resp_rate": 16,
                "temperature": 36.2,
                "spo2": 98,
                "gcs": 15,
                "_source_table": "hosxp_er",
            },
            {
                "hn": "000006589",
                "vn": "680901081500",
                "vstdate": "2025-09-01",
                "vsttime": "08:15:00",
                "sex": "1",
                "age": 61,
                "chief_complaint": "ปวดท้อง คลื่นไส้",
                "sbp": 157,
                "dbp": 90,
                "heart_rate": 98,
                "resp_rate": 32,
                "temperature": 37.5,
                "spo2": 96,
                "gcs": 15,
                "_source_table": "hosxp_er",
            },
        ]

        mock_broadcast = AsyncMock()
        with (
            patch.object(scheduler, "fetch_vitals_from_db", AsyncMock(return_value=duplicate_rows)),
            patch("backend.treatment_service.get_all_treatment_statuses", AsyncMock(return_value={})),
            patch("backend.main.broadcast_message", mock_broadcast),
            patch("backend.log_service.record_log") as mock_log,
            patch.object(scheduler, "_save_seen_vitals"),
            patch.object(scheduler, "_save_patient_snapshots"),
        ):
            # Poll 1: Ingests ONLY the latest visit (vn=691210093000) once
            await scheduler.process_vitals()
            self.assertEqual(len(scheduler._patients_cache), 1)
            self.assertEqual(scheduler._patients_cache[0]["vn"], "691210093000")
            self.assertEqual(scheduler.last_seen_patient_snapshots["000006589"]["vn"], "691210093000")
            self.assertEqual(scheduler.last_seen_patient_snapshots["000006589"]["vitals"]["resp_rate"], 24.0)
            self.assertEqual(mock_broadcast.await_count, 1)

            # Poll 2: Same rows returned again — must NOT flicker, broadcast, or spam logs
            mock_broadcast.reset_mock()
            mock_log.reset_mock()
            await scheduler.process_vitals()
            self.assertEqual(mock_broadcast.await_count, 0)
            self.assertEqual(mock_log.call_count, 0)
            self.assertEqual(scheduler.last_seen_patient_snapshots["000006589"]["vn"], "691210093000")

    async def test_process_vitals_does_not_carry_over_previous_day_patients(self):
        from unittest.mock import AsyncMock, patch

        # Seed cache with a previous-day active patient
        scheduler._patients_cache = [
            {
                "hn": "000006589",
                "vn": "691205141200",
                "vstdate": "2026-12-05",
                "vsttime": "14:12:00",
                "patient_name": "Yesterday Patient",
            }
        ]
        today_rows = [
            {
                "hn": "000099999",
                "vn": "691210093000",
                "vstdate": "2026-12-10",
                "vsttime": "09:30:00",
                "sex": "2",
                "age": 45,
                "chief_complaint": "ไข้",
                "sbp": 120,
                "dbp": 80,
                "heart_rate": 88,
                "resp_rate": 18,
                "temperature": 37.2,
                "spo2": 99,
                "gcs": 15,
                "_source_table": "hosxp_er",
            }
        ]

        with (
            patch.object(scheduler, "fetch_vitals_from_db", AsyncMock(return_value=today_rows)),
            patch("backend.treatment_service.get_all_treatment_statuses", AsyncMock(return_value={})),
            patch("backend.main.broadcast_message", AsyncMock()),
            patch("backend.log_service.record_log"),
            patch.object(scheduler, "_save_seen_vitals"),
            patch.object(scheduler, "_save_patient_snapshots"),
        ):
            await scheduler.process_vitals()
            cached_hns = [p["hn"] for p in scheduler._patients_cache]
            self.assertEqual(cached_hns, ["000099999"])
            self.assertNotIn("000006589", cached_hns)

    async def test_archived_previous_vn_does_not_mask_returning_patient_new_vn(self):
        from unittest.mock import AsyncMock, patch
        from backend.treatment_service import resolve_treatment_status_for_visit

        # Old archived visit VN=691207142706 for HN 000001853
        archived_old_vn = {
            "hn": "000001853",
            "vn": "691207142706",
            "treatment_completed": True,
            "sepsis_ruled_out": False,
            "is_archived": True,
        }
        statuses_map = {
            "000001853": archived_old_vn,
            "000001853::691207142706": archived_old_vn,
        }

        # Returning ER visit with NEW VN=691210121402 must NOT inherit old archived status
        self.assertIsNone(resolve_treatment_status_for_visit(statuses_map, "000001853", "691210121402"))
        # Same archived VN still resolves to archived status
        self.assertTrue(
            resolve_treatment_status_for_visit(statuses_map, "000001853", "691207142706")["is_archived"]
        )

        # Verify process_vitals broadcasts is_new_alert=True for high-risk returning visit
        new_visit_row = [
            {
                "hn": "000001853",
                "vn": "691210121402",
                "vstdate": "2026-12-10",
                "vsttime": "12:14:02",
                "sex": "2",
                "age": 30,
                "chief_complaint": "ไข้สูง",
                "sbp": 80,
                "dbp": 50,
                "heart_rate": 116,
                "resp_rate": 26,
                "temperature": 39.0,
                "spo2": 99,
                "gcs": 15,
                "_source_table": "hosxp_er",
            }
        ]
        mock_broadcast = AsyncMock()
        with (
            patch.object(scheduler, "fetch_vitals_from_db", AsyncMock(return_value=new_visit_row)),
            patch("backend.treatment_service.get_all_treatment_statuses", AsyncMock(return_value=statuses_map)),
            patch("backend.main.broadcast_message", mock_broadcast),
            patch("backend.log_service.record_log"),
            patch.object(scheduler, "_save_seen_vitals"),
            patch.object(scheduler, "_save_patient_snapshots"),
        ):
            await scheduler.process_vitals()
            self.assertEqual(mock_broadcast.await_count, 1)
            import json
            broadcast_payload = json.loads(mock_broadcast.call_args[0][0])
            self.assertEqual(broadcast_payload["hn"], "000001853")
            self.assertEqual(broadcast_payload["vn"], "691210121402")
            self.assertTrue(broadcast_payload["is_new_alert"])


if __name__ == '__main__':
    unittest.main()
