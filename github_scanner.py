#!/usr/bin/env python3
# github_scanner.py — адаптер v7.0 для GitHub Actions — cool-v7.0-actions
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
    "max_other_per_cycle": 1,
    "max_verify_per_cycle": 4,
}

print("[start] cool-v7.0-actions single cycle, dry_run =", cfg["dry_run"])
state = v7.load_json(STATE, {})
try:
    ok = v7.run_cycle(cfg, state, cfg["dry_run"])
except Exception as e:
    print("[fatal] необработанное исключение цикла:", type(e).__name__, str(e)[:200])
    ok = False
v7.save_json(STATE, state)
print("[done] ok =", ok)
sys.exit(0)
