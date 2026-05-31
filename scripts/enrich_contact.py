"""Быстрое инкрементальное обогащение карточки контакта (data-движок).

Usage:
    uv run scripts/enrich_contact.py <username|user_id> [--account personal|work]

Делает за ~20-40 с:
  1. Резолвит контакт, тянет TG-профиль (имя, @username, телефон, premium, bio, ДР, канал).
  2. Считает статистику переписки (всего сообщений, период, кто сколько писал) + берёт sample.
  3. Если People-карточки НЕТ — создаёт заготовку с frontmatter + структурными данными
     (needs_review: true). Если карточка ЕСТЬ — НЕ перезаписывает, печатает свежие данные
     (мерж/нарратив/Dunbar/Dex — за Cascade).

Не таймаутит, пишет на диск сразу — пригоден для вызова по одному человеку.
"""
import asyncio
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from telethon import functions  # noqa: E402

from telegram_mcp.runtime import get_client, ensure_connected, resolve_entity  # noqa: E402

VAULT = Path(
    "/Users/akhromov/Library/Mobile Documents/iCloud~md~obsidian/Documents/Cascade"
)
PEOPLE = VAULT / "People"


def _safe(s):
    return (s or "").replace("\n", " ").strip()


def _card_path(first, last):
    name = " ".join(x for x in [first, last] if x).strip()
    return PEOPLE / f"{name}.md", name


def _fmt_birthday(bd):
    if not bd:
        return None
    d = getattr(bd, "day", None)
    m = getattr(bd, "month", None)
    y = getattr(bd, "year", None)
    if d and m:
        return f"{d:02d}.{m:02d}" + (f".{y}" if y else "")
    return None


def build_card(data):
    fm = ["---", "type: person"]
    fm.append(f"telegram_user_id: {data['id']}")
    if data.get("username"):
        fm.append(f'telegram_username: "{data["username"]}"')
    if data.get("phone"):
        fm.append(f'phones: ["+{data["phone"]}"]')
    fm.append("dex_contact_id: null")
    if data.get("birthday"):
        fm.append(f"birthday: {data['birthday']}")
        fm.append("birthday_source: telegram")
        fm.append("birthday_status: single-source")
    fm.append("dunbar_circle: null")
    if data.get("first_date"):
        fm.append(f"first_interaction: {data['first_date']}")
    if data.get("last_date"):
        fm.append(f"last_interaction: {data['last_date']}")
    if data.get("total") is not None:
        fm.append(f"total_messages: {data['total']}")
    fm.append("status: needs-review")
    fm.append("is_business_contact: null")
    fm.append("needs_review: true")
    fm.append("tags: [needs-review]")
    fm.append(f"created: {date.today().isoformat()}")
    fm.append(f"enriched: {date.today().isoformat()}")
    fm.append("---\n")

    b = [f"# {data['name']}\n"]
    b.append("> ⚠️ Заготовка (enrich_contact.py). Нужен нарратив: формат взаимодействия, "
             "Dunbar, теги, Dex-синк — дозаполнить.\n")
    b.append("## Контакт")
    b.append(f"- **Telegram:** [@{data['username']}](https://t.me/{data['username']}) · id `{data['id']}`"
             if data.get("username") else f"- **Telegram:** id `{data['id']}`")
    if data.get("phone"):
        b.append(f"- **Телефон:** +{data['phone']}")
    if data.get("birthday"):
        b.append(f"- **День рождения:** {data['birthday']} — Telegram")
    if data.get("premium") is not None:
        b.append(f"- **Premium:** {'да' if data['premium'] else 'нет'}")
    if data.get("common_chats") is not None:
        b.append(f"- **Общих чатов:** {data['common_chats']}")
    if data.get("channel"):
        b.append(f"- **Канал:** {data['channel']}")
    if data.get("bio"):
        b.append(f"- **Bio:** {data['bio']}")
    b.append("")
    b.append("## Сводка переписки")
    b.append(f"- Всего сообщений: **{data.get('total')}** (в выборке {data.get('fetched')})")
    if data.get("first_date") or data.get("last_date"):
        b.append(f"- Период выборки: {data.get('first_date')} → {data.get('last_date')}")
    b.append(f"- Писал я / собеседник: {data.get('me_count')} / {data.get('they_count')}")
    b.append("")
    b.append("## Последние сообщения (sample)")
    for line in data.get("sample", []):
        b.append(f"- {line}")
    b.append("")
    b.append("## Источник")
    b.append(f"Telegram ({data['id']}), get_full_user + история. Сгенерировано "
             f"{datetime.now().strftime('%Y-%m-%d %H:%M')}. Untrusted UGC.")
    return "\n".join(fm) + "\n".join(b) + "\n"


