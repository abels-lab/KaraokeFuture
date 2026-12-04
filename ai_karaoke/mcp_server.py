"""Standalone Karaoke MCP Hub with OAuth 2.1 (PKCE + Dynamic Client Registration).

Runs separately from main.py (default port 8020) as a general karaoke remote-control hub:
1. Formally satisfies OAuth 2.1 (PKCE S256 + DCR) for Gemini Desktop, Claude, ChatGPT, etc.,
   with a 1-click consent screen (no permanent account or password needed).
2. Provides `join_party(session_url, singer_name)` so users can paste a party QR/link in chat
   and get an ephemeral guest session on that Karaoke App.
3. Provides `unlock_host(pin, session_url?)` so the host can unlock host-only commands for
   the current session using the session's Host PIN.
4. Proxies all karaoke commands (`search_songs`, `search_and_queue`, `queue_action`, etc.)
   to the active Karaoke App's `/mcp` endpoint.

Run:
    python mcp_server.py
"""
import base64
import hashlib
import json
import logging
import os
import re
from typing import Any
from urllib.parse import urlencode

import httpx
import uvicorn
from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from mcp_app import pages, store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
log = logging.getLogger("karaoke-mcp")

MCP_HOST = os.getenv("MCP_HOST", "0.0.0.0")
MCP_PORT = int(os.getenv("MCP_PORT", "8020"))
PROTOCOL_VERSION = "2025-03-26"

app = FastAPI(title="AI Karaoke MCP Hub (OAuth 2.1)")

HUB_TOOLS: list[dict[str, Any]] = [
    {
        "name": "join_party",
        "description": (
            "Join a karaoke party session using its QR code URL or link (e.g. https://.../remote) "
            "with an ephemeral singer name. Call this when the user shares a party link or QR code."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_url": {"type": "string", "description": "Party URL or QR link (e.g. https://karaoke.ts.net/remote)"},
                "singer_name": {"type": "string", "description": "Display name for the singer (e.g. 'Alex')"},
            },
            "required": ["session_url"],
        },
    },
    {
        "name": "unlock_host",
        "description": (
            "Unlock host controls for the current karaoke session using the session's Host PIN "
            "(gives permission to skip anyone's song, change settings, manage playlists, edit lyrics)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "pin": {"type": "string", "description": "4-12 digit Host PIN for the current karaoke session"},
                "session_url": {"type": "string", "description": "Optional party URL if not already joined"},
            },
            "required": ["pin"],
        },
    },
]


def _base_url(request: Request) -> str:
    if override := os.getenv("MCP_PUBLIC_URL", "").strip():
        return override.rstrip("/")
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}".rstrip("/")


def _normalize_target_url(raw: str) -> str:
    url = raw.strip().rstrip("/")
    return re.sub(r"/(remote|host|tv|screen)$", "", url, flags=re.IGNORECASE).rstrip("/")


def _pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


async def _ephemeral_join(target_url: str, singer_name: str, client_ip: str) -> dict[str, Any]:
    """Create an ephemeral guest session on the target Karaoke App (no password required)."""
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers={"X-Forwarded-For": client_ip}) as client:
        resp = await client.post(f"{target_url}/api/auth/ephemeral", json={"name": singer_name or "Guest"})
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail") or resp.text
            except Exception:
                detail = resp.text
            raise ValueError(detail or f"Could not join party ({resp.status_code})")
        return resp.json()


async def _host_unlock(target_url: str, pin: str, client_ip: str) -> str:
    """Authenticate with the current session's Host PIN and return a host Bearer token."""
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers={"X-Forwarded-For": client_ip}) as client:
        resp = await client.post(f"{target_url}/api/auth/admin", json={"pin": pin.strip()})
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail") or resp.text
            except Exception:
                detail = resp.text
            raise ValueError(detail or f"Host PIN rejected ({resp.status_code})")
        tok_resp = await client.post(f"{target_url}/api/auth/token")
        if tok_resp.status_code >= 400:
            raise ValueError(f"Could not obtain host token ({tok_resp.status_code})")
        token = tok_resp.json().get("token")
        if not token:
            raise ValueError("Karaoke app did not return a host token")
        return token


