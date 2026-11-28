# -*- coding: utf-8 -*-
"""
Защита программы: код установки, пароль, код восстановления, привязка настроек к компьютеру.

Код установки и пароли нигде не хранятся открытым текстом: только их хэши (PBKDF2-SHA256).
Файл настроек подписывается (HMAC) ключом, привязанным к этому компьютеру: если его изменить
вручную или скопировать на другой компьютер, программа это заметит.

Предел защиты: это защита от посторонних людей за этим компьютером, а не от программиста,
который разберёт программу. Папки с бэкапами программа не защищает.
"""
import hashlib
import hmac
import json
import os
import secrets
import socket

ITERATIONS = 300_000

# Хэш кода установки. Сам код знает только владелец; по хэшу его не восстановить.
INSTALL_SALT = "2366589d27e60dd77f420dcc77d4fd3e"
INSTALL_HASH = "2ff5ed39ea757bd3e6f4f4afdcaabc5c1ba1fc905823039f5329f68be1ab666d"

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
SECURITY_KEYS = ("machine", "password", "recovery")


def _pbkdf2(text, salt_hex):
    return hashlib.pbkdf2_hmac("sha256", text.encode("utf-8"), bytes.fromhex(salt_hex), ITERATIONS).hex()


def normalize_code(code):
    """«abcd efgh…» -> «ABCD-EFGH-…»: регистр, пробелы и дефисы не важны."""
    raw = "".join(ch for ch in (code or "").upper() if ch.isalnum())
    return "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))


def check_install_code(code):
    return hmac.compare_digest(_pbkdf2(normalize_code(code), INSTALL_SALT), INSTALL_HASH)


def make_secret(text):
    salt = secrets.token_hex(16)
    return {"salt": salt, "hash": _pbkdf2(text, salt)}


def check_secret(text, stored):
    if not stored or not stored.get("salt"):
        return False
    return hmac.compare_digest(_pbkdf2(text, stored["salt"]), stored.get("hash", ""))


def new_recovery_code():
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(16))
    return normalize_code(raw)


def check_recovery(code, stored):
    return check_secret(normalize_code(code), stored)


def machine_id():
    """Постоянный идентификатор этого компьютера (MachineGuid из реестра Windows)."""
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                return str(winreg.QueryValueEx(k, "MachineGuid")[0])
        except OSError:
            pass
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):  # не Windows: для тестов
        try:
            with open(path) as f:
                return f.read().strip()
        except OSError:
            pass
    return socket.gethostname()


def _sig_key():
    return hashlib.sha256(b"SimpleBackup-config-v1|" + machine_id().encode("utf-8")).digest()


def sign(cfg):
    body = {k: v for k, v in cfg.items() if not k.startswith("_")}
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hmac.new(_sig_key(), text.encode("utf-8"), hashlib.sha256).hexdigest()


def status(cfg):
    """
    'new'      — программа на этом компьютере ещё не установлена (нужен код установки);
    'tampered' — файл настроек изменён вне программы;
    'ok'       — всё в порядке.
    """
    if cfg.get("machine") != machine_id():
        return "new"
    if not hmac.compare_digest(cfg.get("_sig", ""), sign(cfg)):
        return "tampered"
    return "ok"