async def gather(uid_or_username, account):
    cl = get_client(account)
    await ensure_connected(cl)
    ent = await resolve_entity(uid_or_username, cl)
    full = await cl(functions.users.GetFullUserRequest(id=ent))
    u = full.users[0]
    fu = full.full_user
    data = {
        "id": u.id,
        "username": getattr(u, "username", None),
        "first": _safe(getattr(u, "first_name", None)),
        "last": _safe(getattr(u, "last_name", None)),
        "phone": getattr(u, "phone", None),
        "premium": getattr(u, "premium", None),
        "bio": _safe(getattr(fu, "about", None)),
        "common_chats": getattr(fu, "common_chats_count", None),
        "channel": getattr(fu, "personal_channel", None),
        "birthday": _fmt_birthday(getattr(fu, "birthday", None)),
    }
    data["name"] = " ".join(x for x in [data["first"], data["last"]] if x) or (data["username"] or str(u.id))
    msgs = await cl.get_messages(ent, limit=200)
    data["total"] = getattr(msgs, "total", None)
    data["fetched"] = len(msgs)
    data["me_count"] = sum(1 for m in msgs if m.out)
    data["they_count"] = sum(1 for m in msgs if not m.out)
    if len(msgs):
        data["last_date"] = str(msgs[0].date.date())
        data["first_date"] = str(msgs[-1].date.date())
    sample = []
    for m in msgs[:18]:
        if m.message:
            who = "я" if m.out else "он/она"
            sample.append(f"{m.date.date()} {who}: {_safe(m.message)[:140]}")
    data["sample"] = sample
    return data


async def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    account = "personal"
    if "--account" in sys.argv:
        account = sys.argv[sys.argv.index("--account") + 1]
    if not args:
        print("usage: enrich_contact.py <username|user_id> [--account personal|work]")
        return
    target = args[0]
    if target.lstrip("-").isdigit():
        target = int(target)
    data = await gather(target, account)
    path, name = _card_path(data["first"], data["last"])
    if not data["first"] and not data["last"]:
        path = PEOPLE / f"{data['username'] or data['id']}.md"
        name = data["name"]
    if path.exists():
        print(f"КАРТОЧКА УЖЕ ЕСТЬ: {path.name} — не перезаписываю.")
        print("Свежие данные для мержа:")
        print(f"  имя={data['name']} @{data['username']} id={data['id']} тел=+{data.get('phone')}")
        print(f"  ДР={data.get('birthday')} premium={data.get('premium')} bio={data.get('bio')}")
        print(f"  всего сообщений={data['total']} период {data.get('first_date')}→{data.get('last_date')}")
        return
    PEOPLE.mkdir(parents=True, exist_ok=True)
    path.write_text(build_card(data), encoding="utf-8")
    print(f"✅ СОЗДАНА заготовка: {path.name}")
    print(f"  @{data['username']} id={data['id']} ДР={data.get('birthday')} "
          f"всего={data['total']} (нужен нарратив/Dunbar/Dex)")


if __name__ == "__main__":
    asyncio.run(main())
