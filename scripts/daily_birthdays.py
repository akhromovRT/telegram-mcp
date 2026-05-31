"""Ежедневный сводный отчёт по дням рождения: Telegram + Dex CRM.

Объединяет два источника:
  1. Telegram — server-side список contacts.GetBirthdays по обоим аккаунтам
     (personal + work). Это ровно то, что показывает экран «Отправить подарок».
  2. Dex CRM — полная база (вкл. контакты из LinkedIn/Facebook), REST-скан
     поля birthday. Ловит именинников, которых нет в адресной книге Telegram.

Сопоставляет именинников с карточками People/ в Cascade vault (по telegram_user_id,
username, имени) и пишет markdown-отчёт.

Запуск:
    cd /Users/akhromov/Library/Mobile\\ Documents/com~apple~CloudDocs/Cursor/@personal-projects/telegram-mcp
    uv run scripts/daily_birthdays.py                 # печать + запись отчёта
    uv run scripts/daily_birthdays.py --no-write       # только печать
    uv run scripts/daily_birthdays.py --json           # JSON
"""

import asyncio
import datetime
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

# Корень репозитория в sys.path, чтобы `uv run scripts/daily_birthdays.py`
# находил пакет telegram_mcp (он не установлен, импортируется из исходников).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from telethon import functions

from telegram_mcp.runtime import get_client, ensure_connected

TG_ACCOUNTS = ["personal", "work"]
VAULT = Path(
    "/Users/akhromov/Library/Mobile Documents/iCloud~md~obsidian/Documents/Cascade"
)
PEOPLE_DIR = VAULT / "People"
REPORT_DIR = VAULT / "Areas/Карьера и бизнес/Reports"
DEX_KEY_PATH = Path.home() / ".dex/api-key"


# ---------- Telegram ----------
async def fetch_tg(label):
    cl = get_client(label)
    await ensure_connected(cl)
    res = await cl(functions.contacts.GetBirthdaysRequest())
    users = {u.id: u for u in res.users}
    rows = []
    for cb in res.contacts:
        u = users.get(cb.contact_id)
        bd = cb.birthday
        first = getattr(u, "first_name", None) if u else None
        last = getattr(u, "last_name", None) if u else None
        rows.append(
            {
                "source": "telegram",
                "account": label,
                "tg_user_id": cb.contact_id,
                "name": " ".join(x for x in [first, last] if x) or str(cb.contact_id),
                "username": getattr(u, "username", None) if u else None,
                "phone": getattr(u, "phone", None) if u else None,
                "day": getattr(bd, "day", None),
                "month": getattr(bd, "month", None),
                "year": getattr(bd, "year", None),
            }
        )
    return rows


# ---------- Dex ----------
def fetch_dex():
    if not DEX_KEY_PATH.exists():
        return []
    key = DEX_KEY_PATH.read_text().strip()
    headers = {"Authorization": "Bearer " + key, "x-hasura-dex-api-key": key}
    out = []
    cursor = None
    for _ in range(50):
        url = "https://api.prod.getdex.com/v1/contacts/?limit=500"
        if cursor:
            url += "&cursor=" + cursor
        req = urllib.request.Request(url, headers=headers)
        data = json.load(urllib.request.urlopen(req, timeout=30))["data"]
        for c in data["items"]:
            if not c.get("birthday"):
                continue
            try:
                dt = datetime.datetime.fromisoformat(c["birthday"].replace("Z", "+00:00"))
            except Exception:
                continue
            src = []
            if c.get("linkedin"):
                src.append("LinkedIn")
            if c.get("facebook"):
                src.append("FB")
            if c.get("telegram") or "t.me" in (c.get("website") or ""):
                src.append("TG")
            out.append(
                {
                    "source": "dex",
                    "dex_id": c["id"],
                    "name": " ".join(
                        x for x in [c.get("first_name"), c.get("last_name")] if x
                    ),
                    "username": None,
                    "phone": None,
                    "day": dt.day,
                    "month": dt.month,
                    "year": c.get("birthday_year"),
                    "dex_src": ",".join(src) or c.get("source", ""),
                }
            )
        cursor = data.get("nextCursor")
        if not cursor or not data["items"]:
            break
    return out


