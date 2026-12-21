#!/usr/bin/env python3
# github_scanner.py — адаптер v7.2-fix2 для GitHub Actions + волейбольные сеты — cool-v7.2-actions-fix2
# Один прогон = один цикл сканера: fetch -> фильтр v2.1 + теннисные отсеки ->
# Telegram-пуш -> state/pace_base сохраняются в репозиторий.
import os
import sys
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("v7", os.path.join(HERE, "scores_trends_bot_v7_0.py"))
v7 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v7)

STATE = os.path.join(HERE, "state.json")

VB_SETS = os.path.join(HERE, "volleyball_sets.json")
import json
import urllib.request
import urllib.error
from datetime import datetime, timezone

SOF_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Accept": "application/json, */*",
    "Referer": "https://www.sofascore.com/",
    "Origin": "https://www.sofascore.com",
}

def _sof_get(url, timeout=15):
    req = urllib.request.Request(url, headers=SOF_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))

def collect_volleyball_sets():
    """SofaScore live-волейбол: фиксируем завершённые сеты каждого live-матча.
    volleyball_sets.json накапливается между запусками Actions: сет-счёты, деуз-флаг.
    Любая ошибка источника не роняет основной цикл сканера."""
    added = 0
    try:
        live = _sof_get("https://api.sofascore.com/api/v1/sport/volleyball/events/live").get("events", [])
    except Exception as e:
        print("[vb] live-feed недоступен:", type(e).__name__, str(e)[:80])
        return 0
    try:
        store = v7.load_json(VB_SETS, {}) or {}
    except Exception:
        store = {}
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for ev in live:
        try:
            eid = ev["id"]
            mrec = store.get(str(eid))
            if mrec is None:
                t = ev.get("tournament") or {}
                mrec = {
                    "teams": f"{ev['homeTeam']['name']} - {ev['awayTeam']['name']}",
                    "tournament": (t.get("name") or ""),
                    "category": (t.get("category") or {}).get("name") if isinstance(t, dict) else "",
                    "start_ts": ev.get("startTimestamp"),
                    "first_seen": now_iso,
                    "last_seen": now_iso,
                    "sets": {},
                }
                store[str(eid)] = mrec
            mrec["last_seen"] = now_iso
            if (ev.get("status") or {}).get("type") == "finished":
                mrec["status"] = "finished"
            inc = _sof_get(f"https://api.sofascore.com/api/v1/event/{eid}/incidents").get("incidents", [])
            for it in inc:
                if it.get("incidentType") != "period" or it.get("isLive"):
                    continue
                h, a = it.get("homeScore"), it.get("awayScore")
                if h is None or a is None:
                    continue
                key = str(it.get("period") or f"set{len(mrec['sets'])+1}")
                if key in mrec["sets"]:
                    continue
                mrec["sets"][key] = {
                    "home": h, "away": a,
                    "total": h + a,
                    "deuce": max(h, a) > 25,
                    "captured": now_iso,
                }
                added += 1
        except Exception as e:
            print("[vb] match error:", type(e).__name__, str(e)[:80])
            continue
    v7.save_json(VB_SETS, store)
    total_sets = sum(len(m.get("sets", {})) for m in store.values())
    print(f"[vb] матчей в базе: {len(store)} | новых сетов: {added} | всего сетов: {total_sets}")
    return added

token = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
cfg = {
    "telegram_token": token,
    "telegram_chat_id": (os.environ.get("TELEGRAM_CHAT_ID") or "").strip(),
    "dry_run": not bool(token),
    "interval_seconds": 180,
    "min_odd": 1.6,
    "max_odd": 2.0,
    "max_age_minutes": 20,
    "series_min": 8,
    "sports": [],
    "max_messages_per_cycle": 3,
    "max_other_per_cycle": 0,
    "max_verify_per_cycle": 4,
}

print("[start] cool-v7.2-actions-fix2 single cycle, dry_run =", cfg["dry_run"])
try:
    collect_volleyball_sets()
except Exception as e:
    print("[vb] сборщик падение (не критично):", type(e).__name__, str(e)[:120])
state = v7.load_json(STATE, {})
try:
    ok = v7.run_cycle(cfg, state, cfg["dry_run"])
except Exception as e:
    print("[fatal] необработанное исключение цикла:", type(e).__name__, str(e)[:200])
    ok = False
v7.save_json(STATE, state)
print("[done] ok =", ok)
sys.exit(0)