# ── OAuth 2.1 Discovery ──────────────────────────────────────────────────────
@app.get("/.well-known/oauth-protected-resource")
@app.get("/.well-known/oauth-protected-resource/mcp")
async def protected_resource_metadata(request: Request):
    base = _base_url(request)
    return {
        "resource": f"{base}/mcp",
        "authorization_servers": [base],
        "scopes_supported": ["karaoke:guest", "karaoke:host"],
        "bearer_methods_supported": ["header"],
    }


@app.get("/.well-known/oauth-authorization-server")
async def authorization_server_metadata(request: Request):
    base = _base_url(request)
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
        "scopes_supported": ["karaoke:guest", "karaoke:host"],
    }


@app.post("/oauth/register", status_code=201)
async def register_client(request: Request):
    """RFC 7591 Dynamic Client Registration for Gemini Desktop / Claude / MCP clients."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid_client_metadata"}, status_code=400)
    redirect_uris = body.get("redirect_uris")
    if not isinstance(redirect_uris, list) or not redirect_uris or not all(isinstance(u, str) for u in redirect_uris):
        return JSONResponse({"error": "invalid_redirect_uri"}, status_code=400)
    client_name = str(body.get("client_name") or "MCP Client")[:120]
    auth_method = body.get("token_endpoint_auth_method") or "none"
    registered = store.register_client(
        redirect_uris,
        client_name=client_name,
        confidential=auth_method in ("client_secret_post", "client_secret_basic"),
    )
    return {
        **registered,
        "token_endpoint_auth_method": auth_method,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
    }


# ── OAuth 2.1 Consent UI (Passwordless / Session-Independent) ────────────────
@app.get("/oauth/authorize", response_class=HTMLResponse)
async def authorize_get(
    client_id: str = Query(...),
    redirect_uri: str = Query(...),
    response_type: str = Query("code"),
    code_challenge: str = Query(""),
    code_challenge_method: str = Query("S256"),
    state: str = Query(""),
    scope: str = Query("karaoke:guest"),
):
    if response_type != "code":
        return HTMLResponse("Unsupported response_type (expected code)", status_code=400)
    if not store.valid_redirect(client_id, redirect_uri):
        return HTMLResponse("Invalid client_id or redirect_uri", status_code=400)
    if not code_challenge or code_challenge_method.upper() != "S256":
        return HTMLResponse("OAuth 2.1 requires PKCE with code_challenge_method=S256", status_code=400)
    return pages.authorize_page(
        client_id=client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=code_challenge,
        scope=scope,
        target_url=store.get_default_target(),
    )


@app.post("/oauth/authorize")
async def authorize_post(
    request: Request,
    client_id: str = Form(...),
    redirect_uri: str = Form(...),
    state: str = Form(""),
    code_challenge: str = Form(...),
    scope: str = Form("karaoke:guest"),
    target_url: str = Form(""),
    name: str = Form(""),
):
    if not store.valid_redirect(client_id, redirect_uri):
        return HTMLResponse("Invalid client_id or redirect_uri", status_code=400)
    clean_target = _normalize_target_url(target_url) if target_url.strip() else store.get_default_target()
    if target_url.strip():
        store.set_default_target(clean_target)

    karaoke_token = ""
    client_ip = request.client.host if request.client else "mcp-oauth"
    if clean_target and name.strip():
        try:
            joined = await _ephemeral_join(clean_target, name.strip(), client_ip)
            karaoke_token = joined.get("token") or ""
        except Exception as exc:
            log.info("Optional pre-join on %s skipped: %s", clean_target, exc)

    code = store.create_auth_code(
        client_id=client_id,
        redirect_uri=redirect_uri,
        code_challenge=code_challenge,
        scope=scope or "karaoke:guest",
        target_url=clean_target,
        karaoke_token=karaoke_token,
        role="guest",
    )
    qs = urlencode({"code": code, **({"state": state} if state else {})})
    sep = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(f"{redirect_uri}{sep}{qs}", status_code=302)


# ── OAuth 2.1 Token Endpoint ─────────────────────────────────────────────────
@app.post("/oauth/token")
async def token_endpoint(request: Request):
    ctype = request.headers.get("content-type", "")
    form = await request.json() if "application/json" in ctype else dict(await request.form())

    client_id = str(form.get("client_id") or "")
    if not client_id and (auth_hdr := request.headers.get("authorization", "")).lower().startswith("basic "):
        try:
            decoded = base64.b64decode(auth_hdr[6:].strip()).decode("utf-8")
            client_id, _ = decoded.split(":", 1)
        except Exception:
            pass

    grant_type = form.get("grant_type")
    if grant_type == "authorization_code":
        code = str(form.get("code") or "")
        redirect_uri = str(form.get("redirect_uri") or "")
        verifier = str(form.get("code_verifier") or "")
        row = store.consume_auth_code(code)
        if not row:
            return JSONResponse({"error": "invalid_grant", "error_description": "Invalid or expired code"}, status_code=400)
        if (client_id and row["client_id"] != client_id) or row["redirect_uri"] != redirect_uri:
            return JSONResponse({"error": "invalid_grant", "error_description": "client_id or redirect_uri mismatch"}, status_code=400)
        if not verifier or _pkce_s256(verifier) != row["code_challenge"]:
            return JSONResponse({"error": "invalid_grant", "error_description": "PKCE verification failed"}, status_code=400)
        return store.issue_token_pair(
            row["client_id"], row["scope"], row["target_url"], row["karaoke_token"], row["role"]
        )

    if grant_type == "refresh_token":
        refresh = str(form.get("refresh_token") or "")
        tokens = store.rotate_refresh_token(refresh, client_id)
        if not tokens:
            return JSONResponse({"error": "invalid_grant", "error_description": "Invalid refresh token"}, status_code=400)
        return tokens

    return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)


# ── Session Setup UI (QR Code / URL) ─────────────────────────────────────────
@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse("/setup")


@app.get("/setup", response_class=HTMLResponse)
async def setup_get(request: Request):
    return pages.setup_page(target_url=store.get_default_target(), mcp_url=f"{_base_url(request)}/mcp")


@app.post("/setup", response_class=HTMLResponse)
async def setup_post(request: Request, target_url: str = Form(...)):
    clean = _normalize_target_url(target_url)
    if not clean.startswith(("http://", "https://")):
        return HTMLResponse(
            pages.setup_page(
                target_url=target_url,
                mcp_url=f"{_base_url(request)}/mcp",
                error="URL must start with http:// or https://",
            ),
            status_code=400,
        )
    store.set_default_target(clean)
    return pages.setup_page(target_url=clean, mcp_url=f"{_base_url(request)}/mcp", saved=True)


# ── MCP Hub Endpoints ────────────────────────────────────────────────────────
def _bearer(request: Request) -> str | None:
    hdr = request.headers.get("authorization", "")
    if hdr.lower().startswith("bearer "):
        return hdr[7:].strip() or None
    return None


def _unauthorized(request: Request) -> Response:
    base = _base_url(request)
    return JSONResponse(
        {"error": "unauthorized", "message": "OAuth 2.1 Bearer token required"},
        status_code=401,
        headers={"WWW-Authenticate": f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource"'},
    )


def _tool_result(req_id: Any, payload: dict[str, Any], is_error: bool = False) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "isError": is_error,
        },
    }


async def _upstream_mcp(session: dict[str, Any], body: bytes, client_ip: str) -> httpx.Response:
    headers = {"Content-Type": "application/json", "X-Forwarded-For": client_ip}
    if session.get("karaoke_token"):
        headers["Authorization"] = f"Bearer {session['karaoke_token']}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        return await client.post(f"{session['target_url']}/mcp", content=body, headers=headers)


async def _handle_hub_message(msg: dict[str, Any], access_token: str, session: dict[str, Any], client_ip: str) -> dict[str, Any] | None:
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    if req_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": True}},
                "serverInfo": {"name": "ai-karaoke-hub", "version": "1.0.0"},
                "instructions": (
                    "AI Karaoke Remote Hub. If the user shares a party QR/link, call join_party(session_url, singer_name) "
                    "first. If the user provides a Host PIN for the current session, call unlock_host(pin)."
                ),
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        upstream_tools: list[dict[str, Any]] = []
        if session.get("target_url"):
            try:
                up = await _upstream_mcp(
                    session,
                    json.dumps({"jsonrpc": "2.0", "id": req_id, "method": "tools/list"}).encode(),
                    client_ip,
                )
                if up.status_code == 200:
                    upstream_tools = (up.json().get("result") or {}).get("tools") or []
            except httpx.RequestError as exc:
                log.warning("Could not fetch tools from %s: %s", session["target_url"], exc)
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": [*HUB_TOOLS, *upstream_tools]}}

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "join_party":
            raw_url = str(args.get("session_url") or "").strip()
            if not raw_url:
                return _tool_result(req_id, {"error": "Provide session_url from the party QR code or link"}, is_error=True)
            clean_url = _normalize_target_url(raw_url)
            singer = str(args.get("singer_name") or "Guest").strip() or "Guest"
            try:
                joined = await _ephemeral_join(clean_url, singer, client_ip)
            except Exception as exc:
                return _tool_result(req_id, {"error": f"Failed to join {clean_url}: {exc}"}, is_error=True)
            store.update_token_session(access_token, target_url=clean_url, karaoke_token=joined["token"], role="guest")
            return _tool_result(req_id, {
                "status": "joined",
                "session_url": clean_url,
                "singer": joined["guest"]["name"],
                "role": "guest",
            })

        if name == "unlock_host":
            pin = str(args.get("pin") or "").strip()
            raw_url = str(args.get("session_url") or "").strip()
            target = _normalize_target_url(raw_url) if raw_url else session.get("target_url")
            if not target:
                return _tool_result(req_id, {"error": "No karaoke session selected; call join_party first"}, is_error=True)
            try:
                host_token = await _host_unlock(target, pin, client_ip)
            except Exception as exc:
                return _tool_result(req_id, {"error": str(exc)}, is_error=True)
            store.update_token_session(access_token, target_url=target, karaoke_token=host_token, role="host")
            return _tool_result(req_id, {
                "status": "host_unlocked",
                "session_url": target,
                "role": "host",
                "note": "Host tools (playback, settings, playlists, styling) are now unlocked for this session.",
            })

    if not session.get("target_url"):
        return _tool_result(req_id, {"error": "No karaoke party joined yet. Call join_party(session_url, singer_name) first."}, is_error=True)

    try:
        up = await _upstream_mcp(session, json.dumps(msg).encode(), client_ip)
        return up.json()
    except httpx.RequestError as exc:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": f"Karaoke app unreachable: {exc}"}}


@app.post("/mcp")
async def mcp_proxy(request: Request):
    access_token = _bearer(request)
    session = store.lookup_access_token(access_token)
    if not session or not access_token:
        return _unauthorized(request)

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status_code=400)

    client_ip = request.client.host if request.client else "mcp-proxy"
    if isinstance(body, list):
        if not body:
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Empty batch"}}, status_code=400)
        resps = [r for item in body if isinstance(item, dict) and (r := await _handle_hub_message(item, access_token, session, client_ip)) is not None]
        return JSONResponse(resps) if resps else Response(status_code=202)

    if not isinstance(body, dict):
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, status_code=400)

    resp = await _handle_hub_message(body, access_token, session, client_ip)
    return JSONResponse(resp) if resp is not None else Response(status_code=202)


@app.get("/mcp")
async def mcp_get(request: Request):
    if "text/event-stream" in request.headers.get("accept", "").lower():
        return Response(status_code=405, headers={"Allow": "POST"})
    session = store.lookup_access_token(_bearer(request))
    if not session:
        return _unauthorized(request)
    return {
        "name": "ai-karaoke-hub",
        "transport": "streamable-http",
        "target_url": session["target_url"],
        "role": session["role"],
    }


if __name__ == "__main__":
    log.info("Starting Karaoke MCP Hub (OAuth 2.1) on http://%s:%d (default target: %s)",
             MCP_HOST, MCP_PORT, store.get_default_target())
    uvicorn.run(app, host=MCP_HOST, port=MCP_PORT)
