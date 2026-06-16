"""Выгрузка профиля + переписки одного контакта в формате Contact OS raw.

Usage:
    uv run scripts/dump_contact.py <user_id> <name-slug> [--limit N] [--account personal|work]

Output:
    /Users/akhromov/TGAI/contact-os/raw/<uid>_<slug>.profile.json
    /Users/akhromov/TGAI/contact-os/raw/<uid>_<slug>_<account>.json
"""

import argparse
import asyncio
import json
from pathlib import Path

from telethon import functions
from telethon.tl.types import MessageService

from telegram_mcp.runtime import get_client, ensure_connected, resolve_entity


RAW_DIR = Path("/Users/akhromov/TGAI/contact-os/raw")


def _serialize_birthday(bd):
    if bd is None:
        return None
    return {
        "day": getattr(bd, "day", None),
        "month": getattr(bd, "month", None),
        "year": getattr(bd, "year", None),
    }


def _serialize_personal_channel(ch):
    if ch is None:
        return None
    return {
        "id": getattr(ch, "id", None),
        "username": getattr(ch, "username", None),
        "title": getattr(ch, "title", None),
    }


async def dump_profile(uid: int, slug: str, account: str):
    cl = get_client(account)
    await ensure_connected(cl)
    entity = await resolve_entity(uid, cl)
    full = await cl(functions.users.GetFullUserRequest(id=entity))

    # Найти user в full.users по id
    user = None
    for u in full.users:
        if u.id == uid:
            user = u
            break

    # personal channel info
    personal_channel = None
    pid = getattr(full.full_user, "personal_channel_id", None)
    if pid is not None:
        for ch in full.chats:
            if ch.id == pid:
                personal_channel = ch
                break

    profile = {
        "id": uid,
        "username": getattr(user, "username", None) if user else None,
        "first_name": getattr(user, "first_name", None) if user else None,
        "last_name": getattr(user, "last_name", None) if user else None,
        "phone": getattr(user, "phone", None) if user else None,
        "premium": getattr(user, "premium", False) if user else False,
        "mutual_contact": getattr(user, "mutual_contact", False) if user else False,
        "contact": getattr(user, "contact", False) if user else False,
        "verified": getattr(user, "verified", False) if user else False,
        "bot": getattr(user, "bot", False) if user else False,
        "deleted": getattr(user, "deleted", False) if user else False,
        "bio": getattr(full.full_user, "about", None),
        "common_chats_count": getattr(full.full_user, "common_chats_count", 0),
        "personal_channel_id": pid,
        "birthday": _serialize_birthday(getattr(full.full_user, "birthday", None)),
        "personal_channel": _serialize_personal_channel(personal_channel),
    }

    out_profile = RAW_DIR / f"{uid}_{slug}.profile.json"
    out_profile.write_text(json.dumps(profile, ensure_ascii=False, indent=1))
    print(f"profile → {out_profile}")
    return cl, entity, profile


async def dump_messages(cl, entity, uid: int, slug: str, account: str, limit: int):
    me = await cl.get_me()
    me_id = me.id

    msgs_serialized = []
    async for msg in cl.iter_messages(entity, limit=limit):
        if isinstance(msg, MessageService):
            text = f"[service: {type(msg.action).__name__}]"
            media_repr = None
        else:
            text = msg.message or ""
            media_repr = None
            if msg.media is not None:
                media_repr = type(msg.media).__name__

        reply_to = None
        if msg.reply_to is not None:
            reply_to = getattr(msg.reply_to, "reply_to_msg_id", None)

        from_id = None
        if msg.from_id is not None:
            from_id = getattr(msg.from_id, "user_id", None)
        elif msg.out:
            from_id = me_id
        else:
            from_id = uid

        msgs_serialized.append({
            "id": msg.id,
            "date": msg.date.isoformat() if msg.date else None,
            "out": bool(msg.out),
            "from_id": from_id,
            "text": text,
            "media": media_repr,
            "reply_to": reply_to,
        })

    # хронологический порядок
    msgs_serialized.reverse()

    payload = {
        "me_id": me_id,
        "peer_id": uid,
        "messages": msgs_serialized,
    }
    out_msgs = RAW_DIR / f"{uid}_{slug}_{account}.json"
    out_msgs.write_text(json.dumps(payload, ensure_ascii=False, indent=1))
    print(f"messages ({len(msgs_serialized)}) → {out_msgs}")
    return payload


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("uid", type=int)
    parser.add_argument("slug")
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--account", default="personal")
    args = parser.parse_args()

    RAW_DIR.mkdir(parents=True, exist_ok=True)

    cl, entity, _profile = await dump_profile(args.uid, args.slug, args.account)
    await dump_messages(cl, entity, args.uid, args.slug, args.account, args.limit)


if __name__ == "__main__":
    asyncio.run(main())
