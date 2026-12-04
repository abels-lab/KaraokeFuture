"""FastAPI entry point: wires routers, static files, cached media and the worker.

Run (single process — queue state lives in memory):
    python main.py
    # or: uvicorn main:app --host 0.0.0.0 --port 8000
"""
import asyncio
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from config import CACHE_DIR, HOST, PORT, STATIC_DIR, get_local_ip, setup_logging
import contextlib

from core import cache_admin, cache_heal, no_browser
from core.queue_manager import queue as queue_mgr
from core.warmer import warmer
from core.worker import worker
from routers import agent, api, auth, battle, cache, custom_songs, library, mcp, playlists, queue, settings, sources, ws
from services import tailscale, watcher

setup_logging()
no_browser.install()   # background fetching must never pop up a browser tab (core/no_browser.py)
log = logging.getLogger("karaoke")


class _IgnoreClientResets(logging.Filter):
    """Windows' Proactor loop logs an ERROR traceback whenever a browser drops a connection,
    e.g. each video seek cancels the old range request. Harmless; keep the log readable."""
    def filter(self, record: logging.LogRecord) -> bool:
        return not (record.exc_info and isinstance(record.exc_info[1], ConnectionResetError))


logging.getLogger("asyncio").addFilter(_IgnoreClientResets())


@asynccontextmanager
async def lifespan(_: FastAPI):
    await asyncio.to_thread(cache_heal.heal)   # crash leftovers, before anything reads the cache
    queue_mgr.restore()
    removed = cache_heal.purge_incomplete(protect=queue_mgr.protected_ids())
    if removed:
        log.info("Removed %d half-processed song folder(s)", len(removed))
    await asyncio.to_thread(cache_admin.trim)   # the limit may have been lowered while we were off
    worker.start()
    for entry in queue_mgr.entries + ([queue_mgr.current] if queue_mgr.current else []):
        if entry.get("song_id"):   # skips ready songs itself, also entries saved "ready" whose files went missing
            await worker.submit(entry["song_id"])
    warmer.start()   # popular songs, in the background, after a short delay
    from core import settings
    if settings.get("autodj_auto_start", True) and not queue_mgr.active_playlist:
        default_pl = settings.get("autodj_default_playlist", "weekly_hits")
        try:
            await queue_mgr.start_playlist(default_pl)
        except Exception as exc:
            log.warning("Could not auto-start default Auto-DJ playlist (%s): %s", default_pl, exc)
    static_watcher_task = asyncio.create_task(watcher.watch_static(), name="karaoke-static-watcher")
    ip = get_local_ip()
    log.info("Control panel: http://localhost:%d/host", PORT)
    log.info("Projector:     http://%s:%d/screen", ip, PORT)
    log.info("Guests:        http://%s:%d/remote", ip, PORT)
    public = await asyncio.to_thread(tailscale.funnel_url, PORT)
    log.info("Guests online: %s", f"{public}/remote (Tailscale Funnel)" if public else "no Tailscale Funnel to this port")
    yield
    static_watcher_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await static_watcher_task
    await warmer.stop()
    await worker.stop()


app = FastAPI(title="AI Karaoke", lifespan=lifespan)
app.include_router(api.router)
app.include_router(queue.router)
app.include_router(battle.router)
app.include_router(auth.router)
app.include_router(library.router)
app.include_router(cache.router)
app.include_router(sources.router)
app.include_router(custom_songs.router)
app.include_router(playlists.router)
app.include_router(settings.router)
app.include_router(agent.router)
app.include_router(mcp.router)
app.include_router(ws.router)

# The host app is one page (static/host.html); its old addresses still work and open the matching
# view or popup (static/host/router.js): /tv = the control panel, /library, /settings.
PAGES = {"host": "host.html", "tv": "host.html", "library": "host.html", "settings": "host.html",
         "screen": "screen.html", "remote": "remote.html"}


@app.middleware("http")
async def revalidate_app_files(request, call_next):
    """Pages, scripts and lyrics change between updates/pastes: make browsers revalidate
    (cheap ETag check) instead of silently reusing stale copies. Audio stays cached."""
    response = await call_next(request)
    path = request.url.path
    if path.strip("/") in PAGES or path.startswith("/static/") or path.endswith(".json"):
        response.headers["Cache-Control"] = "no-cache"
    return response


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/media", StaticFiles(directory=CACHE_DIR), name="media")


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse("/tv")


@app.get("/{page}", include_in_schema=False)
async def page(page: str):
    """/host (the host app; also /tv, /library, /settings), /screen (projector), /remote (guest phones)."""
    if page not in PAGES:
        raise HTTPException(404)
    return FileResponse(STATIC_DIR / PAGES[page])


if __name__ == "__main__":
    import os
    import sys
    dev = "--reload" in sys.argv or "--dev" in sys.argv or os.getenv("KARAOKE_DEV") == "1"
    if dev:
        log.info("Running in development auto-reload mode (watching core, routers, services)")
        uvicorn.run(
            "main:app",
            host=HOST,
            port=PORT,
            reload=True,
            reload_dirs=["core", "routers", "services"],
            reload_includes=["*.py"],
            reload_excludes=["cache/*", "data/*", "lyrics_store/*", "party/*", "*.json", "*.db", "*.log"],
            log_level="info",
        )
    else:
        uvicorn.run(app, host=HOST, port=PORT, workers=1, log_level="info")
