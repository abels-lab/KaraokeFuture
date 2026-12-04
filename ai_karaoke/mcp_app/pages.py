"""HTML pages for the standalone Karaoke MCP OAuth 2.1 server (/oauth/authorize and /setup)."""
import html

_BASE_CSS = """
  * { box-sizing: border-box; }
  body {
    margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    padding: 20px; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    background: radial-gradient(circle at top, #1f1b2e 0%, #0d0c12 70%); color: #f5f5f4;
  }
  .card {
    width: 100%; max-width: 440px; background: rgba(24, 24, 32, 0.94);
    border: 1px solid rgba(245, 158, 11, 0.28); border-radius: 18px;
    padding: 24px; box-shadow: 0 20px 50px rgba(0, 0, 0, 0.55);
  }
  h1 { margin: 0 0 6px; font-size: 1.35rem; color: #fbbf24; }
  .sub { margin: 0 0 18px; font-size: 0.9rem; color: #a8a29e; line-height: 1.4; }
  label { display: block; font-size: 0.82rem; color: #d6d3d1; margin: 12px 0 5px; font-weight: 600; }
  input[type=text], input[type=password], input[type=url] {
    width: 100%; padding: 10px 12px; border-radius: 10px; border: 1px solid #3f3f46;
    background: #111118; color: #fafaf9; font-size: 0.95rem; outline: none;
  }
  input:focus { border-color: #fbbf24; }
  .row { display: flex; gap: 8px; align-items: center; }
  .row input { flex: 1; }
  .tabs { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin: 14px 0 6px; }
  .tab {
    padding: 9px; border-radius: 10px; border: 1px solid #3f3f46; background: #181822;
    color: #a8a29e; font-weight: 600; cursor: pointer; text-align: center;
  }
  .tab.active { border-color: #fbbf24; color: #fbbf24; background: rgba(251, 191, 36, 0.12); }
  .btn {
    width: 100%; margin-top: 18px; padding: 11px 14px; border: 0; border-radius: 10px;
    background: linear-gradient(135deg, #f59e0b, #d97706); color: #111; font-weight: 700;
    font-size: 0.98rem; cursor: pointer;
  }
  .btn-sec {
    padding: 10px 12px; border-radius: 10px; border: 1px solid #3f3f46;
    background: #1f1f2b; color: #fafaf9; font-size: 0.85rem; cursor: pointer; white-space: nowrap;
  }
  .err {
    margin: 12px 0; padding: 10px 12px; border-radius: 10px;
    background: rgba(239, 68, 68, 0.14); border: 1px solid rgba(239, 68, 68, 0.45);
    color: #fca5a5; font-size: 0.88rem;
  }
  .ok {
    margin: 12px 0; padding: 10px 12px; border-radius: 10px;
    background: rgba(34, 197, 94, 0.14); border: 1px solid rgba(34, 197, 94, 0.45);
    color: #86efac; font-size: 0.88rem; word-break: break-all;
  }
  .hidden { display: none; }
  video { width: 100%; border-radius: 10px; margin-top: 10px; border: 1px solid #3f3f46; }
  .hint { font-size: 0.78rem; color: #78716c; margin-top: 4px; }
"""

_QR_SCRIPT = """
<script>
(function () {
  const scanBtn = document.getElementById('scan-btn');
  const video = document.getElementById('qr-video');
  const targetInput = document.getElementById('target_url');
  let stream = null;

  function normalizeSessionUrl(raw) {
    try {
      const u = new URL(raw.trim());
      return u.origin;
    } catch (_) {
      return raw.trim().replace(/\\/(remote|host|tv|screen)\\/?$/i, '').replace(/\\/+$/, '');
    }
  }

  function stopScan() {
    if (stream) { stream.getTracks().forEach(t => t.stop()); stream = null; }
    video.classList.add('hidden');
    scanBtn.textContent = 'Scan QR';
  }

  if (scanBtn) {
    scanBtn.onclick = async () => {
      if (stream) { stopScan(); return; }
      if (!('BarcodeDetector' in window)) {
        alert('Camera QR scanning is not supported in this browser. Paste the QR link into the Session URL box.');
        return;
      }
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
        video.srcObject = stream;
        await video.play();
        video.classList.remove('hidden');
        scanBtn.textContent = 'Stop';
        const detector = new BarcodeDetector({ formats: ['qr_code'] });
        const tick = async () => {
          if (!stream) return;
          try {
            const codes = await detector.detect(video);
            if (codes.length && codes[0].rawValue) {
              targetInput.value = normalizeSessionUrl(codes[0].rawValue);
              stopScan();
              return;
            }
          } catch (_) {}
          requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
      } catch (e) {
        alert('Could not open camera: ' + e.message);
        stopScan();
      }
    };
  }
})();
</script>
"""


