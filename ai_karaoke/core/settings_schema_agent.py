"""Settings for the embedded AI Co-Pilot / Host Assistant."""
from core.settings_kinds import NOW, _s

AGENT_SPECS = [
    _s("agent_provider", "agent", "AI Provider", "gemini", "choice",
       "Model provider for the host AI assistant. Google Gemini (Google AI Studio) is recommended for low latency, or Local Ollama with Qwen 0.8B.",
       NOW, choices=[["gemini", "Google Gemini (AI Studio)"], ["ollama", "Local Ollama (Qwen 0.8B)"], ["openai", "OpenAI / Custom API"]]),
    _s("agent_api_key", "agent", "API Key", "", "text",
       "Google AI Studio API key (starts with AIza...) or OpenAI API key. Leave blank for Ollama. If left blank, reads from GEMINI_API_KEY environment variable.",
       NOW, max_len=128),
    _s("agent_model", "agent", "Model name", "gemini-3.8-flash", "text",
       "Model to use (e.g. qwen3.5:0.8b for Ollama, gemini-3.8-flash for Gemini).",
       NOW, max_len=64),
    _s("agent_base_url", "agent", "Custom Base URL", "", "text",
       "Custom endpoint when using a local LLM or proxy (defaults to http://localhost:11434/v1 for Ollama). Leave blank for Gemini.",
       NOW, max_len=128),
    _s("agent_drawer_position", "agent", "DJ Co-Pilot Panel Side", "right", "choice",
       "Which side the DJ Co-Pilot drawer opens on (/tv): 'left' or 'right'. Left side keeps the queue sidebar visible.",
       NOW, client=True, choices=[["right", "Right side"], ["left", "Left side"]]),
    _s("agent_layout_mode", "agent", "DJ Co-Pilot Layout Mode", "split", "choice",
       "How DJ Co-Pilot opens on /tv: 'split' (docked 3-column stage) or 'drawer' (floating slide-over).",
       NOW, client=True, choices=[["split", "Docked Split Screen (Stage | Co-Pilot | Queue)"], ["drawer", "Floating Drawer Overlay"]]),
    _s("agent_guest_chat", "agent", "Guests may talk to the Co-Pilot", False, "bool",
       "Logged-in guests can ask the DJ Co-Pilot from their phones. It acts with their rights only: it queues "
       "songs for them and can skip or remove only their own songs.", NOW, client=True),
    _s("agent_guest_style", "agent", "Guests may restyle the party", False, "bool",
       "Lets the Co-Pilot change the Custom style settings when a guest asks (one change a minute per guest). "
       "Off: only the host can restyle.", NOW, client=True),
    _s("show_host_copilot", "agent", "Show Co-Pilot in control panel", False, "bool",
       "Show the DJ Co-Pilot chat drawer and button in the control panel (/tv). Off by default when using MCP externally.",
       NOW, client=True),
]
