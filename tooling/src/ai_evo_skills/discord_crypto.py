"""Password-protected, committable copies of developer-local Discord JSON files."""
from __future__ import annotations

import base64
import binascii
import json
import os
import stat
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .discord_publisher import (
    ConfigurationError,
    atomic_write_json,
    load_global_config,
    load_secrets,
    validate_global_config_value,
    validate_secrets_value,
)
from .connector_paths import discord_directory


FILES = ("secrets", "config")
FORMAT = "ai-evo-discord-json"
KDF_N, KDF_R, KDF_P = 2**15, 8, 1
MAX_PLAINTEXT_BYTES = 128 * 1024
MAX_ENVELOPE_BYTES = 256 * 1024
MIN_PASSWORD_LENGTH = 6


def _password_bytes(password: str) -> bytes:
    if (not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH
            or "\n" in password or "\r" in password):
        raise ConfigurationError(
            f"encryption password must contain at least {MIN_PASSWORD_LENGTH} characters on one line"
        )
    return password.encode("utf-8")


def _private_directory(root: Path) -> Path:
    directory = discord_directory(root)
    if directory.is_symlink() or not directory.is_dir():
        raise ConfigurationError("Discord configuration directory must be a real directory")
    return directory


def _decode64(value: Any, label: str, expected: int | None = None) -> bytes:
    if not isinstance(value, str):
        raise ConfigurationError(f"invalid encrypted Discord {label}")
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ConfigurationError(f"invalid encrypted Discord {label}") from exc
    if expected is not None and len(raw) != expected:
        raise ConfigurationError(f"invalid encrypted Discord {label}")
    return raw


def _encode64(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def _derive(password: bytes, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=KDF_N, r=KDF_R, p=KDF_P).derive(password)


def _aad(kind: str) -> bytes:
    return f"{FORMAT}:v1:{kind}.json".encode("ascii")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ConfigurationError("encrypted Discord JSON contains duplicate fields")
        value[key] = item
    return value


def _read_envelope(path: Path) -> dict[str, Any]:
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_ENVELOPE_BYTES:
            raise ConfigurationError("encrypted Discord file must be a regular file of supported size")
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except FileNotFoundError:
        raise
    except (OSError, UnicodeError, ValueError) as exc:
        raise ConfigurationError("cannot read encrypted Discord file") from exc
    if not isinstance(value, dict) or set(value) != {
        "format", "schema_version", "cipher", "kdf", "salt", "nonce", "ciphertext"
    }:
        raise ConfigurationError("invalid encrypted Discord file format")
    if (value["format"] != FORMAT or value["schema_version"] != 1
            or value["cipher"] != "aes-256-gcm" or value["kdf"] != {
                "name": "scrypt", "n": KDF_N, "r": KDF_R, "p": KDF_P,
            }):
        raise ConfigurationError("unsupported encrypted Discord file format")
    return value


def _validate_plaintext(kind: str, raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_PLAINTEXT_BYTES:
        raise ConfigurationError("Discord JSON exceeds the supported size")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError) as exc:
        raise ConfigurationError("decrypted Discord JSON is invalid") from exc
    if not isinstance(value, dict):
        raise ConfigurationError("decrypted Discord JSON must be an object")
    if kind == "secrets":
        validate_secrets_value(value)
    else:
        validate_global_config_value(value)
    return value


def _decrypt(kind: str, envelope: dict[str, Any], password: bytes) -> dict[str, Any]:
    salt = _decode64(envelope["salt"], "salt", 16)
    nonce = _decode64(envelope["nonce"], "nonce", 12)
    ciphertext = _decode64(envelope["ciphertext"], "ciphertext")
    if len(ciphertext) < 16 or len(ciphertext) > MAX_PLAINTEXT_BYTES + 16:
        raise ConfigurationError("invalid encrypted Discord ciphertext")
    try:
        raw = AESGCM(_derive(password, salt)).decrypt(nonce, ciphertext, _aad(kind))
    except InvalidTag as exc:
        raise ConfigurationError("incorrect password or encrypted Discord file was modified") from exc
    return _validate_plaintext(kind, raw)


def _encrypt(kind: str, value: dict[str, Any], password: bytes) -> dict[str, Any]:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_PLAINTEXT_BYTES:
        raise ConfigurationError("Discord JSON exceeds the supported size")
    salt, nonce = os.urandom(16), os.urandom(12)
    ciphertext = AESGCM(_derive(password, salt)).encrypt(nonce, raw, _aad(kind))
    return {
        "format": FORMAT,
        "schema_version": 1,
        "cipher": "aes-256-gcm",
        "kdf": {"name": "scrypt", "n": KDF_N, "r": KDF_R, "p": KDF_P},
        "salt": _encode64(salt),
        "nonce": _encode64(nonce),
        "ciphertext": _encode64(ciphertext),
    }


def encrypt_discord_json(root: Path, password: str, *, force: bool = False) -> dict[str, Any]:
    """Create encrypted copies, retaining the ignored plaintext for the running publisher."""
    secret = _password_bytes(password)
    directory = _private_directory(root)
    config = load_global_config(directory / "config.json")
    if config is None:
        raise ConfigurationError("Discord publisher configuration is missing")
    values = {"secrets": load_secrets(root), "config": config}
    pending: dict[str, dict[str, Any]] = {}
    unchanged: list[str] = []
    for kind in FILES:
        target = directory / f"{kind}.json.enc"
        if os.path.lexists(target) and not force:
            if _decrypt(kind, _read_envelope(target), secret) == values[kind]:
                unchanged.append(target.name)
                continue
        elif os.path.lexists(target) and target.is_symlink():
            raise ConfigurationError("encrypted Discord file must not be a symbolic link")
        pending[kind] = _encrypt(kind, values[kind], secret)
    for kind, envelope in pending.items():
        atomic_write_json(directory / f"{kind}.json.enc", envelope)
    return {"schema_version": 1, "encrypted": [f"{kind}.json.enc" for kind in pending],
            "unchanged": unchanged}


def decrypt_discord_json(root: Path, password: str, *, force: bool = False) -> dict[str, Any]:
    """Restore both plaintext JSON files only after both ciphertexts authenticate."""
    secret = _password_bytes(password)
    directory = _private_directory(root)
    values = {kind: _decrypt(kind, _read_envelope(directory / f"{kind}.json.enc"), secret)
              for kind in FILES}
    pending: dict[str, dict[str, Any]] = {}
    unchanged: list[str] = []
    for kind in FILES:
        target = directory / f"{kind}.json"
        if os.path.lexists(target):
            if target.is_symlink() or not target.is_file():
                raise ConfigurationError("plaintext Discord file must be a regular file")
            try:
                current = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError) as exc:
                if not force:
                    raise ConfigurationError("existing Discord JSON is invalid; use --force to replace it") from exc
                current = None
            if current == values[kind] and target.stat().st_mode & 0o777 == 0o600:
                unchanged.append(target.name)
                continue
            if current != values[kind] and not force:
                raise ConfigurationError("existing Discord JSON differs; use --force to replace it")
        pending[kind] = values[kind]
    if directory.stat().st_mode & 0o777 != 0o700:
        directory.chmod(0o700)
    for kind, value in pending.items():
        atomic_write_json(directory / f"{kind}.json", value)
    return {"schema_version": 1, "decrypted": [f"{kind}.json" for kind in pending],
            "unchanged": unchanged}
