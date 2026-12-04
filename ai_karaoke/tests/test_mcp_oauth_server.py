"""Tests for standalone OAuth 2.1 Karaoke MCP Hub (mcp_server.py + mcp_app/)."""
import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import mcp_server
from core import party_db, passwords
from core.queue_manager import queue
from main import app as karaoke_app
from mcp_app import store


def _s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


class McpOAuthHubTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mcp_db = Path(self.tmp.name) / "mcp_oauth.db"
        self.party_db = Path(self.tmp.name) / "party.db"
        self.p1 = patch.object(store, "DEFAULT_DB", self.mcp_db)
        self.p2 = patch.object(party_db, "PARTY_DB_FILE", self.party_db)
        self.p1.start()
        self.p2.start()
        self.saved_queue = (list(queue.entries), queue.current, list(queue.played))
        queue.entries = [{"uid": "u1", "title": "Happy New Year", "channel": "ABBA", "singer": "Host", "owner": None}]
        queue.current = None
        queue.played = []
        self.client = TestClient(mcp_server.app)

    def tearDown(self):
        queue.entries, queue.current, queue.played = self.saved_queue
        self.p2.stop()
        self.p1.stop()
        self.tmp.cleanup()

    def test_discovery_and_401_challenge(self):
        unauth = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(unauth.status_code, 401)
        self.assertIn("resource_metadata=", unauth.headers.get("www-authenticate", ""))

        prm = self.client.get("/.well-known/oauth-protected-resource")
        self.assertEqual(prm.status_code, 200)
        self.assertTrue(prm.json()["resource"].endswith("/mcp"))

        asm = self.client.get("/.well-known/oauth-authorization-server")
        self.assertEqual(asm.status_code, 200)
        self.assertEqual(asm.json()["code_challenge_methods_supported"], ["S256"])

    def test_setup_normalizes_qr_url(self):
        resp = self.client.post("/setup", data={"target_url": "https://karaoke.tail.ts.net/remote"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(store.get_default_target(), "https://karaoke.tail.ts.net")

    def test_oauth21_hub_join_party_and_unlock_host(self):
        # Host PIN configured on the Karaoke App session
        party_db.set_pin_hash(passwords.hash_secret("1234"))

        # Dynamic Client Registration (e.g. Gemini Desktop)
        reg = self.client.post(
            "/oauth/register",
            json={"client_name": "Gemini Desktop", "redirect_uris": ["http://127.0.0.1:54321/callback"]},
        )
        self.assertEqual(reg.status_code, 201)
        client_id = reg.json()["client_id"]
        redirect_uri = "http://127.0.0.1:54321/callback"

        verifier = "test-pkce-verifier-with-enough-entropy-123456"
        challenge = _s256(verifier)

        # GET /oauth/authorize renders the 1-click consent page
        auth_page = self.client.get(
            "/oauth/authorize",
            params={
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "xyz",
            },
        )
        self.assertEqual(auth_page.status_code, 200)
        self.assertIn("Connect AI Karaoke Hub", auth_page.text)

        # 1-click authorize (no password/PIN needed)
        submit = self.client.post(
            "/oauth/authorize",
            data={
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "state": "xyz",
                "code_challenge": challenge,
                "scope": "karaoke:guest",
                "target_url": "",
                "name": "",
            },
            follow_redirects=False,
        )
        self.assertEqual(submit.status_code, 302)
        qs = parse_qs(urlparse(submit.headers["location"]).query)
        self.assertEqual(qs["state"], ["xyz"])
        code = qs["code"][0]

        tok = self.client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": verifier,
            },
        )
        self.assertEqual(tok.status_code, 200)
        access_token = tok.json()["access_token"]
        headers = {"Authorization": f"Bearer {access_token}"}

        real_async_client = httpx.AsyncClient

        def fake_async_client(*args, **kwargs):
            kwargs["transport"] = httpx.ASGITransport(app=karaoke_app)
            return real_async_client(*args, **kwargs)

        with patch("mcp_server.httpx.AsyncClient", side_effect=fake_async_client):
            # 1. Join party via QR URL with ephemeral guest name (no password)
            join_resp = self.client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "join_party", "arguments": {"session_url": "http://karaoke-app/remote", "singer_name": "Alex"}},
                },
                headers=headers,
            )
            self.assertFalse(join_resp.json()["result"]["isError"])
            joined = json.loads(join_resp.json()["result"]["content"][0]["text"])
            self.assertEqual(joined["singer"], "Alex")
            self.assertEqual(joined["session_url"], "http://karaoke-app")

            # 2. As guest, tools/list has hub tools + party tools, NOT host tools
            list_guest = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=headers)
            guest_names = {t["name"] for t in list_guest.json()["result"]["tools"]}
            self.assertIn("join_party", guest_names)
            self.assertIn("unlock_host", guest_names)
            self.assertIn("search_and_queue", guest_names)
            self.assertNotIn("change_setting", guest_names)

            # 3. Wrong Host PIN fails
            bad_pin = self.client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "unlock_host", "arguments": {"pin": "9999"}}},
                headers=headers,
            )
            self.assertTrue(bad_pin.json()["result"]["isError"])

            # 4. Valid Host PIN unlocks host tools for the current session
            ok_pin = self.client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "unlock_host", "arguments": {"pin": "1234"}}},
                headers=headers,
            )
            self.assertFalse(ok_pin.json()["result"]["isError"])

            list_host = self.client.post("/mcp", json={"jsonrpc": "2.0", "id": 5, "method": "tools/list"}, headers=headers)
            host_names = {t["name"] for t in list_host.json()["result"]["tools"]}
            self.assertIn("change_setting", host_names)
            self.assertIn("play_playlist", host_names)
