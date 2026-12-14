#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Scores24 Live Trends → Telegram. Версия 7.0 (2026-12-12), маркер: cool-v7.0

v7.0 = объединённый конвейер (one-bot), один процесс, один fetch в цикле:
  - тренды всех видов (v6.2.3-логика, без изменений);
  - теннисный профиль «лидер сета» (v6.3.1): table-tennis/tennis/volleyball —
    окно кэфа 1.40-2.05, отсеки закрытых сетов и «счёт против триггера»;
  - сбор базы темпов (v6.3): снапшоты каждые 10 мин в pace_base.json
    из тех же данных fetch — без второго запроса к фиду.
State общий: state.json (счётчики v6.2.3 сохраняются), база: pace_base.json.

v6.2 = v6.1 + главный рычаг реализуемости:
  10) приоритет свежерождённых строк: шлём только тренды возрастом ≤ max_age_minutes
      (по created_at; по умолчанию 20 мин). Поздние строки идут в счётчик «поздних».
  11) детект «счёт открыт»: триггеры «счёт (тайма/матча) открыт» и «X забивает
      в N-м тайме» без числовой линии при счёте периода ≠ 0:0 — рынок исполнен.
  12) slug-аномалии: дата slug отличается от сегодняшней более чем на день → фантом;
      дата slug = завтра (сдвиг часового пояса) → не фантом, пометка «TZ» в сообщении.
  13) Sofascore-верификатор: перед отправкой кандидат проверяется на api.sofascore.com —
      живой счёт, углы и жёлтые карточки прикладываются к сообщению; если сервер недоступен —
      fail-open (кандидат не блокируется). Кэш 120 с.
  14) интервал по умолчанию 180 с (минимум 180).
  15) v6.2.1-fix: статус «Перерыв»/«2-й тайм» при отсутствии type 1/2 в
      result_scores (soccer) теперь даёт стадию 1 — рынки завершённого тайма
      отсекаются, рынки 2-го тайма остаются живыми.
  16) v6.2.2: в пуше строка «🎯 Вердикт: …» — берём/не берём с юнитом по классу
      рынка: математические статистические строки (углы/ЖК/фолы/ауты, серия
      >=8) → 1 юнита; матчевый тотал голов при поздней стадии → НЕ берём;
      чужая серия → пометка «не входить»; остальное → 0.5 юнита + чек-лист.
  17) v6.2.3: отсек «кэф разбит» — prediction.live_value vs initial_live_value
      (prediction может быть списком): сдвиг более 15% в любую сторону → строка
      мертва (кейс Альмерия 1.92→4.80 при «исполнимом» рынке), счётчик «разбитых».

Остальное v6.1 без изменений:
  дедуп «матч+рынок» (по trend id) с повтором при сдвиге кэфа ≥5%;
  честная закрытость половин/периодов; «факт против рынка»; «чужая серия» (лимит 1/цикл);
  приоритет матчевых рынков; счётчик реализуемости; авто-паузы.

Фильтр (v2.1): кэф в окне [min_odd; max_odd]; матч не завершён; стадия ≤ 2;
серия ≥ series_min ИЛИ (X из Y, Y в [8..14], X/Y ≥ 0.8); рост кэфа >15% = пропуск;
факт поддерживает рынок по знаку; рынок не исполнен по счёту; строка свежая.

Запуск:
  1) Telegram: @BotFather → /newbot → токен в config.json
  2) python scores_trends_bot_v6_2_3.py --setup  → покажет chat_id
  3) config.json: dry_run=false, interval_seconds=180
  4) python scores_trends_bot_v6_2_3.py          (фон: nohup python3 ... &)

