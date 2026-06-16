"""Проверка даты рождения (birthday) у пилотных контактов Contact OS.

Автономный скрипт: переиспользует connection-логику telegram-mcp
(get_client / ensure_connected / resolve_entity из runtime.py — прокси и
session string подхватываются из .env). НЕ зависит от MCP-сервера,
запущенного в Claude Code.

Запуск:
    cd /Users/akhromov/Library/Mobile\\ Documents/com~apple~CloudDocs/Cursor/@personal-projects/telegram-mcp
    uv run scripts/check_birthdays.py
"""

import asyncio

from telethon import functions

from telegram_mcp.runtime import get_client, ensure_connected, resolve_entity

# 7 пилотных TG-контактов (Левин — не TG-контакт, пропущен).
CONTACTS = {
    "Татьяна Рябушева": 179248673,
    "София Морозова": 202018378,
    "Женя Лашков": 213830,
    "Анна Резниченко": 238253769,
    "Антон Голубев": 379478032,
    "Артем Макаров": 460948998,
    "Галина Хусаинова": 714227239,
}


def _fmt_birthday(bd) -> str:
    if bd is None:
        return "— (не указана или скрыта приватностью)"
    d = getattr(bd, "day", None)
    m = getattr(bd, "month", None)
    y = getattr(bd, "year", None)
    if d and m:
        return f"{y:04d}-{m:02d}-{d:02d}" if y else f"--{m:02d}-{d:02d}  (год скрыт)"
    return "— (пустой объект birthday)"


async def main():
    cl = get_client("personal")
    await ensure_connected(cl)
    print(f"{'Контакт':<22} {'user_id':>12}  birthday")
    print("-" * 60)
    for name, uid in CONTACTS.items():
        try:
            entity = await resolve_entity(uid, cl)
            full = await cl(functions.users.GetFullUserRequest(id=entity))
            bd = getattr(full.full_user, "birthday", None)
            print(f"{name:<22} {uid:>12}  {_fmt_birthday(bd)}")
        except Exception as e:
            print(f"{name:<22} {uid:>12}  ОШИБКА: {type(e).__name__}: {e}")


if __name__ == "__main__":
    asyncio.run(main())