# ---------- People/ matching ----------
def load_people_index():
    """Карта tg_user_id -> file, username -> file, имя -> file."""
    by_id, by_user, by_name = {}, {}, {}
    if not PEOPLE_DIR.exists():
        return by_id, by_user, by_name
    for f in PEOPLE_DIR.glob("*.md"):
        try:
            head = f.read_text(encoding="utf-8")[:1500]
        except Exception:
            continue
        m = re.search(r"telegram_user_id:\s*(\d+)", head)
        if m:
            by_id[int(m.group(1))] = f.name
        m = re.search(r'telegram_username:\s*"?@?([A-Za-z0-9_]+)"?', head)
        if m:
            by_user[m.group(1).lower()] = f.name
        by_name[f.stem.lower()] = f.name
    return by_id, by_user, by_name


def match_card(row, by_id, by_user, by_name):
    if row.get("tg_user_id") and row["tg_user_id"] in by_id:
        return by_id[row["tg_user_id"]]
    if row.get("username") and row["username"].lower() in by_user:
        return by_user[row["username"].lower()]
    if row.get("name") and row["name"].lower() in by_name:
        return by_name[row["name"].lower()]
    return None


# ---------- merge ----------
def merge(rows):
    """Дедуп по (username|phone|name)."""
    seen = {}
    for r in rows:
        key = (
            ("u:" + r["username"].lower())
            if r.get("username")
            else ("p:" + r["phone"])
            if r.get("phone")
            else ("n:" + r["name"].lower())
        )
        if key not in seen:
            seen[key] = dict(r)
            seen[key]["sources"] = {r["source"]}
        else:
            seen[key]["sources"].add(r["source"])
            # предпочитаем username/phone из TG
            for fld in ("username", "phone", "tg_user_id"):
                if not seen[key].get(fld) and r.get(fld):
                    seen[key][fld] = r[fld]
    return list(seen.values())


async def main():
    args = sys.argv[1:]
    as_json = "--json" in args
    do_write = "--no-write" not in args

    today = datetime.date.today()

    tg_rows = []
    for label in TG_ACCOUNTS:
        try:
            tg_rows += await fetch_tg(label)
        except Exception as e:
            print(f"[tg:{label}] {type(e).__name__}: {e}", file=sys.stderr)
    try:
        dex_rows = fetch_dex()
    except Exception as e:
        print(f"[dex] {type(e).__name__}: {e}", file=sys.stderr)
        dex_rows = []

    all_rows = merge(tg_rows + dex_rows)

    by_id, by_user, by_name = load_people_index()
    for r in all_rows:
        r["is_today"] = r["month"] == today.month and r["day"] == today.day
        r["card"] = match_card(r, by_id, by_user, by_name)
        r["sources"] = sorted(r["sources"])

    if as_json:
        print(json.dumps(all_rows, ensure_ascii=False, indent=2, default=str))
        return

    def days_until(r):
        """Дней до ближайшего ДР (учёт перехода через год). None если дата битая."""
        if not r.get("month") or not r.get("day"):
            return None
        for yr in (today.year, today.year + 1):
            try:
                d = datetime.date(yr, r["month"], r["day"])
            except ValueError:
                return None
            delta = (d - today).days
            if delta >= -1:
                return delta
        return None

    WINDOW = 7  # дней вперёд
    today_rows = [r for r in all_rows if r["is_today"]]
    near_rows = []
    for r in all_rows:
        if r["is_today"]:
            continue
        du = days_until(r)
        if du is not None and -1 <= du <= WINDOW:
            r["_du"] = du
            near_rows.append(r)
    near_rows.sort(key=lambda r: r["_du"])

    def line(r):
        un = f"@{r['username']}" if r.get("username") else "—"
        src = "+".join(r["sources"])
        card = f" · 📇 {r['card']}" if r.get("card") else " · ⚠️ нет карточки People/"
        yr = ""
        if r.get("year"):
            yr = f" ({today.year - int(r['year'])} лет)"
        return f"  • {r['name']}{yr} · {un} · [{src}]{card}"

    out = []
    out.append(f"# 🎂 Дни рождения — {today.isoformat()}\n")
    out.append(f"## Сегодня ({len(today_rows)})\n")
    for r in today_rows:
        out.append(line(r))
    out.append(f"\n## Ближайшие ({len(near_rows)})\n")
    for r in near_rows:
        dm = f"{r['day']:02d}.{r['month']:02d}" if r.get("day") and r.get("month") else "??"
        un = f"@{r['username']}" if r.get("username") else "—"
        src = "+".join(r["sources"])
        out.append(f"  • {dm} — {r['name']} · {un} · [{src}]")
    report = "\n".join(out)
    print(report)

    if do_write:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        path = REPORT_DIR / f"Дни рождения — {today.isoformat()}.md"
        path.write_text(report + "\n", encoding="utf-8")
        print(f"\n→ отчёт записан: {path}", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
