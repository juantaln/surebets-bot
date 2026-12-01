#!/usr/bin/env python3
"""
surebet_bot.py — Arbitrage alert bot (Colombia-focused)

Fuentes de odds:
  • The Odds API  → Bet365, Betsson, Codere  (internacionales)
  • OddsPapi      → Betplay, Rushbet, Wplay  (colombianas)

Detecta surebets cruzando las dos fuentes y envía alertas a Telegram.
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
# Normalización de equipos (para cruzar eventos entre APIs)
# ─────────────────────────────────────────────────────────────

def normalize(name: str) -> str:
    return name.lower().strip()

def similar(a: str, b: str) -> float:
    return SequenceMatcher(None, normalize(a), normalize(b)).ratio()


# ─────────────────────────────────────────────────────────────
# The Odds API — internacionales
# ─────────────────────────────────────────────────────────────

def fetch_international(sport: str) -> list[dict]:
    """
    Retorna lista de eventos con estructura normalizada:
    {
      "event_key": "home|away",
      "home": str, "away": str,
      "commence": str,
      "sport": str,
      "outcomes": {outcome_name: {"odd": float, "book": str, "book_label": str}}
    }
    """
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
                continue   # descarta cualquier casa no listada (Unibet, Betfair, etc.)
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
                "source":    "oddsapi",
            })
    return result


# ─────────────────────────────────────────────────────────────
# OddsPapi — colombianas
# ─────────────────────────────────────────────────────────────

def fetch_colombian(sport_id: int) -> list[dict]:
    """
    Flujo OddsPapi correcto:
      1. GET /tournaments?sportId=X  → lista de torneos
      2. GET /fixtures?tournamentId=Y → lista de partidos
      3. GET /odds?fixtureId=Z        → odds por partido
    """
    # 1) Torneos del deporte
    try:
        r = requests.get(
            f"{ODDSPAPI_BASE}/tournaments",
            params={"apiKey": config.ODDSPAPI_KEY, "sportId": sport_id},
            timeout=config.REQUEST_TIMEOUT,
        )
        r.raise_for_status()
        tournaments = r.json() if isinstance(r.json(), list) else r.json().get("data", [])
        log.info(f"  [OddsPapi] sport {sport_id}: {len(tournaments)} torneos")
    except requests.RequestException as e:
        log.warning(f"  [OddsPapi] Error torneos sport {sport_id}: {e}")
        return []

    result = []
    for t in tournaments[:10]:   # máx 10 torneos para no agotar quota
        t_id = t.get("tournamentId") or t.get("id")
        if not t_id:
            continue

        # 2) Fixtures del torneo
        try:
            r = requests.get(
                f"{ODDSPAPI_BASE}/fixtures",
                params={"apiKey": config.ODDSPAPI_KEY, "tournamentId": t_id},
                timeout=config.REQUEST_TIMEOUT,
            )
            r.raise_for_status()
            fixtures = r.json() if isinstance(r.json(), list) else r.json().get("data", [])
        except requests.RequestException:
            continue

        for fx in fixtures[:20]:   # máx 20 partidos por torneo
            fx_id = fx.get("fixtureId") or fx.get("id")
            home  = (fx.get("participant1Name") or fx.get("home", {}).get("name", "") or
                     fx.get("participants", {}).get("home", {}).get("name", ""))
            away  = (fx.get("participant2Name") or fx.get("away", {}).get("name", "") or
                     fx.get("participants", {}).get("away", {}).get("name", ""))
            if not fx_id or not home or not away:
                continue

            # 3) Odds del fixture
            try:
                r = requests.get(
                    f"{ODDSPAPI_BASE}/odds",
                    params={
                        "apiKey":      config.ODDSPAPI_KEY,
                        "fixtureId":   fx_id,
                        "bookmakers":  ",".join(config.BOOKS_COLOMBIAN.keys()),
                    },
                    timeout=config.REQUEST_TIMEOUT,
                )
                r.raise_for_status()
                odds_data = r.json() if isinstance(r.json(), list) else r.json().get("data", [])
            except requests.RequestException:
                continue

            outcomes = {}
            # odds_data puede ser lista de {bookmaker, markets} o dict keyed por bm
            if isinstance(odds_data, dict):
                items = [{"bookmaker": k, **v} for k, v in odds_data.items()]
            else:
                items = odds_data

            for item in items:
                bm_key = item.get("bookmaker", item.get("bookmakerSlug", ""))
                if bm_key not in config.BOOKS_COLOMBIAN:
                    continue
                bm_label = config.BOOKS_COLOMBIAN[bm_key]
                markets = item.get("markets", item.get("odds", {}))
                h2h = (markets.get("1X2") or markets.get("h2h") or
                       markets.get("moneyline") or {})
                if isinstance(h2h, dict):
                    h2h_items = h2h.items()
                elif isinstance(h2h, list):
                    h2h_items = [(o.get("name", o.get("outcome")), o.get("price", o.get("odd")))
                                 for o in h2h]
                else:
                    continue

                for outcome_name, price in h2h_items:
                    if not isinstance(price, (int, float)):
                        continue
                    label = {"1": home, "X": "Draw", "2": away}.get(
                        str(outcome_name), str(outcome_name)
                    )
                    if label not in outcomes or price > outcomes[label]["odd"]:
                        outcomes[label] = {
                            "odd": float(price),
                            "book": bm_key,
                            "book_label": bm_label,
                        }

            if len(outcomes) >= 2:
                result.append({
                    "event_key": f"{normalize(home)}|{normalize(away)}",
                    "home":      home,
                    "away":      away,
                    "commence":  fx.get("startTime", fx.get("commenceTime", "")),
                    "sport":     f"sport_{sport_id}",
                    "outcomes":  outcomes,
                    "source":    "oddspapi",
                })
            time.sleep(0.3)   # respetar rate limit

    log.info(f"  [OddsPapi] sport {sport_id}: {len(result)} eventos con odds colombianas")
    return result


# ─────────────────────────────────────────────────────────────
# Cruzar eventos de ambas fuentes
# ─────────────────────────────────────────────────────────────

def merge_events(intl_events: list, col_events: list, threshold=0.80) -> list[dict]:
    """
    Cruza eventos por similitud de nombre de equipos.
    Retorna lista de eventos merged con outcomes de ambas fuentes.
    """
    merged = []
    for ev_i in intl_events:
        home_i, away_i = ev_i["home"], ev_i["away"]
        for ev_c in col_events:
            home_c, away_c = ev_c["home"], ev_c["away"]
            sim_h = similar(home_i, home_c)
            sim_a = similar(away_i, away_c)
            if sim_h >= threshold and sim_a >= threshold:
                # fusionar outcomes tomando el mejor odd por resultado
                combined = dict(ev_i["outcomes"])
                for name, data in ev_c["outcomes"].items():
                    if name not in combined or data["odd"] > combined[name]["odd"]:
                        combined[name] = data
                merged.append({
                    "home":     home_i,
                    "away":     away_i,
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
        outcomes   = ev["outcomes"]
        names      = list(outcomes.keys())
        odds_vals  = [outcomes[n]["odd"] for n in names]
        books      = [outcomes[n]["book_label"] for n in names]

        if len(names) < 2:
            continue

        inv_sum = sum(1 / o for o in odds_vals)
        if inv_sum >= 1:
            continue

        profit_pct = (1 / inv_sum - 1) * 100
        if not (config.MIN_PROFIT_PCT <= profit_pct <= config.MAX_PROFIT_PCT):
            continue

        stake_total = config.STAKE_TOTAL_COP
        stakes = {n: round(stake_total / (outcomes[n]["odd"] * inv_sum)) for n in names}
        payout_min = min(round(stakes[n] * outcomes[n]["odd"]) for n in names)
        net_profit = payout_min - stake_total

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
            "stake_total": stake_total,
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
    lines = ["🔔 <b>SUREBET DETECTADA</b>", ""]
    lines.append(f"🏟  <b>{sb['event']}</b>")
    lines.append(f"🏅  {sb['sport']}")
    try:
        dt = datetime.fromisoformat(sb["commence"].replace("Z", "+00:00"))
        lines.append(f"🕐  {dt.strftime('%d/%m %H:%M')} UTC")
    except Exception:
        pass
    lines += [
        "",
        f"💰  <b>Ganancia: {sb['profit_pct']}%</b>  (~${sb['net_profit']:,.0f} COP)",
        f"📦  Capital: ${sb['stake_total']:,.0f} COP",
        "",
        "── Distribución ──",
    ]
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
    books = "|".join(sorted(sb["bookmakers"]))
    return f"{sb['event']}:{books}:{sb['profit_pct']}"


# ─────────────────────────────────────────────────────────────
# Main loop
# ─────────────────────────────────────────────────────────────

def run():
    log.info("🚀 Surebet Bot (híbrido Colombia) iniciado")
    intl_names = " · ".join(config.BOOKS_INTERNATIONAL.values())
    col_names  = " · ".join(config.BOOKS_COLOMBIAN.values())
    send_telegram(
        "🤖 <b>Surebet Bot activo</b>\n"
        f"🌍 Internacionales: {intl_names}\n"
        f"🇨🇴 Colombianas: {col_names}\n"
        f"Mín. {config.MIN_PROFIT_PCT}% | "
        f"${config.STAKE_TOTAL_COP:,.0f} COP por op."
    )

    while True:
        log.info(f"── Ciclo {datetime.now(timezone.utc).strftime('%H:%M UTC')} ──")

        # 1) Fetch internacionales
        intl_events: list[dict] = []
        for sport in config.SPORTS_ODDSAPI:
            intl_events.extend(fetch_international(sport))
            time.sleep(0.5)

        # 2) Fetch colombianas
        col_events: list[dict] = []
        for sport_id in config.SPORTS_ODDSPAPI:
            col_events.extend(fetch_colombian(sport_id))
            time.sleep(0.5)

        log.info(f"Eventos — internacionales: {len(intl_events)} | colombianos: {len(col_events)}")

        # 3) Cruzar y detectar
        merged   = merge_events(intl_events, col_events)
        # También detectar dentro de cada fuente por separado
        all_events = intl_events + col_events + merged
        surebets = find_surebets(all_events)

        log.info(f"Surebets detectadas: {len(surebets)}")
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
