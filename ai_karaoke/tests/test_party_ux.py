import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from core import party_db, passwords, settings
from core.queue_manager import QueueManager
from main import app
from services import fallback


class TestPartyUxImprovements(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "party.db"
        self.queue_path = Path(self.tmp.name) / "queue.json"
        self.db_patch = patch("core.party_db.PARTY_DB_FILE", self.db_path)
        self.db_patch.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()

    def test_migration_clears_old_guests_and_keeps_pin(self):
        import sqlite3
        db = sqlite3.connect(self.db_path)
        db.executescript(party_db._SCHEMA)
        db.execute("INSERT INTO guests (name, name_key, password, created) VALUES ('OldGuest', 'oldguest', 'hash', 1.0)")
        db.execute("INSERT INTO host (key, value) VALUES ('pin', 'pinhash')")
        db.commit()
        db.close()

        self.assertEqual(party_db.count_guests(), 0)
        self.assertEqual(party_db.pin_hash(), "pinhash")

    def test_name_only_login_default_and_rejoin(self):
        with patch("core.settings.get", side_effect=lambda k, d=None: False if k == "guest_password_required" else settings.BY_KEY[k]["default"] if k in settings.BY_KEY else d):
            r1 = self.client.post("/api/auth/login", json={"name": "Alice"})
            self.assertEqual(r1.status_code, 200)
            self.assertFalse(r1.json()["guest_password_required"])
            self.assertEqual(r1.json()["guest"]["name"], "Alice")

            # Rejoining with the same name on another client works without password
            c2 = TestClient(app)
            r2 = c2.post("/api/auth/login", json={"name": "Alice"})
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.json()["guest"]["name"], "Alice")

    def test_password_required_mode_enforces_password(self):
        def fake_get(k, d=None):
            if k == "guest_password_required":
                return True
            return settings.BY_KEY[k]["default"] if k in settings.BY_KEY else d

        with patch("core.settings.get", side_effect=fake_get):
            r_short = self.client.post("/api/auth/login", json={"name": "Bob", "password": ""})
            self.assertEqual(r_short.status_code, 422)

            r_ok = self.client.post("/api/auth/login", json={"name": "Bob", "password": "secret"})
            self.assertEqual(r_ok.status_code, 200)

            c2 = TestClient(app)
            r_wrong = c2.post("/api/auth/login", json={"name": "Bob", "password": "wrong"})
            self.assertEqual(r_wrong.status_code, 401)

    def test_youtube_fallback_matches_alternative(self):
        hint = {"title": "Disney — Let It Go", "channel": "DisneyMusicVEVO", "duration": 220, "key": "disney go it let"}
        results = [
            {"id": "orig1111111", "title": "Let It Go", "channel": "Disney", "duration": 220},
            {"id": "alt22222222", "title": "Disney - Let It Go (Lyrics)", "channel": "LyricsChannel", "duration": 225},
            {"id": "bad33333333", "title": "Let It Go", "channel": "Other", "duration": 400},
        ]
        with patch("services.sources.flat_search", return_value=results), \
             patch("services.search_filter.keep", return_value=True):
            matches = fallback.youtube_matches(hint, exclude={"orig1111111"})
        self.assertEqual(matches, ["alt22222222"])

    def test_queue_retry_and_replace_endpoints(self):
        qm = QueueManager()
        entry = {
            "uid": "uid12345",
            "song_id": "dQw4w9WgXcQ",
            "title": "Failed Song",
            "channel": "Channel",
            "duration": 200,
            "singer": "Alice",
            "owner": None,
            "status": "error",
            "error": "Video unavailable",
            "thumbnail": None,
            "media": None,
            "guide": None,
            "mode": None,
            "partner": None,
        }
        qm.entries = [entry]

        with patch("routers.queue.queue", qm), \
             patch("core.queue_access.queue", qm), \
             patch("routers.queue.cache_manager.is_ready", return_value=False), \
             patch("routers.queue.worker.submit", new=AsyncMock()) as submit_mock, \
             patch("core.queue_manager.QueueManager._changed", new=AsyncMock()):
            r_retry = self.client.post("/api/queue/uid12345/retry")
            self.assertEqual(r_retry.status_code, 200)
            self.assertEqual(qm.entries[0]["status"], "waiting")
            self.assertIsNone(qm.entries[0]["error"])
            submit_mock.assert_awaited()

            r_rep = self.client.post("/api/queue/uid12345/replace", json={
                "song_id": "9bZkp7q19f0",
                "title": "Working Alt",
                "channel": "AltChannel",
                "duration": 205,
                "mirrors": [],
            })
            self.assertEqual(r_rep.status_code, 200)
            self.assertEqual(qm.entries[0]["song_id"], "9bZkp7q19f0")
            self.assertEqual(qm.entries[0]["title"], "Working Alt")
            self.assertEqual(qm.entries[0]["status"], "waiting")

    def test_show_host_copilot_setting_defaults_off(self):
        spec = settings.BY_KEY["show_host_copilot"]
        self.assertFalse(spec["default"])
        self.assertTrue(spec["client"])


if __name__ == "__main__":
    unittest.main()
