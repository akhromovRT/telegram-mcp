#!/usr/bin/env python3
"""Headless QR-login session generator.

Запускается в фоне с `--label PERSONAL/WORK`. Печатает машинно-читаемые
маркеры на stdout (LOGIN_URL / DONE / NEED_2FA), чтобы оркестратор мог
подхватить URL для авторизации без интерактивного TTY.

Канал для 2FA-пароля: /tmp/tg_session/password.txt — записывается агентом,
читается этим скриптом, удаляется после применения.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from telethon import TelegramClient, errors
from telethon.sessions import StringSession

REPO = Path(__file__).resolve().parent.parent
load_dotenv(REPO / ".env")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_session_with_proxy import build_proxy  # noqa: E402

SIGNAL_DIR = Path("/tmp/tg_session")
SIGNAL_DIR.mkdir(exist_ok=True)
PW_FILE = SIGNAL_DIR / "password.txt"


def _emit(tag: str, value: str = "") -> None:
    print(f"{tag}: {value}" if value else tag, flush=True)


async def _await_password() -> str:
    for _ in range(300):
        if PW_FILE.exists():
            pw = PW_FILE.read_text().strip()
            try:
                PW_FILE.unlink()
            except FileNotFoundError:
                pass
            return pw
        await asyncio.sleep(1)
    raise TimeoutError("2FA password not provided within 5 minutes")


def _write_session_to_env(env_var: str, session: str) -> None:
    env_path = REPO / ".env"
    lines = env_path.read_text().splitlines(keepends=True) if env_path.exists() else []
    found = False
    for i, line in enumerate(lines):
        stripped = line.lstrip("# ").rstrip()
        if stripped.startswith(f"{env_var}="):
            lines[i] = f"{env_var}={session}\n"
            found = True
            break
    if not found:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(f"{env_var}={session}\n")
    env_path.write_text("".join(lines))
    env_path.chmod(0o600)


async def amain(label: str) -> None:
    api_id = int(os.environ["TELEGRAM_API_ID"])
    api_hash = os.environ["TELEGRAM_API_HASH"]
    proxy, conn = build_proxy(label)

    kwargs: dict = {}
    if proxy is not None:
        kwargs["proxy"] = proxy
    if conn is not None:
        kwargs["connection"] = conn

    client = TelegramClient(StringSession(), api_id, api_hash, **kwargs)
    await client.connect()
    if not client.is_connected():
        _emit("ERROR", "failed to connect")
        sys.exit(1)
    _emit("CONNECTED")

    while True:
        qr = await client.qr_login()
        _emit("LOGIN_URL", qr.url)
        _emit("EXPIRES", qr.expires.isoformat())
        try:
            await qr.wait(timeout=170)
            break
        except asyncio.TimeoutError:
            _emit("QR_EXPIRED")
            continue
        except errors.SessionPasswordNeededError:
            _emit("NEED_2FA")
            pw = await _await_password()
            try:
                await client.sign_in(password=pw)
                break
            except Exception as exc:
                _emit("ERROR", f"2FA failed: {exc}")
                sys.exit(1)

    session = StringSession.save(client.session)
    env_var = f"TELEGRAM_SESSION_STRING_{label.upper()}" if label else "TELEGRAM_SESSION_STRING"
    _write_session_to_env(env_var, session)

    me = await client.get_me()
    _emit("AUTHORIZED_AS", f"id={me.id} username=@{me.username} name={me.first_name or ''} {me.last_name or ''}".strip())
    _emit("DONE", env_var)
    await client.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    asyncio.run(amain(args.label))


if __name__ == "__main__":
    main()