Проверка без отправки: python scores_trends_bot_v6_2_3.py --once --dry-run
"""

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone

BASE_URL = "https://scores24.live/rapi/live-trends?lang=ru"
SF_BASE = "https://api.sofascore.com/api/v1"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
STATE_PATH = os.path.join(HERE, "state.json")

SPORT_RU = {
    "table-tennis": "настольный теннис", "soccer": "футбол", "basketball": "баскетбол",
    "tennis": "теннис", "volleyball": "волейбол", "ice-hockey": "хоккей",
    "handball": "гандбол", "dota2": "Dota 2", "lol": "League of Legends",
}
SF_SPORT = {"soccer": "football", "basketball": "basketball", "tennis": "tennis",
            "volleyball": "volleyball", "ice-hockey": "ice-hockey", "handball": "handball"}

SERIES_RU = re.compile(r"(\d+)\s*из\s*(\d+)")
SERIES_EN = re.compile(r"(\d+)\s+of\s+last\s+(\d+)")

PERIOD_NUM = re.compile(r"(\d)\s*[-–]?\s*(?:й|м|го|ое|ом)?\s*(парти|сет|тайм|период|четверт|половин)")
PERIOD_WORD = re.compile(r"(перв|втор|трет|четв|пят)\w*\s*(тайм|период|четверт|половин|парти|сет)")

NEG_ACTION = re.compile(r"не\s+(?:заб|пропусти|выигр|отдаёт|набир)", re.I)
PERIOD_WORDS = re.compile(r"тайм|период|четверт|половин|парти|сет|гейм")
SCORE_OPEN = re.compile(r"сч[её]т\s+(?:матча\s+)?(?:в\s+)?(?:1|2|3|4|перв|втор|трет|четв)\S*\s*(?:тайм|период|четверт|половин)?\S*\s+открыт", re.I)
SCORE_OPEN_ANY = re.compile(r"сч[её]т\s+(?:матча\s+)?открыт", re.I)
SCORE_PERIOD = re.compile(r"сч[её]т\s+([1-9])\S*\s+(?:тайм|период|четверт|половин|парти|сет)", re.I)
SCORE_MATCH = re.compile(r"сч[её]т\s+матча", re.I)
GOAL_IN_PERIOD = re.compile(r"(забива(?:ет|ет|ют))\s+(?:больше\s)?(?:в\s+)?([1-9])\S*\s*(?:тайм|период|четверт|половин|парти|сет)", re.I)
HAS_LINE = re.compile(r"больше\s+\d+(?:[.,]\d+)?|меньше\s+\d+(?:[.,]\d+)?")


# ---------- служебное ----------

def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj):
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError as e:
        print("[state] не удалось сохранить состояние:", str(e)[:120])


def http_get_json(url, timeout=25, headers_extra=None):
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
        "Referer": "https://scores24.live/ru/trends/live",
        "Cache-Control": "no-cache",
    }
    if headers_extra:
        headers.update(headers_extra)
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def tg_send(cfg, text):
    token = (cfg.get("telegram_token") or "").strip()
    chat = (cfg.get("telegram_chat_id") or "").strip()
    if not token or not chat:
        print("[tg] нет telegram_token или telegram_chat_id — сообщение не отправлено:")
        print(text)
        print("-" * 60)
        return False
    url = "https://api.telegram.org/bot" + token + "/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat,
        "text": text,
        "disable_web_page_preview": "true",
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                json.loads(r.read().decode("utf-8"))
            return True
        except Exception as e:
            print(f"[tg] попытка {attempt + 1}/3 не удалась:", type(e).__name__, str(e)[:120])
            if attempt < 2:
                time.sleep(3)
    print("[tg] отправка не удалась после 3 попыток")
    return False


# ---------- email-дубль (необязательный канал) ----------

def email_send(cfg, text):
    host = (cfg.get("email_host") or "").strip()
    user = (cfg.get("email_user") or "").strip()
    pwd = (cfg.get("email_pass") or "").strip()
    to = (cfg.get("email_to") or "").strip()
    if not (host and user and pwd and to):
        return False
    import smtplib
    from email.message import EmailMessage
    try:
        m = EmailMessage()
        m["From"] = user
        m["To"] = to
        m["Subject"] = "Scores24: кандидат"
        m.set_content(text)
        port = int(cfg.get("email_port") or 465)
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20) as s:
                s.login(user, pwd)
                s.send_message(m)
        else:
            with smtplib.SMTP(host, port, timeout=20) as s:
                s.starttls()
                s.login(user, pwd)
                s.send_message(m)
        print("[email] дубль отправлен:", to)
        return True
    except Exception as e:
        print("[email] ошибка:", type(e).__name__, str(e)[:120])
        return False


# ---------- разбор строки тренда ----------

def best_series(texts):
    """(X, Y, описание) лучшей серии в наборе текстов."""
    best = (0, 0, "")
    for t in texts:
        m = SERIES_RU.search(t) or SERIES_EN.search(t)
        if not m:
            continue
        x, y = int(m.group(1)), int(m.group(2))
        if y < 3 or x > y:
            continue
        key = (x, -y)
        if key > (best[0], -best[1]):
            best = (x, y, t.strip())
    return best


def match_stage(mt):
    """(стадия, описание, есть_ли_время_на_вход)."""
    if mt.get("is_finished") or not mt.get("is_live"):
        return 99, "матч не идёт", False
    rs = mt.get("result_scores") or []
    parts = [r for r in rs if re.fullmatch(r"[1-9]", (r.get("type") or ""))]
    n = len(parts)
    score = (mt.get("result_score") or "0:0")
    equal = score.split(":")[0] == score.split(":")[1]
    st_name = ((mt.get("status") or {}).get("name") or "")
    if n == 0:
        # v6.2.1-fix: в soccer у result_scores нет type 1/2 — «Перерыв» и
        # «2-й тайм» давали n=0, и рынок завершённого 1-го тайма считался
        # живым (баг Вехдат/Подбескидзе). Теперь это стадия 1: рынки 1-го
        # тайма отсекаются, рынки 2-го тайма остаются живыми.
        if st_name in ("Перерыв", "2-й тайм"):
            return 1, "1-й тайм завершён (перерыв / 2-й тайм)", True
        return 0, "старт / первый тайм", True
    if st_name == "Перерыв" and n == 1:
        return 1, "перерыв после 1-го периода — рынки 1-го закрыты", True
    if n == 1:
        return 1, "1-я партия/период идёт" if not equal else "после 1-й при равном счёте", True
    if n == 2:
        return 2, ("2-я партия/период идёт" if not equal
                   else "перерыв после 2-й при равном счёте"), True
    return n, f"{n}-я и глубже — уже поздно", False


def odds_from(group):
    vals = []
    for l in (group.get("lines") or []):
        v = l.get("odd_live")
        if isinstance(v, (int, float)) and v > 1:
            vals.append(v)
    if not vals:
        return None, None, 0
    return min(vals), max(vals), len(vals)


def trend_age_min(created_at):
    """Возраст строки тренда в минутах (по created_at, UTC) или None."""
    try:
        dt = datetime.strptime((created_at or "")[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        return round((datetime.now(timezone.utc) - dt).total_seconds() / 60)
    except Exception:
        return None


# ---------- периоды, окно и исполненность ----------

def market_period(trigger):
    """(номер, слово) периода в триггере или (None, None) — матчевый рынок."""
    t = (trigger or "").lower()
    m = PERIOD_NUM.search(t)
    if m:
        return int(m.group(1)), m.group(2)
    m = PERIOD_WORD.search(t)
    if m:
        return {"перв": 1, "втор": 2, "трет": 3, "четв": 4, "пят": 5}[m.group(1)], m.group(2)
    return None, None


def market_alive(trigger, stage):
    """v6-п.2: жив ли рынок на текущей стадии."""
    n, kind = market_period(trigger)
    if not n:
        return True, False
    if "половин" in (kind or ""):
        return stage < 2 * n, True
    return stage <= n - 1, True


def _parse_score(s):
    try:
        a, b = str(s).split(":")
        return int(a), int(b)
    except Exception:
        return None


def _period_total(mt, n, kind):
    """Сумма очков/голов периода N; для половин — диапазона 2(N-1)..2N-1."""
    rs = mt.get("result_scores") or []
    if not rs:
        return None
    parts = rs[:-1] if len(rs) >= 2 else rs
    if "половин" in (kind or ""):
        idx = list(range(2 * (n - 1), 2 * n))
    else:
        idx = [n - 1]
    if idx[-1] >= len(parts):
        return None
    total = 0
    for j in idx:
        p = _parse_score((parts[j] or {}).get("value"))
        if p is None:
            return None
        total += p[0] + p[1]
    return total


def match_total_score(mt):
    try:
        a, b = str(mt.get("result_score") or "0:0").split(":")
        return int(a), int(b)
    except Exception:
        return None


def market_fulfilled(trigger, mt):
    """v6.1-п.8 + v6.2-п.11: рынок исполнен по счёту?
    - «забьёт/пропускает первым» при счёте не 0:0 → исполнен;
    - «счёт N-го тайма открыт» при счёте периода ≠ 0:0 → исполнен;
    - «счёт матча открыт» при счёте матча ≠ 0:0 → исполнен;
    - «X забивает в N-м тайме» без числовой линии при счёте периода ≠ 0:0 → исполнен;
    - «тотал N-го периода больше X» при сумме счёта периода уже > X → исполнен.
    ТМ по счёту не проверяется. Fail-open: не сумели распарсить — не помечаем."""
    t = (trigger or "").lower()

    if re.search(r"(?:забива(?:ет|ет)|пропускает|забь[её]т)\s+первым", t):
        sc = match_total_score(mt)
        if sc is not None and (sc[0] != 0 or sc[1] != 0):
            return True, "первый гол уже забит (счёт не 0:0)"

    m = SCORE_PERIOD.search(t)
    if m:
        n, kind = int(m.group(1)), "тайм"
        tot = _period_total(mt, n, kind)
        if tot is not None and tot > 0:
            return True, f"счёт {n}-го тайма уже {tot} — «открыт» исполнен"
    if SCORE_OPEN_ANY.search(t) or SCORE_OPEN.search(t):
        if SCORE_MATCH.search(t) or not SCORE_PERIOD.search(t):
            sc = match_total_score(mt)
            if sc is not None and (sc[0] != 0 or sc[1] != 0):
                return True, "счёт матча уже открыт"

    m = GOAL_IN_PERIOD.search(t)
    if m and not HAS_LINE.search(t):
        n, kind = int(m.group(2)), "тайм"
        tot = _period_total(mt, n, kind)
        if tot is not None and tot > 0:
            return True, f"гол в {n}-м тайме уже есть ({tot})"

    n, kind = market_period(trigger)
    if not n:
        return False, ""
    tot = _period_total(mt, n, kind)
    if tot is None:
        return False, ""
    m = re.search(r"больше\s+(\d+(?:[.,]\d+)?)", t)
    if not m:
        return False, ""
    try:
        x = float(m.group(1).replace(",", "."))
    except ValueError:
        return False, ""
    if tot > x:
        return True, f"счёт периода уже {tot} больше линии {x}"
    return False, ""


def fact_direction_ok(trigger, fact_text):
    """v6-п.3: «факт против рынка» — знак действия противоположен рынку."""
    t = (trigger or "").lower()
    f = (fact_text or "").lower()
    if not f:
        return True
    return bool(NEG_ACTION.search(t)) == bool(NEG_ACTION.search(f))


def is_other_series(trigger, fact_text):
    """v6-п.4: рынок про период, а факт без упоминания периода."""
    n, _ = market_period(trigger)
    if not n:
        return False
    return not bool(PERIOD_WORDS.search((fact_text or "").lower()))


# ---------- v6.2: slug-аномалии ----------

def slug_day_offset(slug):
    """Сколько дней между датой slug и сегодня (None — не распарсить).
    Возвращает оффсет в днях: -1 = вчера, 0 = сегодня, 1 = завтра (TZ-сдвиг)."""
    parts = (slug or "").split("-")
    try:
        if parts[0].isdigit() and len(parts[0]) == 4:
            d = date(int(parts[0]), int(parts[1]), int(parts[2]))
        elif len(parts) >= 3 and parts[0].isdigit() and len(parts[0]) == 2:
            d = date(int(parts[2]), int(parts[1]), int(parts[0]))
        else:
            return None
        return (d - date.today()).days
    except Exception:
        return None


# ---------- v6.2: Sofascore-верификатор ----------

def sf_get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "application/json, */*",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
        "Referer": "https://www.sofascore.com/",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def sf_find_event(mt):
    """Ищем матч на Sofascore по slug первой команды. Возврат: event-id или None."""
    teams = mt.get("teams") or []
    if not teams:
        return None
    sport = SF_SPORT.get(mt.get("sport_slug") or "")
    if not sport:
        return None
    query = teams[0].get("slug") or ""
    if not query:
        return None
    try:
        data = sf_get_json(SF_BASE + "/search/events?q=" + urllib.parse.quote(query))
    except Exception:
        return None
    results = data.get("results") or []
    for r in results:
        ent = r.get("entity") or {}
        if not isinstance(ent, dict) or "homeTeam" not in ent:
            continue
        if (ent.get("sport") or {}).get("slug") != sport:
            continue
        home = _norm(((ent.get("homeTeam") or {}).get("slug"))
                     or _norm((ent.get("homeTeam") or {}).get("name")))
        away = _norm(((ent.get("awayTeam") or {}).get("slug"))
                     or _norm((ent.get("awayTeam") or {}).get("name")))
        target0 = _norm(teams[0].get("slug") or teams[0].get("name"))
        target1 = _norm(teams[1].get("slug") or teams[1].get("name")) if len(teams) > 1 else ""
        pair = {home, away}
        if target0 in pair and (not target1 or target1 in pair):
            return ent
    return None


def sf_live_facts(mt, state):
    """Счёт/углы/ЖК с Sofascore; кэш 120 с; любой сбой — fail-open (None)."""
    cache = state.setdefault("sf_cache", {})
    mid = str(mt.get("id") or "")
    now = int(time.time())
    hit = cache.get(mid)
    if hit and now - hit.get("ts", 0) < 120:
        return hit.get("facts")
    facts = None
    try:
        ev = sf_find_event(mt)
        if ev is not None:
            eid = ev.get("id")
            hs, as_ = ev.get("homeScore") or {}, ev.get("awayScore") or {}
            facts = {
                "score": f"{hs.get('current','?')}:{as_.get('current','?')}",
                "status": ((ev.get("status") or {}).get("type") or "?"),
            }
            try:
                st = sf_get_json(f"{SF_BASE}/event/{eid}/statistics")
                for period in (st.get("statistics") or []):
                    p = period.get("period") or "ALL"
                    for grp in (period.get("groups") or []):
                        for item in (grp.get("statisticsItems") or []):
                            nm = (item.get("name") or "").lower()
                            if "corner" in nm:
                                facts.setdefault("corners", {})[p] = (item.get("home"), item.get("away"))
                            elif "yellow" in nm:
                                facts.setdefault("yellow", {})[p] = (item.get("home"), item.get("away"))
            except Exception:
                pass
    except Exception:
        facts = None
    cache[mid] = {"ts": now, "facts": facts}
    if len(cache) > 400:
        for k in list(cache)[:len(cache) - 400]:
            del cache[k]
    return facts


def sf_facts_label(facts):
    if not facts:
        return ""
    parts = [f"счёт {facts.get('score','?')}"]
    corners = facts.get("corners") or {}
    if corners:
        c_all = corners.get("ALL")
        if c_all:
            parts.append(f"углы {c_all[0]}:{c_all[1]}")
        c1 = corners.get("1ST") or corners.get("1st")
        if c1:
            parts.append(f"углы 1Т {c1[0]}:{c1[1]}")
    yellow = facts.get("yellow") or {}
    y_all = yellow.get("ALL")
    if y_all:
        parts.append(f"ЖК {y_all[0]}:{y_all[1]}")
    return " • ".join(parts)


# ---------- сообщение ----------

STAT_RE = re.compile(r"\b(?:углов|карточ|аутов|фолов|офсайд|ударов|в створ|от ворот)")


def verdict(trigger, series, stage_label):
    """v6.2.2: вердикт прямо в пуше — ориентир для входа.
    Финальное решение всегда за чек-листом: рынок жив? кэф ±10%? класс чист?"""
    t = (trigger or "").lower()
    stat = bool(STAT_RE.search(t))
    total_goal = ("тотал" in t) and not stat
    match_total = total_goal and not PERIOD_NUM.search(t)
    late = bool(stage_label) and any(
        w in stage_label.lower() for w in ("перерыв", "2-й", "2ой", "2-ой", "3-й", "4-й", "5-й"))
    x, y, _fact = series
    if match_total and late:
        return "⛔️ НЕ берём: матчевый тотал голов при поздней стадии — кэф уже съеден"
    if (not stat) and late and ("заверш" in t or "без голов" in t):
        return "⛔️ НЕ берём: рынок завершённого тайма — съеденный кэф"
    if match_total:
        return "⚠️ Тотал голов: максимум 0.5 юнита и проверка у Алисы (риск съеденного кэфа)"
    if stat and x >= 8:
        return "✅ БЕРЁМ 1 юнита — математическая статистическая строка"
    if stat:
        return "✅ БЕРЁМ 0.5 юнита — статистическая строка"
    return "✅ БЕРЁМ 0.5 юнита — пройди чек-лист: рынок жив? кэф ±10%? класс чист?"


def build_message(cfg, mt, trigger, series, odd, nbooks, stage_label, window_label,
                  age_min=None, tz_shift=False, sf_label="", other=False):
    sport = SPORT_RU.get(mt.get("sport_slug") or "", mt.get("sport_slug") or "?")
    teams = " — ".join((t.get("name") or "?") for t in (mt.get("teams") or []))
    league = mt.get("unique_tournament_name") or ""
    score = mt.get("result_score") or "—"
    x, y, fact_text = series
    lines = [
        "🔔 <b>Кандидат (v6.2.3)</b>",
        "",
        f"🏟 <b>{teams}</b> — {score}",
        f"📆 {sport}" + (f" • {league}" if league else ""),
        f"⏱ Стадия: {stage_label}",
    ]
    if age_min is not None:
        lines.append(f"🕒 Возраст строки: {age_min} мин")
    if tz_shift:
        lines.append("🌐 Дата slug сдвинута на завтра (часовой пояс) — матч реальный")
    lines.append("")
    lines.append(f"📌 Рынок: {trigger}")
    if window_label:
        lines.append(f"🪟 Окно: {window_label}")
    if fact_text:
        lines.append(f"📊 Серия {x} из {y}: {fact_text}")
    if sf_label:
        lines.append(f"🛰 Sofascore: {sf_label}")
    lines.append(f"💰 Кэф: {odd:.2f} (линий: {nbooks})")
    slug = mt.get("slug") or ""
    if slug:
        lines.append("")
        lines.append(f"🔗 https://scores24.live/ru/match/{slug}")
    lines.append("")
    lines.append("")
    if other:
        lines.append("🎯 Вердикт: ⚠️ чужая серия — не входить (справочно)")
    else:
        lines.append(f"🎯 Вердикт: {verdict(trigger, series, stage_label)}")
    lines.append("⚠️ Вход валиден при кэфе в пределах ±10% и том же ходе матча.")
    return "\n".join(lines)



# ---------- v7.0: теннисный профиль «лидер сета» (из v6.3.1) ----------

SPORTS_TENNIS = ("table-tennis", "tennis", "volleyball")
TENNIS_WINDOW = (1.40, 2.05)
PERIOD_SET = re.compile(r"(\d)\s*[-\u2013]?\s*(?:й|м|го|ое|ом)?\s*(?:сет|парти|тайм|период|половин)")


def tennis_set_scores(mt):
    out = []
    for r in (mt.get("result_scores") or []):
        if re.fullmatch(r"[1-9]", (r.get("type") or "")):
            try:
                a, b = (r.get("value") or "0:0").split(":")
                out.append((int(a), int(b)))
            except Exception:
                pass
    return out


def tennis_leader_idx(scores):
    a = sum(s[0] for s in scores)
    b = sum(s[1] for s in scores)
    return 0 if a > b else (1 if b > a else None)


def tennis_team_idx(mt, trigger):
    t = (trigger or "").lower()
    for i, tm in enumerate(mt.get("teams") or []):
        name = (tm.get("name") or "").lower()
        if name and name in t:
            return i
    return None


def tennis_check(trigger, mt):
    """v7.0: отсеки теннисного профиля (v6.3.1) для видов table-tennis/tennis/volleyball.
    Возврат (True, "") — строка жива; (False, причина) — мертва.
    Проверки: закрытые сеты (рынок N-го сета при завершённых >= N) и
    «счёт против триггера» для лидер-рынков (уступает/побеждает/лидирует)."""
    t = (trigger or "").lower()
    sc = tennis_set_scores(mt)
    if not sc:
        return True, ""
    if len(sc) >= 4:
        return False, "матч почти завершён (4 сета)"
    m_set = PERIOD_SET.search(t)
    if m_set:
        n_set = int(m_set.group(1))
        if len(sc) >= n_set:
            return False, "рынок {}-го сета закрыт (завершено сетов: {})".format(n_set, len(sc))
    if re.search(r"уступа(?:ет|л)|проигрыва(?:ет|л)|побежда(?:ет|л)|выигрыва(?:ет|л)|лидирует", t):
        ti = tennis_team_idx(mt, trigger)
        li = tennis_leader_idx(sc)
        if ti is not None and li is not None:
            positive = bool(re.search(r"побежда(?:ет|л)|выигрыва(?:ет|л)|лидирует", t))
            if positive and li != ti:
                return False, "счёт против триггера (сеты {})".format(len(sc))
            if not positive and li == ti:
                return False, "счёт против триггера (сеты {})".format(len(sc))
    return True, ""


# ---------- основной цикл ----------

def odds_broken(pred):
    """v6.2.3: True, если реальный рынок ушёл от начального более чем на 15%
    (prediction может быть списком — обрабатываем оба варианта)."""
    preds = pred or []
    if isinstance(preds, dict):
        preds = [preds]
    for pr in preds:
        if not isinstance(pr, dict):
            continue
        iv = pr.get("initial_live_value")
        lv = pr.get("live_value")
        if isinstance(iv, (int, float)) and isinstance(lv, (int, float)) and iv:
            if abs((lv - iv) / iv) > 0.15:
                return True
    return False


def run_cycle(cfg, state, dry, once=False):
    try:
        data = http_get_json(BASE_URL)
    except Exception as e:
        print("[net] ошибка запроса:", type(e).__name__, str(e)[:150])
        return False

    edges = (data.get("data") or {}).get("edges") or []

    # v7.0: снапшоты базы темпов - не чаще одного раза в PACE_INTERVAL сек
    now_ts = int(time.time())
    _ptimer = state.setdefault("pace_timer", {"last": 0})
    if now_ts - int(_ptimer.get("last", 0)) >= PACE_INTERVAL:
        _ptimer["last"] = now_ts
        try:
            pace_cycle(state, edges)
        except Exception as e:
            print("[pace] сбой сборщика:", type(e).__name__, str(e)[:120])
    sent = state.setdefault("sent", {})
    prev_odd = state.setdefault("prev_odd", {})
    stats = state.setdefault("stats", {"alive": 0, "dead": 0, "other": 0,
                                       "fulfilled": 0, "late": 0, "ghost": 0,
                                       "verify_ok": 0, "verify_fail": 0, "cycles": 0,
                                      "broken": 0, "tennis_dead": 0})
    stats["cycles"] = stats.get("cycles", 0) + 1

    allowed_sports = set(cfg.get("sports") or [])
    max_age = float(cfg.get("max_age_minutes") or 20)
    alive, other = [], []

    for e in edges:
        node = e.get("node") or {}
        mt = node.get("match") or {}
        sport = mt.get("sport_slug") or ""
        if allowed_sports and sport not in allowed_sports:
            continue

        n_stage, stage_label, can_enter = match_stage(mt)
        if not can_enter:
            continue

        # v6.2-п.12: slug-аномалии
        off = slug_day_offset(mt.get("slug") or "")
        if off is not None and abs(off) > 1:
            stats["ghost"] = stats.get("ghost", 0) + 1
            continue

        for g in (node.get("trends") or []):
            if g.get("is_deleted") or g.get("live_odds_finished"):
                continue
            trigger = ""
            texts = []
            for gf in (g.get("grouped_facts") or []):
                if not trigger:
                    trigger = gf.get("trigger") or ""
                for f in (gf.get("facts") or []):
                    texts.append(f.get("text") or "")
                    texts.append(f.get("fact") or "")
            texts = [t for t in texts if t]
            if not trigger:
                continue

            key = f"{mt.get('id')}|{g.get('id') or trigger}"

            age = trend_age_min(g.get("created_at"))
            if age is not None and age > max_age:
                stats["late"] = stats.get("late", 0) + 1
                continue

            alive_mkt, is_period = market_alive(trigger, n_stage)
            if not alive_mkt:
                stats["dead"] = stats.get("dead", 0) + 1
                continue

            # v7.0: теннисный профиль — закрытые сеты и «счёт против триггера»
            if sport in SPORTS_TENNIS:
                t_ok, _t_why = tennis_check(trigger, mt)
                if not t_ok:
                    stats["tennis_dead"] = stats.get("tennis_dead", 0) + 1
                    continue

            lo, hi, nbooks = odds_from(g)
            odd = lo
            if odd is None:
                continue
            odd_lo, odd_hi = (TENNIS_WINDOW if sport in SPORTS_TENNIS
                              else (cfg["min_odd"], cfg["max_odd"]))
            if not (odd_lo <= odd <= odd_hi):
                continue

            # v6.2.3: отсек «кэф разбит» — рынок ушёл от начального >15%
            if odds_broken(g.get("prediction")):
                stats["broken"] = stats.get("broken", 0) + 1
                continue

            x, y, fact_text = best_series(texts)
            ok_series = (x >= cfg["series_min"]
                         or (8 <= y <= 14 and x / y >= 0.8))
            if not ok_series:
                continue

            fulfilled, reason = market_fulfilled(trigger, mt)
            if fulfilled:
                stats["fulfilled"] = stats.get("fulfilled", 0) + 1
                continue

            if not fact_direction_ok(trigger, fact_text):
                stats["dead"] = stats.get("dead", 0) + 1
                continue

            prev = prev_odd.get(key)
            if prev is not None and abs(odd - prev) / prev < 0.05:
                continue

            if is_other_series(trigger, fact_text):
                stats["other"] = stats.get("other", 0) + 1
                other.append((key, age if age is not None else 999,
                              (mt, trigger, (x, y, fact_text), odd, nbooks, stage_label,
                               "чужая серия — проверь масштаб факта", off)))
                prev_odd[key] = odd
                continue

            stats["alive"] = stats.get("alive", 0) + 1
            window_label = ("длинное окно (матчевый рынок)" if not is_period
                            else "окно короткое (однопериодный рынок)")
            alive.append((key, age if age is not None else 999,
                          (mt, trigger, (x, y, fact_text), odd, nbooks, stage_label,
                           window_label, off)))
            prev_odd[key] = odd

    if stats.get("cycles", 0) % 10 == 0 or alive or other:
        print(f"[stats] живых: {stats.get('alive', 0)} | мёртвых: {stats.get('dead', 0)} | "
              f"чужих: {stats.get('other', 0)} | исполненных: {stats.get('fulfilled', 0)} | "
              f"поздних: {stats.get('late', 0)} | фантомов: {stats.get('ghost', 0)} | "
              f"циклов: {stats.get('cycles', 0)} | разбитых: {stats.get('broken', 0)} | теннис-отсеков: {stats.get('tennis_dead', 0)}")

    # v6.2-п.13: Sofascore-верификация кандидатов перед отправкой
    max_verify = int(cfg.get("max_verify_per_cycle") or 4)
    verified = []
    for item in (alive[:max_verify] + other[:max_verify]):
        mt = item[2][0]
        facts = sf_live_facts(mt, state)
        if facts is not None:
            stats["verify_ok"] = stats.get("verify_ok", 0) + 1
        else:
            stats["verify_fail"] = stats.get("verify_fail", 0) + 1
        verified.append((item[0], item[1], item[2] + (sf_facts_label(facts),)))
    alive = [(k, a, p) for k, a, p in verified if k in dict((x[0], 1) for x in alive)] or \
            [v for v in verified if v[0] not in dict((x[0], 1) for x in other)]

    # свежие — первыми
    alive.sort(key=lambda x: x[1])

    limit = int(cfg.get("max_messages_per_cycle") or 3)
    other_limit = int(cfg.get("max_other_per_cycle") or 1)
    to_send = alive[:limit] + other[:other_limit]
    other_keys = {k for k, _a, _p in other[:other_limit]}

    if not to_send:
        if dry:
            print("[DRY] кандидатов нет")
        return True

    for key, _age, pack in to_send:
        mt, trigger, series, odd, nbooks, stage_label, window_label, off = pack[:8]
        sf_label = pack[8] if len(pack) > 8 else ""
        msg = build_message(cfg, mt, trigger, series, odd, nbooks, stage_label,
                            window_label, age_min=(_age if _age < 999 else None),
                            tz_shift=(off == 1), sf_label=sf_label,
                            other=(key in other_keys))
        if dry:
            print("[DRY] ==========")
            print(msg)
            print()
            sent[key] = int(time.time())
        else:
            fails = state.setdefault("push_fail", {})
            if int(time.time()) - fails.get(key, 0) < 900:
                print("[tg] ретрай-лимит 15 мин не истёк — пропускаю:", key)
            else:
                ok_sent = tg_send(cfg, msg)
                time.sleep(1.5)
                email_send(cfg, msg)
                if ok_sent:
                    fails.pop(key, None)
                    sent[key] = int(time.time())
                else:
                    fails[key] = int(time.time())
                    print("[tg] пуш не доставлен — повтор через 15 мин:", key)

    if len(sent) > 2000:
        for k in sorted(sent, key=sent.get)[:len(sent) - 2000]:
            del sent[k]
    if len(prev_odd) > 3000:
        for k in list(prev_odd)[:len(prev_odd) - 3000]:
            del prev_odd[k]
    save_json(STATE_PATH, state)
    return True



# ---------- v7.0: сбор базы темпов (из pace_base_collector) ----------

SPORTS_PACE = ("table-tennis", "tennis", "volleyball", "basketball", "ice-hockey")
PACE_BASE_PATH = os.path.join(HERE, "pace_base.json")
PACE_INTERVAL = 600


def pace_set_scores(mt):
    out = []
    for r in (mt.get("result_scores") or []):
        if re.fullmatch(r"[1-9]", (r.get("type") or "")):
            try:
                a, b = (r.get("value") or "0:0").split(":")
                out.append("{}:{}".format(int(a), int(b)))
            except Exception:
                pass
    return out


def pace_snapshot(mt):
    return {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "score": mt.get("result_score"),
            "sets": pace_set_scores(mt),
            "live": bool(mt.get("is_live"))}


def pace_finalize(mid, rec):
    mt = rec.get("last") or {}
    scores = pace_set_scores(mt)
    if not scores:
        return None
    rec_out = {
        "id": mid,
        "date": rec.get("first_seen", "")[:10],
        "sport": rec.get("sport", ""),
        "league": rec.get("league", ""),
        "teams": rec.get("teams", ""),
        "final_score": mt.get("result_score"),
        "set_scores": scores,
        "n_periods": len(scores),
        "confirmed": bool(mt.get("is_finished")),
        "collected": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    tot, ok = 0, True
    for s in scores:
        try:
            a, b = s.split(":")
            tot += int(a) + int(b)
        except Exception:
            ok = False
            break
    if ok:
        rec_out["total"] = tot
    return rec_out


def pace_cycle(state, edges):
    """v7.0: снапшоты базы темпов из уже сделанного fetch (edges) — без второго запроса.
    Финализация завершённых матчей в pace_base.json (формат совместим с v6.3)."""
    matches = state.setdefault("pace_matches", {})
    seen_ids = set()
    finals = 0
    for e in edges:
        m = (e.get("node") or {}).get("match") or {}
        mid = m.get("id") or (m.get("slug") or "")
        if not mid:
            continue
        seen_ids.add(mid)
        sp = m.get("sport_slug") or ""
        if sp not in SPORTS_PACE:
            continue
        rec = matches.get(mid)
        if rec is None:
            matches[mid] = {
                "sport": sp,
                "league": (m.get("unique_tournament") or {}).get("name") or "",
                "teams": " - ".join(x.get("name", "?") for x in (m.get("teams") or [])),
                "first_seen": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "snapshots": [pace_snapshot(m)],
                "last": m,
            }
        else:
            rec["snapshots"].append(pace_snapshot(m))
            rec["snapshots"] = rec["snapshots"][-40:]
            rec["last"] = m
    for mid in list(matches.keys()):
        rec = matches[mid]
        gone = mid not in seen_ids
        finished = bool((rec.get("last") or {}).get("is_finished"))
        if finished or (gone and len(rec.get("snapshots") or []) >= 2):
            r = pace_finalize(mid, rec)
            if r:
                base = load_json(PACE_BASE_PATH, {})
                base.setdefault("records", []).append(r)
                save_json(PACE_BASE_PATH, base)
                finals += 1
            del matches[mid]
    if finals:
        n_all = len((load_json(PACE_BASE_PATH, {}) or {}).get("records", []))
        print("[pace] финалов в базе: {} (всего {})".format(finals, n_all))
    return finals


# ---------- setup и CLI ----------

def cmd_setup(cfg):
    print("Настройка Telegram-получателя:")
    print("  1. Создай бота у @BotFather (/newbot) и вставь токен в config.json")
    print("  2. Напиши своему боту любое сообщение (один раз)")
    print("  3. Сейчас скрипт спросит Telegram — твой chat_id:")
    token = (cfg.get("telegram_token") or "").strip()
    if not token:
        print("     в config.json нет telegram_token — сначала впиши токен и повтори")
        return
    try:
        data = http_get_json(f"https://api.telegram.org/bot{token}/getUpdates")
        results = (data.get("result") or [])
        ids = []
        for r in results:
            chat = ((r.get("message") or {}).get("chat")
                    or (r.get("edited_message") or {}).get("chat"))
            if chat:
                ids.append((chat.get("id"), chat.get("first_name") or chat.get("username") or ""))
        if ids:
            for cid, name in ids:
                print(f"     chat_id: {cid}  ({name})")
            print("  → впиши этот chat_id в config.json в поле telegram_chat_id")
        else:
            print("     сообщений боту не найдено — напиши ему что-нибудь и повтори --setup")
    except Exception as e:
        print("     ошибка:", type(e).__name__, str(e)[:150])


def main():
    args = sys.argv[1:]
    cfg = load_json(CONFIG_PATH, {})
    if not cfg:
        print("config.json не найден или пуст — создай его рядом со скриптом")
        return

    dry = bool(cfg.get("dry_run", True))
    if "--dry-run" in args:
        dry = True
    once = "--once" in args
    if "--setup" in args:
        cmd_setup(cfg)
        return

    interval = int(cfg.get("interval_seconds") or 180)
    if interval < 180:
        interval = 180
    print(f"[start] cool-v7.1 dry_run={dry}, интервал={interval}s, окно кэфа "
          f"[{cfg.get('min_odd')}-{cfg.get('max_odd')}], max_age={cfg.get('max_age_minutes', 20)} мин")
    fails = 0
    while True:
        state = load_json(STATE_PATH, {})
        try:
            ok = run_cycle(cfg, state, dry)
        except Exception as e:
            print("[cycle] исключение:", type(e).__name__, str(e)[:160])
            ok = False
        finally:
            save_json(STATE_PATH, state)
        if once:
            break
        if ok:
            fails = 0
            time.sleep(interval)
        else:
            fails += 1
            if fails < 3:
                time.sleep(interval)
            else:
                pause = 900 if fails < 10 else 1800
                print(f"[cool] сервер ограничивает доступ "
                      f"(подряд ошибок: {fails}) — пауза {pause // 60} мин")
                time.sleep(pause)


if __name__ == "__main__":
    main()
