"""How the screens look and what they show around the lyrics, plus where the QR code points.
All but `qr_link` are `client` settings: the control panel, projector and phones restyle live
(static/look.js) the moment they change, no reload needed."""
from core.settings_kinds import NOW, _n, _s

LOOK_SPECS = [
    # ── Guest access ────────────────────────────────────────────────────────
    _s("qr_link", "access", "QR code opens", "auto", "choice",
       "Automatic: the Tailscale Funnel address when Funnel points at this app (phones join from mobile "
       "data, over HTTPS), else the home Wi-Fi address. Start with start-karaoke.bat to switch Funnel on.",
       NOW, choices=[["auto", "Automatic (Funnel if on)"], ["lan", "Home Wi-Fi address only"]]),
    _s("support_url", "access", "Sponsor / Buy Me a Coffee URL", "https://github.com/sponsors/abels-lab", "text",
       "Link opened by the ☕ Support button on the Control Panel, Settings, and (optionally) guest phones.",
       NOW, client=True, max_len=200, allow_empty=True),
    _s("show_support_on_remote", "access", "Show ☕ Support link on guest phones", True, "bool",
       "Shows a subtle 'Buy the host/creator a coffee' pill at the bottom of the mobile remote page.",
       NOW, client=True),
    _s("allow_guest_uploads", "access", "Allow guest custom uploads & links", True, "bool",
       "When enabled, guests can upload audio files or paste song links to add custom songs to the queue.",
       NOW, client=True),
    _s("guest_password_required", "access", "Require password for guest login", False, "bool",
       "Off (recommended for home parties): guests join with just their name. On: each new name sets a password so nobody else can reuse it.",
       NOW, client=True),
    # ── Layout ──────────────────────────────────────────────────────────────
    _n("side_panel_width", "layout", "Side panel width", 28, 20, 50, 1, "rem",
       "Width of the queue, controls and history sidebar on the control panel (/tv). Default is 28 rem (increased from 25 rem).",
       NOW, client=True),
    # ── Screen & theme ──────────────────────────────────────────────────────
    _s("title_text", "look", "Party title", "Karaoke Night", "text",
       "The big title on the control panel, projector and phones.", NOW, client=True, max_len=40),
    _s("theme", "look", "Theme", "auto", "choice",
       "Automatic (Seasonal): uses Christmas from Dec 1 to Jan 15 (when Auto-select Christmas theme is on), "
       "otherwise Theater. Theater: velvet curtains. Club: neon dance floor. Rock: stage fire. "
       "Christmas: bright holiday lounge with red, green & twinkling lights. Adaptive (experimental): "
       "ambient stage lighting and accents adapt dynamically to the music video colors and pulse to the beat.",
       NOW, client=True,
       choices=[["auto", "Automatic (Seasonal)"], ["theater", "Theater"], ["club", "Club"], ["rock", "Rock"],
                ["christmas", "Christmas"], ["adaptive", "Adaptive (experimental)"]]),
    _s("auto_christmas_theme", "look", "Auto-select Christmas theme (Dec 1 – Jan 15)", True, "bool",
       "When Theme is Automatic, switch to the bright Christmas theme from December 1 through January 15 "
       "each year. Picking any specific Theme overrides this.", NOW, client=True),
    _s("accent", "look", "Colour preset", "theme", "choice",
       "Highlight colour for titles, buttons and sung words. “Theme colour” uses the theme's own.",
       NOW, client=True, choices=[["theme", "Theme colour"], ["gold", "Gold"], ["neon", "Neon pink"],
                                  ["ice", "Ice blue"], ["lime", "Lime"], ["fire", "Fire red"], ["silver", "Silver"]]),
    _s("lyrics_position", "look", "Lyrics position", "bottom", "choice",
       "Where the lyrics sit on the projector (and the control panel's preview).", NOW, client=True,
       choices=[["top", "Top"], ["middle", "Middle"], ["bottom", "Bottom"]]),
    _s("lyrics_mode", "look", "Lyrics", "full", "choice",
       "Highlighted: words fill as they're sung. Plain: just the text, no filling. Off: no lyrics on any "
       "screen (for singers who know the song). The control panel's 📝 button switches it too.", NOW, client=True,
       choices=[["full", "Highlighted"], ["plain", "Plain text"], ["off", "Off"]]),
    _s("show_video", "look", "Show music videos", True, "bool",
       "Off: plain background behind the lyrics on every screen (videos still download, see Songs & downloads). "
       "The control panel's 🎬 button switches it too.", NOW, client=True),
    _n("stage_dim", "look", "Video & background shading", 40, 0, 100, 5, "%",
       "How much to darken the video and backdrop behind the lyrics so words stay readable. "
       "Lower makes the video and stage photo brighter; higher increases contrast for text.",
       NOW, client=True),
    _s("show_qr", "look", "Show QR code on stage", True, "bool",
       "Show the join QR code in the top-right corner of the projector screen during songs and loading.",
       NOW, client=True),
    _s("show_qr_link", "look", "Show link next to QR", True, "bool",
       "Show the web address text next to the QR code. Turn off to show only the clean QR code square.",
       NOW, client=True),
    _n("qr_size", "look", "QR code size", 100, 50, 200, 5, "%",
       "Size of the QR code on the projector screen (50% to 200%).",
       NOW, client=True),
    _n("info_card_seconds", "look", "Song info card", 6, 0, 20, 1, "s",
       "After a song starts, a small card shows who sings, the song and who's next. 0 = never.", NOW, client=True),
    _s("info_card_middle", "look", "Song info card mid-song", True, "bool",
       "Show the same card once more halfway through the song.", NOW, client=True),
    _s("loading_jokes", "look", "Jokes while loading", True, "bool",
       "While the next song is being prepared, the screens pass the time with karaoke memes.", NOW, client=True),
    # ── Projector chat overlay ──────────────────────────────────────────────
    _s("screen_chat_enabled", "look", "Show chat on projector screen", True, "bool",
       "Show recent chat messages on the top-left of the projector screen when the host or DJ Co-Pilot messages.",
       NOW, client=True),
    _n("screen_chat_duration", "look", "Chat display duration", 7, 2, 30, 1, "s",
       "How many seconds chat messages stay visible on the projector screen before fading out.",
       NOW, client=True),
    _s("screen_chat_size", "look", "Chat text size", "small", "choice",
       "Font size of the chat messages shown on the projector screen.",
       NOW, client=True, choices=[["small", "Small (default)"], ["medium", "Medium"], ["large", "Large"]]),
    _n("screen_chat_opacity", "look", "Chat card opacity / transparency", 85, 20, 100, 5, "%",
       "Background opacity of the chat bubbles on the projector screen (higher is more opaque, lower is more transparent).",
       NOW, client=True),
]
