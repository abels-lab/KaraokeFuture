"""SQLite-backed OAuth 2.1 store for the standalone Karaoke MCP server.

Persists dynamically registered clients, short-lived PKCE authorization codes,
issued OAuth access/refresh tokens (mapped to a target Karaoke App URL and
Karaoke session token), and the default target session URL.
"""
import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path

DEFAULT_DB = Path(os.getenv("MCP_DB_FILE", Path(__file__).resolve().parent.parent / "data" / "mcp_oauth.db"))
CODE_TTL_SEC = 300
ACCESS_TTL_SEC = 24 * 3600
REFRESH_TTL_SEC = 30 * 24 * 3600

_lock = threading.Lock()
_SCHEMA = """
CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS clients (client_id TEXT PRIMARY KEY, client_secret TEXT,
    redirect_uris TEXT NOT NULL, client_name TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS auth_codes (code_hash TEXT PRIMARY KEY, client_id TEXT NOT NULL,
    redirect_uri TEXT NOT NULL, code_challenge TEXT NOT NULL, scope TEXT NOT NULL,
    target_url TEXT NOT NULL, karaoke_token TEXT NOT NULL, role TEXT NOT NULL,
    created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tokens (token_hash TEXT PRIMARY KEY, kind TEXT NOT NULL,
    client_id TEXT NOT NULL, scope TEXT NOT NULL, target_url TEXT NOT NULL,
    karaoke_token TEXT NOT NULL, role TEXT NOT NULL, pair_hash TEXT,
    created REAL NOT NULL, expires_at REAL NOT NULL);
"""


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _db_path() -> Path:
    DEFAULT_DB.parent.mkdir(parents=True, exist_ok=True)
    return DEFAULT_DB


def _run(sql: str, args: tuple = ()) -> list[sqlite3.Row]:
    with _lock:
        db = sqlite3.connect(_db_path())
        try:
            db.row_factory = sqlite3.Row
            db.executescript(_SCHEMA)
            rows = db.execute(sql, args).fetchall()
            db.commit()
            return rows
        finally:
            db.close()


def get_default_target() -> str:
    rows = _run("SELECT value FROM config WHERE key = 'target_url'")
    if rows:
        return rows[0]["value"]
    return os.getenv("KARAOKE_APP_URL", "http://127.0.0.1:8000").rstrip("/")


def set_default_target(url: str) -> str:
    clean = url.strip().rstrip("/")
    _run("INSERT OR REPLACE INTO config (key, value) VALUES ('target_url', ?)", (clean,))
    return clean


def register_client(redirect_uris: list[str], client_name: str = "MCP Client",
                    confidential: bool = False) -> dict:
    client_id = f"karaoke_mcp_{secrets.token_urlsafe(12)}"
    client_secret = secrets.token_urlsafe(24) if confidential else None
    _run(
        "INSERT INTO clients (client_id, client_secret, redirect_uris, client_name, created) VALUES (?, ?, ?, ?, ?)",
        (client_id, _digest(client_secret) if client_secret else None, json.dumps(redirect_uris), client_name, time.time()),
    )
    out = {"client_id": client_id, "redirect_uris": redirect_uris, "client_name": client_name}
    if client_secret:
        out["client_secret"] = client_secret
    return out


def get_client(client_id: str) -> dict | None:
    rows = _run("SELECT * FROM clients WHERE client_id = ?", (client_id,))
    if not rows:
        return None
    row = dict(rows[0])
    row["redirect_uris"] = json.loads(row["redirect_uris"])
    return row


def is_localhost_redirect(uri: str) -> bool:
    return uri.startswith(("http://127.0.0.1:", "http://localhost:", "http://127.0.0.1/", "http://localhost/"))


def valid_redirect(client_id: str, redirect_uri: str) -> bool:
    client = get_client(client_id)
    if client:
        return redirect_uri in client["redirect_uris"]
    return is_localhost_redirect(redirect_uri)


def create_auth_code(client_id: str, redirect_uri: str, code_challenge: str, scope: str,
                     target_url: str, karaoke_token: str, role: str) -> str:
    code = secrets.token_urlsafe(32)
    _run(
        "INSERT INTO auth_codes (code_hash, client_id, redirect_uri, code_challenge, scope, "
        "target_url, karaoke_token, role, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (_digest(code), client_id, redirect_uri, code_challenge, scope,
         target_url.rstrip("/"), karaoke_token, role, time.time()),
    )
    return code


def consume_auth_code(code: str) -> dict | None:
    h = _digest(code)
    rows = _run("SELECT * FROM auth_codes WHERE code_hash = ?", (h,))
    _run("DELETE FROM auth_codes WHERE code_hash = ?", (h,))
    if not rows:
        return None
    row = dict(rows[0])
    if time.time() - row["created"] > CODE_TTL_SEC:
        return None
    return row


def issue_token_pair(client_id: str, scope: str, target_url: str, karaoke_token: str, role: str) -> dict:
    now = time.time()
    access = secrets.token_urlsafe(32)
    refresh = secrets.token_urlsafe(32)
    ah, rh = _digest(access), _digest(refresh)
    _run(
        "INSERT INTO tokens (token_hash, kind, client_id, scope, target_url, karaoke_token, role, pair_hash, created, expires_at) "
        "VALUES (?, 'access', ?, ?, ?, ?, ?, ?, ?, ?)",
        (ah, client_id, scope, target_url.rstrip("/"), karaoke_token, role, rh, now, now + ACCESS_TTL_SEC),
    )
    _run(
        "INSERT INTO tokens (token_hash, kind, client_id, scope, target_url, karaoke_token, role, pair_hash, created, expires_at) "
        "VALUES (?, 'refresh', ?, ?, ?, ?, ?, ?, ?, ?)",
        (rh, client_id, scope, target_url.rstrip("/"), karaoke_token, role, ah, now, now + REFRESH_TTL_SEC),
    )
    return {
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "Bearer",
        "expires_in": ACCESS_TTL_SEC,
        "scope": scope,
    }


def lookup_access_token(token: str | None) -> dict | None:
    if not token:
        return None
    rows = _run("SELECT * FROM tokens WHERE token_hash = ? AND kind = 'access'", (_digest(token),))
    if not rows:
        return None
    row = dict(rows[0])
    return row if time.time() <= row["expires_at"] else None


def update_token_session(access_token: str, *, target_url: str, karaoke_token: str, role: str) -> None:
    """Update both the access token and its paired refresh token with a new party session or role."""
    ah = _digest(access_token)
    rows = _run("SELECT pair_hash FROM tokens WHERE token_hash = ?", (ah,))
    pair = rows[0]["pair_hash"] if rows else None
    hashes = (ah, pair) if pair else (ah, ah)
    _run(
        "UPDATE tokens SET target_url = ?, karaoke_token = ?, role = ? WHERE token_hash IN (?, ?)",
        (target_url.rstrip("/"), karaoke_token, role, hashes[0], hashes[1]),
    )


def rotate_refresh_token(refresh_token: str, client_id: str) -> dict | None:
    rh = _digest(refresh_token)
    rows = _run("SELECT * FROM tokens WHERE token_hash = ? AND kind = 'refresh'", (rh,))
    if not rows:
        return None
    row = dict(rows[0])
    if time.time() > row["expires_at"] or (client_id and row["client_id"] != client_id):
        return None
    _run("DELETE FROM tokens WHERE token_hash IN (?, ?)", (rh, row["pair_hash"]))
    return issue_token_pair(row["client_id"], row["scope"], row["target_url"], row["karaoke_token"], row["role"])
