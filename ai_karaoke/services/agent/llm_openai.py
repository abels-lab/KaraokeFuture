"""DJ Co-Pilot over an OpenAI-compatible chat API (OpenAI, or a local Ollama / LM Studio at
Settings → AI Co-Pilot → Custom Base URL)."""
import json
import re
from typing import Any

import httpx

from core import settings


def _lower_types(params: Any) -> Any:
    """Gemini's schema says "STRING", OpenAI's "string"."""
    if not isinstance(params, dict):
        return params
    return {k: v.lower() if k == "type" and isinstance(v, str) else _lower_types(v) for k, v in params.items()}


def _clean_content(msg: dict[str, Any]) -> str:
    """Strip reasoning/think tags and extract message content or reasoning fallback."""
    raw = msg.get("content") or ""
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", raw).strip()
    if not cleaned and msg.get("reasoning"):
        cleaned = msg["reasoning"].strip()
    return cleaned


async def chat(message: str, history: list[dict], system: str, tools: list[dict], turn,
               model: str, api_key: str, base_url: str | None = None) -> dict[str, Any]:
    from services.agent.llm import MAX_ROUNDS
    if not base_url:
        base_url = settings.get("agent_base_url").strip().rstrip("/") or "https://api.openai.com/v1"
    else:
        base_url = base_url.rstrip("/")
    url = f"{base_url}/chat/completions"
    messages = [{"role": "system", "content": system}, *history, {"role": "user", "content": message}]
    functions = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                   "parameters": _lower_types(t["parameters"])}} for t in tools]
    headers = {"Authorization": f"Bearer {api_key or 'local'}"}
    async with httpx.AsyncClient(timeout=45.0) as client:
        for _ in range(MAX_ROUNDS):
            try:
                payload: dict[str, Any] = {"model": model, "messages": messages}
                if functions:
                    payload["tools"] = functions
                res = await client.post(url, headers=headers, json=payload)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                target = "Ollama" if "11434" in url or settings.get("agent_provider") == "ollama" else "the API"
                return {"reply": f"❌ Could not connect to {base_url}. Make sure {target} is running.",
                        "tool_calls": turn.tool_calls}
            except httpx.HTTPError as exc:
                return {"reply": f"❌ Connection error: {exc}", "tool_calls": turn.tool_calls}
            if res.status_code != 200:
                return {"reply": f"❌ API Error ({res.status_code}): {res.text[:200]}", "tool_calls": turn.tool_calls}
            msg = res.json()["choices"][0]["message"]
            messages.append(msg)
            if not msg.get("tool_calls"):
                return turn.done(_clean_content(msg))
            for call in msg["tool_calls"]:
                raw_args = call.get("function", {}).get("arguments")
                if isinstance(raw_args, dict):
                    args = raw_args
                elif isinstance(raw_args, str):
                    try:
                        args = json.loads(raw_args or "{}")
                    except ValueError:
                        args = {}
                else:
                    args = {}
                call_id = call.get("id") or "call_0"
                result = await turn.run(call.get("function", {}).get("name", ""), args)
                messages.append({"role": "tool", "tool_call_id": call_id, "content": json.dumps(result)})
    return turn.gave_up()
