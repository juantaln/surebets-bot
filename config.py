# ============================================================
# config.py — Surebet Bot v3
# Credenciales via variables de entorno (Render.com).
# ============================================================
import os

# ── Credenciales ─────────────────────────────────────────────
ODDS_API_KEY       = os.getenv("ODDS_API_KEY", "")
ODDSPAPI_KEY       = os.getenv("ODDSPAPI_KEY", "")
TELEGRAM_TOKEN     = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "-5322662043")

# ── Casas INTERNACIONALES — The Odds API (región eu) ─────────
BOOKS_INTERNATIONAL = {
    "williamhill": "William Hill",
    "sport888":    "888sport",
    "bwin":        "Bwin",
    "betway":      "Betway",
    "codere":      "Codere",
    "onexbet":     "1xBet",
}

# ── Casas COLOMBIANAS — OddsPapi ─────────────────────────────
BOOKS_COLOMBIAN = {
    "betplay.io": "Betplay",
    "rushbet.co": "Rushbet",
    "wplay.co":   "Wplay",
}

# ── Deportes — The Odds API slugs ────────────────────────────
SPORTS_ODDSAPI = [
    "soccer_epl",
    "soccer_spain_la_liga",
    "soccer_colombia_primera_a",
    "basketball_nba",
]

# ── Deportes — OddsPapi sport IDs ────────────────────────────
SPORTS_ODDSPAPI = [10, 18]   # 10=soccer, 18=basketball

# ── Parámetros de arbitraje ───────────────────────────────────
MIN_PROFIT_PCT   = 2.0
MAX_PROFIT_PCT   = 20.0
STAKE_TOTAL_COP  = 1_000_000

# ── Intervalos ───────────────────────────────────────────────
POLL_INTERVAL_SECONDS = 120
REQUEST_TIMEOUT       = 15
