#!/usr/bin/env python3
"""Headless phone+code session generator с принудительной отправкой по SMS.

Как generate_session_phone.py, но после первого запроса (тип App) делает
resend через force_sms=True, чтобы код пришёл SMS-кой. Ждёт код в
/tmp/tg_session/code.txt, 2FA-пароль в /tmp/tg_session/password.txt.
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
CODE_FILE = SIGNAL_DIR / "code.txt"
PW_FILE = SIGNAL_DIR / "password.txt"


def _emit(tag: str, value: str = "") -> None:
    print(f"{tag}: {value}" if value else tag, flush=True)


async def _wait_for_file(path: Path, timeout: int = 600) -> str:
    for _ in range(timeout):
        if path.exists():
            value = path.read_text().strip()
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            return value
        await asyncio.sleep(1)
    raise TimeoutError(f"timeout waiting for {path}")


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


async def amain(label: str, phone: str) -> None:
    for f in (CODE_FILE, PW_FILE):
        if f.exists():
            f.unlink()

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

    _emit("SENDING_CODE", phone)
    try:
        sent = await client.send_code_request(phone)
        _emit("CODE_SENT_VIA", str(getattr(sent, "type", "?")))
        _emit("NEXT_TYPE", str(getattr(sent, "next_type", "?")))
        # Принудительно переотправляем по SMS.
        sent = await client.send_code_request(phone, force_sms=True)
        _emit("RESENT_VIA", str(getattr(sent, "type", "?")))
    except errors.FloodWaitError as exc:
        _emit("ERROR", f"flood wait {exc.seconds}s")
        sys.exit(1)
    except errors.PhoneNumberInvalidError:
        _emit("ERROR", "invalid phone")
        sys.exit(1)
    except Exception as exc:
        _emit("ERROR", f"send_code_request failed: {type(exc).__name__}: {exc}")
        sys.exit(1)
    _emit("WAITING_CODE")

    try:
        code = await _wait_for_file(CODE_FILE)
    except TimeoutError as exc:
        _emit("ERROR", str(exc))
        sys.exit(1)

    try:
        await client.sign_in(phone, code)
    except errors.SessionPasswordNeededError:
        _emit("NEED_2FA")
        try:
            pw = await _wait_for_file(PW_FILE)
        except TimeoutError as exc:
            _emit("ERROR", str(exc))
            sys.exit(1)
        try:
            await client.sign_in(password=pw)
        except Exception as exc:
            _emit("ERROR", f"2FA failed: {type(exc).__name__}: {exc}")
            sys.exit(1)
    except errors.PhoneCodeInvalidError:
        _emit("ERROR", "phone code invalid")
        sys.exit(1)
    except errors.PhoneCodeExpiredError:
        _emit("ERROR", "phone code expired")
        sys.exit(1)
    except Exception as exc:
        _emit("ERROR", f"sign_in failed: {type(exc).__name__}: {exc}")
        sys.exit(1)

    session = StringSession.save(client.session)
    env_var = f"TELEGRAM_SESSION_STRING_{label.upper()}" if label else "TELEGRAM_SESSION_STRING"
    _write_session_to_env(env_var, session)

    me = await client.get_me()
    _emit(
        "AUTHORIZED_AS",
        f"id={me.id} username=@{me.username} name={(me.first_name or '').strip()} {(me.last_name or '').strip()}".strip(),
    )
    _emit("DONE", env_var)
    await client.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="")
    parser.add_argument("--phone", required=True)
    args = parser.parse_args()
    asyncio.run(amain(args.label, args.phone))


if __name__ == "__main__":
    main()