_AUTH_SCRIPT = """
<script>
  const roleEl = document.getElementById('role');
  const tabG = document.getElementById('tab-guest');
  const tabH = document.getElementById('tab-host');
  const boxG = document.getElementById('guest-fields');
  const boxH = document.getElementById('host-fields');
  tabG.onclick = () => {
    roleEl.value = 'guest'; tabG.classList.add('active'); tabH.classList.remove('active');
    boxG.classList.remove('hidden'); boxH.classList.add('hidden');
  };
  tabH.onclick = () => {
    roleEl.value = 'host'; tabH.classList.add('active'); tabG.classList.remove('active');
    boxH.classList.remove('hidden'); boxG.classList.add('hidden');
  };
</script>
"""


def authorize_page(
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    scope: str,
    target_url: str,
    role: str = "guest",
    error: str = "",
) -> str:
    esc = html.escape
    err_html = f'<div class="err">{esc(error)}</div>' if error else ""
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Connect AI Karaoke Hub</title>
  <style>{_BASE_CSS}</style>
</head>
<body>
  <form class="card" method="post" action="/oauth/authorize">
    <h1>Connect AI Karaoke Hub</h1>
    <p class="sub">Authorize your AI assistant to control karaoke parties. You can join any party by QR/link or unlock Host PIN directly in chat.</p>
    {err_html}
    <input type="hidden" name="client_id" value="{esc(client_id)}" />
    <input type="hidden" name="redirect_uri" value="{esc(redirect_uri)}" />
    <input type="hidden" name="state" value="{esc(state)}" />
    <input type="hidden" name="code_challenge" value="{esc(code_challenge)}" />
    <input type="hidden" name="scope" value="{esc(scope)}" />

    <label for="name">Default Singer Name (optional)</label>
    <input type="text" id="name" name="name" autocomplete="nickname" placeholder="e.g. Alex (can also set in chat)" />

    <label for="target_url">Default Karaoke Session URL (optional)</label>
    <div class="row">
      <input type="url" id="target_url" name="target_url" value="{esc(target_url)}" placeholder="https://karaoke.tailnet.ts.net" />
      <button type="button" class="btn-sec" id="scan-btn">Scan QR</button>
    </div>
    <video id="qr-video" class="hidden" playsinline muted></video>
    <div class="hint">You can switch parties anytime by pasting a QR link in chat.</div>

    <button class="btn" type="submit">Connect AI Assistant</button>
  </form>
  {_QR_SCRIPT}
</body>
</html>"""


def setup_page(*, target_url: str, mcp_url: str, saved: bool = False, error: str = "") -> str:
    esc = html.escape
    msg = '<div class="ok">Saved! New chatbot connections will use this karaoke session.</div>' if saved else ""
    if error:
        msg = f'<div class="err">{esc(error)}</div>'
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Karaoke MCP Server Setup</title>
  <style>{_BASE_CSS}</style>
</head>
<body>
  <form class="card" method="post" action="/setup">
    <h1>Karaoke MCP Server</h1>
    <p class="sub">Point this standalone MCP server at the karaoke session you want to join (by scanning its QR code or pasting the URL).</p>
    {msg}
    <label for="target_url">Active Karaoke Session URL</label>
    <div class="row">
      <input type="url" id="target_url" name="target_url" value="{esc(target_url)}" required placeholder="https://karaoke.tailnet.ts.net" />
      <button type="button" class="btn-sec" id="scan-btn">Scan QR</button>
    </div>
    <video id="qr-video" class="hidden" playsinline muted></video>
    <label>MCP Connector URL (for Gemini Desktop / Claude / ChatGPT)</label>
    <div class="ok">{esc(mcp_url)}</div>
    <button class="btn" type="submit">Save Session URL</button>
  </form>
  {_QR_SCRIPT}
</body>
</html>"""
