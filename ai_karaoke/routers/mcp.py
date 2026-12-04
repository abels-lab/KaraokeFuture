"""MCP (Model Context Protocol) Streamable HTTP endpoint for external chatbots.

Allows external AI clients (Gemini, ChatGPT, Claude, Cursor, etc.) to connect over
Tailscale HTTPS or LAN and use the same permission-checked DJ Co-Pilot tools:
- Guests (Bearer token from /api/auth/token): search, queue for themselves, control their own songs.
- Host (host Bearer token or local laptop): full queue/playback control, playlists, settings, styling.
"""
import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from config import PORT, remote_url
from core import auth
from services import tailscale
from services.agent import registry

log = logging.getLogger(__name__)
router = APIRouter()

PROTOCOL_VERSION = "2025-03-26"
READ_ONLY_TOOLS = {
    "get_party_status",
    "get_library_songs",
    "search_songs",
    "get_song_lyrics",
    "list_playlists",
    "get_playlist",
}


def _lower_schema(node: Any) -> Any:
    """Convert Gemini-style uppercase schema types ('STRING', 'OBJECT') to standard JSON Schema."""
    if isinstance(node, list):
        return [_lower_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        out[k] = v.lower() if k == "type" and isinstance(v, str) else _lower_schema(v)
    return out


def _mcp_tools(who: auth.Who) -> list[dict[str, Any]]:
    return [
        {
            "name": t["name"],
            "description": t["description"],
            "inputSchema": _lower_schema(t["parameters"]),
        }
        for t in registry.tools_for(who)
    ]


def _role_summary(who: auth.Who) -> str:
    if who.admin:
        return "host (full playback, queue, playlist, settings, and styling control)"
    if who.guest_id is not None:
        return f"guest '{who.name}' (search, queue for yourself, control your own songs)"
    return "unauthenticated viewer (read-only; pass a Bearer token from /api/auth/token to queue or control songs)"


def _jsonrpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


async def _handle_message(msg: Any, who: auth.Who) -> dict[str, Any] | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return _jsonrpc_error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")

    method = msg["method"]
    req_id = msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    # Notifications have no id and require no JSON-RPC response body
    if req_id is None:
        return None

    if method == "initialize":
        return _jsonrpc_result(req_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "ai-karaoke", "version": "1.0.0"},
            "instructions": (
                f"Connected to AI Karaoke as {_role_summary(who)}. "
                "Use search_songs / search_and_queue with real artist and song names (not 'karaoke')."
            ),
        })

    if method == "ping":
        return _jsonrpc_result(req_id, {})

    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": _mcp_tools(who)})

    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return _jsonrpc_error(req_id, -32602, "Missing tool name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _jsonrpc_error(req_id, -32602, "Tool arguments must be an object")

        if not who.admin and who.guest_id is None and name not in READ_ONLY_TOOLS:
            payload = {
                "error": (
                    "Authentication required to queue or control songs. "
                    "Pass Authorization: Bearer <token> (or ?token=<token>) from POST /api/auth/token."
                )
            }
            return _jsonrpc_result(req_id, {
                "content": [{"type": "text", "text": json.dumps(payload)}],
                "isError": True,
            })

        result = await registry.execute_tool(name, arguments, who)
        is_err = isinstance(result, dict) and "error" in result
        return _jsonrpc_result(req_id, {
            "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
            "isError": is_err,
        })

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


@router.post("/mcp")
async def mcp_post(request: Request):
    """MCP Streamable HTTP JSON-RPC 2.0 endpoint."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(_jsonrpc_error(None, -32700, "Parse error"), status_code=400)

    who = auth.identify(request)
    if isinstance(body, list):
        if not body:
            return JSONResponse(_jsonrpc_error(None, -32600, "Empty batch"), status_code=400)
        responses = [r for item in body if (r := await _handle_message(item, who)) is not None]
        return JSONResponse(responses) if responses else Response(status_code=202)

    resp = await _handle_message(body, who)
    return JSONResponse(resp) if resp is not None else Response(status_code=202)


@router.get("/mcp")
async def mcp_get(request: Request):
    """Streamable HTTP GET: 405 for SSE stream requests (stateless server), info JSON otherwise."""
    if "text/event-stream" in request.headers.get("accept", "").lower():
        return Response(status_code=405, headers={"Allow": "POST"})
    who = auth.identify(request)
    return {
        "name": "ai-karaoke",
        "protocol": "mcp",
        "protocolVersion": PROTOCOL_VERSION,
        "transport": "streamable-http",
        "endpoint": "/mcp",
        "role": _role_summary(who),
        "tools": [t["name"] for t in _mcp_tools(who)],
    }


@router.get("/api/mcp/info")
async def mcp_info(request: Request):
    """Discovery endpoint for connecting external chatbots (Gemini, ChatGPT, Claude, etc.)."""
    who = auth.identify(request)
    public = await asyncio.to_thread(tailscale.funnel_url, PORT)
    lan = remote_url()
    base = public or lan
    return {
        "mcp_url": f"{base}/mcp",
        "public_mcp_url": f"{public}/mcp" if public else None,
        "lan_mcp_url": f"{lan}/mcp",
        "token_endpoint": f"{base}/api/auth/token",
        "authenticated": who.admin or who.guest_id is not None,
        "admin": who.admin,
        "guest": who.name,
        "tools": [t["name"] for t in _mcp_tools(who)],
    }
