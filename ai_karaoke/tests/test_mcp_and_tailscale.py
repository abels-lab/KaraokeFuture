"""Tests for MCP Streamable HTTP server, Bearer token auth, and Tailscale sidecar discovery."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from core import party_db
from core.queue_manager import queue
from main import app
from services import tailscale


class McpAndAuthTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_db = party_db.PARTY_DB_FILE
        self.db_path = Path(self.tmp.name) / "party.db"
        self.db_patch = patch.object(party_db, "PARTY_DB_FILE", self.db_path)
        self.db_patch.start()
        self.saved_queue = (list(queue.entries), queue.current, list(queue.played))
        queue.entries = [{"uid": "u1", "title": "Happy New Year", "channel": "ABBA", "singer": "Host", "owner": None}]
        queue.current = None
        queue.played = []
        self.client = TestClient(app)

    def tearDown(self):
        queue.entries, queue.current, queue.played = self.saved_queue
        self.db_patch.stop()
        self.tmp.cleanup()

    def test_token_requires_auth_from_remote(self):
        resp = self.client.post("/api/auth/token", headers={"X-Forwarded-For": "203.0.113.10"})
        self.assertEqual(resp.status_code, 401)

    def test_guest_bearer_token_and_mcp_permissions(self):
        guest_id = party_db.add_guest("Alice", "hashed")
        token = party_db.new_session(guest_id, admin=False)
        headers = {"Authorization": f"Bearer {token}", "X-Forwarded-For": "203.0.113.10"}

        init_resp = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}, headers=headers)
        self.assertEqual(init_resp.status_code, 200)
        self.assertIn("guest 'Alice'", init_resp.json()["result"]["instructions"])

        notif_resp = self.client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=headers)
        self.assertEqual(notif_resp.status_code, 202)

        list_resp = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=headers)
        self.assertEqual(list_resp.status_code, 200)
        tools = {t["name"]: t for t in list_resp.json()["result"]["tools"]}
        self.assertIn("search_and_queue", tools)
        self.assertNotIn("change_setting", tools)
        self.assertEqual(tools["search_and_queue"]["inputSchema"]["type"], "object")

        # Guest cannot call host-only tool
        forbidden = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                  "params": {"name": "change_setting", "arguments": {"key": "theme", "value": "rock"}}},
            headers=headers,
        )
        self.assertTrue(forbidden.json()["result"]["isError"])

    def test_host_bearer_token_sees_host_tools(self):
        host_token = party_db.new_session(None, admin=True)
        headers = {"Authorization": f"Bearer {host_token}", "X-Forwarded-For": "203.0.113.10"}

        list_resp = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=headers)
        names = {t["name"] for t in list_resp.json()["result"]["tools"]}
        self.assertIn("change_setting", names)
        self.assertIn("play_playlist", names)
        self.assertIn("search_and_queue", names)

    def test_unauthenticated_remote_can_read_but_not_queue(self):
        headers = {"X-Forwarded-For": "203.0.113.10"}
        status_resp = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_party_status", "arguments": {}}},
            headers=headers,
        )
        self.assertFalse(status_resp.json()["result"]["isError"])
        data = json.loads(status_resp.json()["result"]["content"][0]["text"])
        self.assertEqual(data["queue_count"], 1)

        queue_resp = self.client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                  "params": {"name": "search_and_queue", "arguments": {"query": "ABBA Happy New Year"}}},
            headers=headers,
        )
        self.assertTrue(queue_resp.json()["result"]["isError"])
        self.assertIn("Authentication required", queue_resp.json()["result"]["content"][0]["text"])

    def test_query_token_and_get_mcp_behavior(self):
        guest_id = party_db.add_guest("Bob", "hashed")
        token = party_db.new_session(guest_id, admin=False)

        info_resp = self.client.get(f"/mcp?token={token}", headers={"X-Forwarded-For": "203.0.113.10"})
        self.assertEqual(info_resp.status_code, 200)
        self.assertIn("guest 'Bob'", info_resp.json()["role"])

        sse_resp = self.client.get("/mcp", headers={"Accept": "text/event-stream"})
        self.assertEqual(sse_resp.status_code, 405)

        with patch("routers.mcp.tailscale.funnel_url", return_value="https://karaoke.tail.ts.net"):
            disc = self.client.get("/api/mcp/info", headers={"Authorization": f"Bearer {token}", "X-Forwarded-For": "203.0.113.10"})
            self.assertEqual(disc.status_code, 200)
            self.assertEqual(disc.json()["mcp_url"], "https://karaoke.tail.ts.net/mcp")
            self.assertEqual(disc.json()["guest"], "Bob")


class TailscaleSidecarTestCase(unittest.TestCase):
    def setUp(self):
        tailscale._cache = (0.0, 0, None)

    def test_public_url_env_override(self):
        with patch.dict(os.environ, {"KARAOKE_PUBLIC_URL": "https://karaoke.example.ts.net/"}):
            self.assertEqual(tailscale.funnel_url(8010), "https://karaoke.example.ts.net")

    def test_sidecar_fallback_discovery(self):
        sidecar_json = {
            "AllowFunnel": {"karaoke.tail.ts.net:443": True},
            "Web": {
                "karaoke.tail.ts.net:443": {
                    "Handlers": {"/": {"Proxy": "http://host.docker.internal:8010"}}
                }
            },
        }
        with patch.dict(os.environ, {"KARAOKE_PUBLIC_URL": ""}), \
             patch("services.tailscale._status", return_value={}), \
             patch("services.tailscale._sidecar_status", return_value=sidecar_json):
            self.assertEqual(tailscale.funnel_url(8010), "https://karaoke.tail.ts.net")

    def test_api_info_uses_forwarded_ts_net_host(self):
        client = TestClient(app)
        with patch("routers.api.tailscale.funnel_url", return_value=None):
            resp = client.get("/api/info", headers={"X-Forwarded-Host": "karaoke.tailee0e8f.ts.net"})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["remote_url"], "https://karaoke.tailee0e8f.ts.net/remote")
            self.assertTrue(resp.json()["qr"].startswith("data:image/svg+xml"))
