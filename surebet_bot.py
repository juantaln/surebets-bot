#!/usr/bin/env python3
"""
surebet_bot.py — Arbitrage alert bot (Colombia-focused)

Fuentes de odds:
  • The Odds API  → William Hill, 888sport, Bwin, Betway, Codere, 1xBet
  • OddsPapi      → Betplay, Rushbet, Wplay

Deploy: Render Background Worker — Start Command: python surebet_bot.py
"""

import time
import logging
import requests
from datetime import datetime, timezone
from difflib import SequenceMatcher

import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

ODDSAPI_BASE  = "https://api.the-odds-api.com/v4"
ODDSPAPI_BASE = "https://api.oddspapi.io/v4"


# ─────────────────────────────────────────────────────────────
# Normalización
# ─────────────────────────────────────────────────────────────

def normalize(name: str) -> str:
    return name.lower().strip()

def similar(a: str, b: str) -> float:
    return SequenceMatcher(None, normalize(a), normalize(b)).ratio()


# ─────────────────────────────────────────────────────────────
# The Odds API — internacionales
# ─────────────────────────────────────────────────────────────

def fetch_international(sport: str) -> list[dict]:
    url = f"{ODDSAPI_BASE}/sports/{sport}/odds"
    params = {
        "apiKey":     config.ODDS_API_KEY,
        "regions":    "eu",
        "markets":    "h2h",
        "oddsFormat": "decimal",
        "bookmakers": ",".join(config.BOOKS_INTERNATIONAL.keys()),
    }
    try:
        r = requests.get(url, params=params, timeout=config.REQUEST_TIMEOUT)
        remaining = r.headers.get("x-requests-remaining", "?")
        events_raw = r.json()
        log.info(f"  [OddsAPI] {sport}: {len(events_raw)} eventos | restantes: {remaining}")
        r.raise_for_status()
    except requests.RequestException as e:
        log.warning(f"  [OddsAPI] Error en {sport}: {e}")
        return []

    result = []
    for ev in events_raw:
        outcomes = {}
        for bm in ev.get("bookmakers", []):
            bm_key = bm.get("key", "")
            if bm_key not in config.BOOKS_INTERNATIONAL:
                continue   # <-- filtro estricto: descarta Unibet, Betfair, etc.
            bm_label = config.BOOKS_INTERNATIONAL[bm_key]
            for market in bm.get("markets", []):
                if market.get("key") != "h2h":
                    continue
                for oc in market.get("outcomes", []):
                    name  = oc["name"]
                    price = oc["price"]
                    if name not in outcomes or price > outcomes[name]["odd"]:
                        outcomes[name] = {"odd": price, "book": bm_key, "book_label": bm_label}

        if len(outcomes) >= 2:
            result.append({
                "event_key": f"{normalize(ev['home_team'])}|{normalize(ev['away_team'])}",
                "home":      ev["home_team"],
                "away":      ev["away_team"],
                "commence":  ev.get("commence_time", ""),
                "sport":     ev.get("sport_title", sport),
                "outcomes":  outcomes,
            })
    return result


# ─────────────────────────────────────────────────────────────
# OddsPapi — colombianas
# ─────────────────────────────────────────────────────────────

def fetch_colombian(sport_id: int) -> list[dict]:
    url = f"{ODDSPAPI_BASE}/odds"
    params = {
        "apiKey":     config.ODDSPAPI_KEY,
        "bookmakers": ",".join(config.BOOKS_COLOMBIAN.keys()),
        "sportId":    sport_id,
        "markets":    "1X2",
    }
    try:
        r = requests.get(url, params=params, timeout=config.REQUEST_TIMEOUT)
        r.raise_for_status()
        data = r.json().get("data", [])
        log.info(f"  [OddsPapi] sport {sport_id}: {len(data)} eventos")
    except requests.RequestException as e:
        log.warning(f"  [OddsPapi] Error sport {sport_id}: {e}")
        return []

    result = []
    for ev in data:
        participants = ev.get("participants", {})
        home = participants.get("home", {}).get("name", "")
        away = participants.get("away", {}).get("name", "")
        if not home or not away:
            continue

        outcomes = {}
        for bm_key, bm_label in config.BOOKS_COLOMBIAN.items():
            bm_odds = ev.get("bookmakerOdds", {}).get(bm_key, {})
            h2h = bm_odds.get("markets", {}).get("1X2") or bm_odds.get("markets", {}).get("h2h") or {}
            for outcome_name, price in h2h.items():
                if not isinstance(price, (int, float)):
                    continue
                label = {"1": home, "X": "Draw", "2": away}.get(str(outcome_name), str(outcome_name))
                if label not in outcomes or price > outcomes[label]["odd"]:
                    outcomes[label] = {"odd": float(price), "book": bm_key, "book_label": bm_label}

        if len(outcomes) >= 2:
            result.append({
                "event_key": f"{normalize(home)}|{normalize(away)}",
                "home":      home,
                "away":      away,
                "commence":  ev.get("startTime", ""),
                "sport":     f"sport_{sport_id}",
                "outcomes":  outcomes,
            })
    return result


# ─────────────────────────────────────────────────────────────
# Cruzar eventos de ambas fuentes
# ─────────────────────────────────────────────────────────────

