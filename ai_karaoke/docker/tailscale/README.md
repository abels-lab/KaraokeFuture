# Tailscale Docker Sidecar & Standalone OAuth 2.1 MCP Server

Run AI Karaoke (`main.py`, port `8000`) and the standalone OAuth 2.1 MCP server (`mcp_server.py`, port `8020`) on your laptop, while giving the app its own dedicated Tailscale HTTPS name (e.g. `https://karaoke.<your-tailnet>.ts.net`) via a lightweight Docker sidecar.

## 1. Start the Tailscale Sidecar
1. In the Tailscale Admin Console, ensure **HTTPS** and **Funnel** are enabled for your tailnet, and create an **Auth Key**.
2. Copy `.env.example` to `.env` in `docker/tailscale/` and set:
   - `TS_HOSTNAME=karaoke` (or any app name you want)
   - `TS_AUTHKEY=tskey-auth-...`
3. If your karaoke server runs on a port other than `8000` (e.g. `8010`), update `"/"` in `docker/tailscale/serve.json`.
4. Start the sidecar:
   ```powershell
   cd docker/tailscale
   docker compose up -d
   ```

The karaoke app automatically detects the running `ai-karaoke-tailscale` container (or you can set `KARAOKE_PUBLIC_URL=https://karaoke.<your-tailnet>.ts.net`).

## 2. Start the Standalone MCP Server (OAuth 2.1)
In a separate terminal:
```powershell
.\.venv\Scripts\python.exe mcp_server.py
```

- Open `http://localhost:8020/setup` (or `https://<app>.<tailnet>.ts.net/setup`) to scan or paste the **QR code URL** of whichever Karaoke session you want this MCP server to control.
- Connect **Gemini Desktop**, **Claude**, or **ChatGPT** to:
  `https://<TS_HOSTNAME>.<your-tailnet>.ts.net/mcp`
- When prompted by OAuth 2.1:
  - You can adjust/scan the target Karaoke Session URL right on the consent screen.
  - Sign in with your **existing Guest name + password** (from `/remote`) or the **Host PIN** (from `/host`).
