#!/usr/bin/env python3
"""Generate a Telethon session string using the proxy configured in .env.

The upstream `session_string_generator.py` builds `TelegramClient` without
proxy kwargs, so direct DC connectivity is required. This wrapper reads the
proxy settings directly from the env file (same names as the MCP server
uses) and passes them to Telethon, so the generator goes through the same
SOCKS5 / HTTP / MTProxy endpoint that the MCP server will use later.

Usage:
    cd telegram-mcp
    uv run python scripts/generate_session_with_proxy.py
"""

from __future__ import annotations

import asyncio
import io
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from telethon import errors
from telethon.sessions import StringSession
from telethon.sync import TelegramClient

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")


def _env(name: str, label: str = "") -> str | None:
    """Read TELEGRAM_<NAME>_<LABEL>, falling back to TELEGRAM_<NAME>."""
    if label:
        val = os.getenv(f"TELEGRAM_{name}_{label.upper()}")
        if val:
            return val
    return os.getenv(f"TELEGRAM_{name}")


def _parse_bool(value: str | None, default: bool = True) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def build_proxy(label: str) -> tuple[dict[str, Any] | tuple | None, Any]:
    """Return (proxy, connection_cls) for Telethon, mirroring runtime._build_proxy_for_label."""
    proxy_type = _env("PROXY_TYPE", label)
    if not proxy_type:
        return None, None
    proxy_type = proxy_type.strip().lower()
    host = _env("PROXY_HOST", label)
    port_raw = _env("PROXY_PORT", label)
    if not host or not port_raw:
        raise SystemExit(f"TELEGRAM_PROXY_HOST/PORT не заданы для лейбла '{label or 'default'}'")
    port = int(port_raw)

    if proxy_type == "mtproxy":
        secret = _env("PROXY_SECRET", label)
        if not secret:
            raise SystemExit("TELEGRAM_PROXY_SECRET требуется для mtproxy")
        from telethon.network import ConnectionTcpMTProxyRandomizedIntermediate
        return (host, port, secret), ConnectionTcpMTProxyRandomizedIntermediate

    if proxy_type not in {"socks5", "socks4", "http"}:
        raise SystemExit(f"Неизвестный TELEGRAM_PROXY_TYPE='{proxy_type}'")

    try:
        import python_socks  # noqa: F401
    except ImportError:
        raise SystemExit("Нужен python-socks: `uv sync --extra proxy`")

    proxy: dict[str, Any] = {
        "proxy_type": proxy_type,
        "addr": host,
        "port": port,
        "rdns": _parse_bool(_env("PROXY_RDNS", label), default=True),
    }
    username = _env("PROXY_USERNAME", label)
    password = _env("PROXY_PASSWORD", label)
    if username:
        proxy["username"] = username
    if password:
        proxy["password"] = password
    return proxy, None


def _qr_login(client: TelegramClient) -> None:
    import qrcode

    qr = client.qr_login()
    print("\n----- QR Code Login -----\n")
    qr_obj = qrcode.QRCode(border=1)
    qr_obj.add_data(qr.url)
    qr_obj.make(fit=True)
    buf = io.StringIO()
    qr_obj.print_ascii(out=buf, invert=True)
    print(buf.getvalue())
    print("Открой Telegram → Settings → Devices → Link Desktop Device, отсканируй QR.")
    print(f"Или открой URL на устройстве с залогиненным Telegram: {qr.url}")
    print(f"Истекает в: {qr.expires.strftime('%H:%M:%S')}")
    try:
        client.loop.run_until_complete(qr.wait(timeout=180))
    except asyncio.TimeoutError:
        print("QR истёк, запусти скрипт ещё раз.")
        client.disconnect()
        sys.exit(1)
    except errors.SessionPasswordNeededError:
        pw = input("\n2FA: пароль: ")
        client.sign_in(password=pw)


def _phone_login(client: TelegramClient) -> None:
    phone = input("Телефон (международный, например +79991234567): ").strip()
    try:
        client.send_code_request(phone)
    except errors.FloodWaitError as e:
        print(f"Flood wait: {e.seconds}s")
        sys.exit(1)
    code = input("Код из Telegram: ").strip()
    try:
        client.sign_in(phone, code)
    except errors.SessionPasswordNeededError:
        pw = input("2FA пароль: ")
        client.sign_in(password=pw)


def main() -> None:
    api_id = os.getenv("TELEGRAM_API_ID")
    api_hash = os.getenv("TELEGRAM_API_HASH")
    if not api_id or not api_hash:
        print("TELEGRAM_API_ID / TELEGRAM_API_HASH отсутствуют в .env", file=sys.stderr)
        sys.exit(1)
    api_id = int(api_id)

    print("\n=== Генератор session string (через прокси) ===\n")
    label = input("Account label (PERSONAL / WORK / пусто = default): ").strip()

    proxy, connection = build_proxy(label)
    if proxy is None:
        print("⚠  Прокси не сконфигурирован — соединение пойдёт напрямую.")
    else:
        addr = proxy["addr"] if isinstance(proxy, dict) else proxy[0]
        port = proxy["port"] if isinstance(proxy, dict) else proxy[1]
        ptype = proxy["proxy_type"] if isinstance(proxy, dict) else "mtproxy"
        print(f"✓ Прокси: {ptype}://{addr}:{port}")

    kwargs: dict[str, Any] = {}
    if proxy is not None:
        kwargs["proxy"] = proxy
    if connection is not None:
        kwargs["connection"] = connection

    print("\nМетод входа:\n  1) QR (рекомендуется)\n  2) Телефон + код")
    method = input("[1]: ").strip() or "1"

    client = TelegramClient(StringSession(), api_id, api_hash, **kwargs)
    client.connect()
    if not client.is_connected():
        print("✗ Не удалось подключиться к Telegram", file=sys.stderr)
        sys.exit(1)
    print("✓ Подключение к Telegram установлено\n")

    if not client.is_user_authorized():
        if method == "1":
            _qr_login(client)
        else:
            _phone_login(client)

    session_string = StringSession.save(client.session)
    env_var = (
        f"TELEGRAM_SESSION_STRING_{label.upper()}" if label else "TELEGRAM_SESSION_STRING"
    )

    print("\n=== Готово ===")
    print(f"\n{env_var}={session_string}\n")
    print("⚠  Никогда не публикуй эту строку — это полный доступ к аккаунту.\n")

    if input("Записать в .env автоматически? (y/N): ").lower() == "y":
        env_path = REPO_ROOT / ".env"
        lines = env_path.read_text().splitlines(keepends=True) if env_path.exists() else []
        found = False
        for i, line in enumerate(lines):
            stripped = line.lstrip("# ").rstrip()
            if stripped.startswith(f"{env_var}="):
                lines[i] = f"{env_var}={session_string}\n"
                found = True
                break
        if not found:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines.append(f"{env_var}={session_string}\n")
        env_path.write_text("".join(lines))
        env_path.chmod(0o600)
        print(f"✓ .env обновлён ({env_path})")

    client.disconnect()


if __name__ == "__main__":
    main()