def merge_events(intl: list, col: list, threshold=0.80) -> list[dict]:
    merged = []
    for ev_i in intl:
        for ev_c in col:
            if (similar(ev_i["home"], ev_c["home"]) >= threshold and
                    similar(ev_i["away"], ev_c["away"]) >= threshold):
                combined = dict(ev_i["outcomes"])
                for name, data in ev_c["outcomes"].items():
                    if name not in combined or data["odd"] > combined[name]["odd"]:
                        combined[name] = data
                merged.append({
                    "home":     ev_i["home"],
                    "away":     ev_i["away"],
                    "commence": ev_i["commence"] or ev_c["commence"],
                    "sport":    ev_i["sport"],
                    "outcomes": combined,
                })
    return merged


# ─────────────────────────────────────────────────────────────
# Detección de arbitraje
# ─────────────────────────────────────────────────────────────

def find_surebets(events: list[dict]) -> list[dict]:
    surebets = []
    for ev in events:
        outcomes  = ev["outcomes"]
        names     = list(outcomes.keys())
        odds_vals = [outcomes[n]["odd"] for n in names]
        books     = [outcomes[n]["book_label"] for n in names]

        if len(names) < 2:
            continue

        inv_sum = sum(1 / o for o in odds_vals)
        if inv_sum >= 1:
            continue

        profit_pct = (1 / inv_sum - 1) * 100
        if not (config.MIN_PROFIT_PCT <= profit_pct <= config.MAX_PROFIT_PCT):
            continue

        stakes     = {n: round(config.STAKE_TOTAL_COP / (outcomes[n]["odd"] * inv_sum)) for n in names}
        payout_min = min(round(stakes[n] * outcomes[n]["odd"]) for n in names)
        net_profit = payout_min - config.STAKE_TOTAL_COP

        surebets.append({
            "event":      f"{ev['home']} vs {ev['away']}",
            "sport":      ev["sport"],
            "commence":   ev["commence"],
            "outcomes":   names,
            "odds":       odds_vals,
            "bookmakers": books,
            "stakes":     [stakes[n] for n in names],
            "profit_pct": round(profit_pct, 2),
            "net_profit": net_profit,
        })
    return surebets


# ─────────────────────────────────────────────────────────────
# Telegram
# ─────────────────────────────────────────────────────────────

def send_telegram(message: str) -> bool:
    url = f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}/sendMessage"
    try:
        r = requests.post(url, json={
            "chat_id":    config.TELEGRAM_CHAT_ID,
            "text":       message,
            "parse_mode": "HTML",
        }, timeout=config.REQUEST_TIMEOUT)
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        log.error(f"Telegram error: {e}")
        return False


def format_alert(sb: dict) -> str:
    lines = ["🔔 <b>SUREBET DETECTADA</b>", "",
             f"🏟  <b>{sb['event']}</b>",
             f"🏅  {sb['sport']}"]
    try:
        dt = datetime.fromisoformat(sb["commence"].replace("Z", "+00:00"))
        lines.append(f"🕐  {dt.strftime('%d/%m %H:%M')} UTC")
    except Exception:
        pass
    lines += ["",
              f"💰  <b>Ganancia: {sb['profit_pct']}%</b>  (~${sb['net_profit']:,.0f} COP)",
              f"📦  Capital: ${config.STAKE_TOTAL_COP:,.0f} COP",
              "", "── Distribución ──"]
    for i, outcome in enumerate(sb["outcomes"]):
        lines.append(
            f"  • <b>{outcome}</b>  @{sb['odds'][i]:.2f}  "
            f"→ ${sb['stakes'][i]:,.0f}  ({sb['bookmakers'][i]})"
        )
    lines += ["", "⚠️ Verifica odds antes de apostar.",
              f"⏱  {datetime.now(timezone.utc).strftime('%H:%M UTC')}"]
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────
# Deduplicación
# ─────────────────────────────────────────────────────────────

_seen: set[str] = set()

def alert_key(sb: dict) -> str:
    return f"{sb['event']}:{'|'.join(sorted(sb['bookmakers']))}:{sb['profit_pct']}"


# ─────────────────────────────────────────────────────────────
# Main loop
# ─────────────────────────────────────────────────────────────

def run():
    log.info("🚀 Surebet Bot (híbrido Colombia) iniciado")
    send_telegram(
        "🤖 <b>Surebet Bot activo</b>\n"
        "🌍 Internacionales: William Hill · 888sport · Bwin · Betway · Codere · 1xBet\n"
        "🇨🇴 Colombianas: Betplay · Rushbet · Wplay\n"
        f"Mín. {config.MIN_PROFIT_PCT}% | ${config.STAKE_TOTAL_COP:,.0f} COP por op."
    )

    while True:
        log.info(f"── Ciclo {datetime.now(timezone.utc).strftime('%H:%M UTC')} ──")

        intl_events: list[dict] = []
        for sport in config.SPORTS_ODDSAPI:
            intl_events.extend(fetch_international(sport))
            time.sleep(0.5)

        col_events: list[dict] = []
        for sport_id in config.SPORTS_ODDSPAPI:
            col_events.extend(fetch_colombian(sport_id))
            time.sleep(0.5)

        log.info(f"Eventos — intl: {len(intl_events)} | col: {len(col_events)}")

        all_events = intl_events + col_events + merge_events(intl_events, col_events)
        surebets   = find_surebets(all_events)

        log.info(f"Surebets: {len(surebets)}")
        for sb in surebets:
            key = alert_key(sb)
            if key in _seen:
                continue
            _seen.add(key)
            send_telegram(format_alert(sb))
            log.info(f"🔔 {sb['event']} — {sb['profit_pct']}%")

        log.info(f"Esperando {config.POLL_INTERVAL_SECONDS}s…\n")
        time.sleep(config.POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    run()
