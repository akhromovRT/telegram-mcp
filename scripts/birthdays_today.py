"""Список именинников из Telegram (server-side), как на экране «Отправить подарок».

Использует contacts.GetBirthdays — тот же premium-метод, что строит экран
«День рождения сегодня/вчера/завтра» в приложении. Возвращает готовый список
по обоим аккаунтам (personal + work), без перебора всей адресной книги.

Запуск:
    cd /Users/akhromov/Library/Mobile\\ Documents/com~apple~CloudDocs/Cursor/@personal-projects/telegram-mcp
    uv run scripts/birthdays_today.py            # человекочитаемо
    uv run scripts/birthdays_today.py --json      # JSON для пайплайнов
"""

import asyncio
import json
import os
import sys
from datetime import date

# Корень репозитория в sys.path, чтобы `uv run scripts/birthdays_today.py`
# находил пакет telegram_mcp (он не установлен, импортируется из исходников).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from telethon import functions

from telegram_mcp.runtime import get_client, ensure_connected

ACCOUNTS = ["personal", "work"]


def _today_md():
    t = date.today()
    return t.month, t.day


def _classify(bd, today_m, today_d):
    """today / tomorrow / yesterday / other по дню-месяцу."""
    m = getattr(bd, "month", None)
    d = getattr(bd, "day", None)
    if m == today_m and d == today_d:
        return "today"
    # грубая проверка соседних дней (без учёта переходов через месяц — Telegram сам отдаёт только ±1)
    return "near"


async def fetch_account(label):
    cl = get_client(label)
    await ensure_connected(cl)
    res = await cl(functions.contacts.GetBirthdaysRequest())
    users = {u.id: u for u in res.users}
    out = []
    for cb in res.contacts:
        u = users.get(cb.contact_id)
        bd = cb.birthday
        name = " ".join(
            x for x in [getattr(u, "first_name", None), getattr(u, "last_name", None)] if x
        ) if u else str(cb.contact_id)
        out.append(
            {
                "account": label,
                "user_id": cb.contact_id,
                "name": name,
                "username": getattr(u, "username", None) if u else None,
                "phone": getattr(u, "phone", None) if u else None,
                "day": getattr(bd, "day", None),
                "month": getattr(bd, "month", None),
                "year": getattr(bd, "year", None),
            }
        )
    return out


async def main():
    as_json = "--json" in sys.argv
    today_m, today_d = _today_md()
    all_rows = []
    for label in ACCOUNTS:
        try:
            all_rows.extend(await fetch_account(label))
        except Exception as e:
            if not as_json:
                print(f"[{label}] ОШИБКА: {type(e).__name__}: {e}", file=sys.stderr)

    # дедуп: один и тот же user_id может быть в обоих аккаунтах
    seen = {}
    for r in all_rows:
        key = r["user_id"]
        if key not in seen:
            seen[key] = r
            seen[key]["accounts"] = [r["account"]]
        else:
            seen[key]["accounts"].append(r["account"])
    rows = list(seen.values())

    for r in rows:
        r["is_today"] = (r["month"] == today_m and r["day"] == today_d)

    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return

    today = [r for r in rows if r["is_today"]]
    near = [r for r in rows if not r["is_today"]]
    print(f"=== Дни рождения (Telegram, на {date.today().isoformat()}) ===\n")
    print(f"🎂 СЕГОДНЯ ({len(today)}):")
    for r in today:
        acc = "+".join(r["accounts"])
        un = f"@{r['username']}" if r["username"] else "—"
        print(f"  • {r['name']:<28} {un:<20} id={r['user_id']:<12} [{acc}]")
    print(f"\n📅 Рядом / вчера-завтра ({len(near)}):")
    for r in near:
        acc = "+".join(r["accounts"])
        un = f"@{r['username']}" if r["username"] else "—"
        dm = f"{r['day']:02d}.{r['month']:02d}" if r["day"] and r["month"] else "??"
        print(f"  • {r['name']:<28} {un:<20} {dm}  [{acc}]")


if __name__ == "__main__":
    asyncio.run(main())
