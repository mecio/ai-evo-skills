"""Authenticated portable copies of the private identity mapping."""
from __future__ import annotations

import base64
import json
import os
import stat
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .conversation_identity import IdentityDirectory, _record
from .connector_identities import (connector_identities_present, identity_value,
                                   write_connector_identities)
from .connector_paths import connectors_directory, github_config
from .conversation_models import ConversationError
from .conversation_store import _write_json


FORMAT = "ai-evo-conversation-identities"
AAD = b"ai-evo-conversation-identities:v1:identities.json"


def _key(password: str, salt: bytes) -> bytes:
    if not isinstance(password, str) or len(password) < 6 or "\n" in password or "\r" in password:
        raise ConversationError("identity encryption password must contain six characters on one line")
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode("utf-8"))


def _decode(value: Any, expected: int | None = None) -> bytes:
    if not isinstance(value, str):
        raise ConversationError("invalid encrypted identity file")
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError as exc:
        raise ConversationError("invalid encrypted identity file") from exc
    if expected is not None and len(raw) != expected:
        raise ConversationError("invalid encrypted identity file")
    return raw


def _b64(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def _strict(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ConversationError("duplicate identity JSON key")
        result[key] = value
    return result


def encrypt_identities(path: Path, password: str, *, force: bool = False) -> Path:
    identities = IdentityDirectory.load(path)
    canonical = path.parent.name == "conversations" and connector_identities_present(path.parent.parent)
    target = (connectors_directory(path.parent.parent) / "identities.json.enc" if canonical
              else path.with_name("identities.json.enc"))
    if os.path.lexists(target) and not force:
        raise ConversationError("encrypted identity file already exists")
    if target.is_symlink():
        raise ConversationError("encrypted identity file must not be a symlink")
    raw = (json.dumps(identity_value(identities), ensure_ascii=False).encode("utf-8")
           if canonical else path.read_bytes())
    if len(raw) > 128 * 1024:
        raise ConversationError("identity file is too large")
    salt, nonce = os.urandom(16), os.urandom(12)
    encrypted = AESGCM(_key(password, salt)).encrypt(nonce, raw, AAD)
    envelope = {"format": FORMAT, "schema_version": 1, "cipher": "aes-256-gcm",
                "kdf": {"name": "scrypt", "n": 2**15, "r": 8, "p": 1},
                "salt": _b64(salt), "nonce": _b64(nonce), "ciphertext": _b64(encrypted)}
    _write_json(target, envelope)
    return target


def decrypt_identities(path: Path, password: str, *, force: bool = False) -> Path:
    canonical = path.parent.name == "connectors"
    root = path.parent.parent.parent if path.parent.parent.name == "integrations" else path.parent.parent
    target = github_config(root) if canonical else path.with_name("identities.json")
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_mode & 0o077:
        raise ConversationError("identity directory must be private")
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 256 * 1024:
            raise ConversationError("encrypted identity file must be regular and small")
        envelope = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_strict)
    except (OSError, UnicodeError, ValueError) as exc:
        raise ConversationError("cannot read encrypted identity file") from exc
    if (not isinstance(envelope, dict) or set(envelope) != {
            "format", "schema_version", "cipher", "kdf", "salt", "nonce", "ciphertext"}
            or envelope["format"] != FORMAT or envelope["schema_version"] != 1
            or envelope["cipher"] != "aes-256-gcm"
            or envelope["kdf"] != {"name": "scrypt", "n": 2**15, "r": 8, "p": 1}):
        raise ConversationError("unsupported encrypted identity format")
    salt = _decode(envelope["salt"], 16)
    nonce = _decode(envelope["nonce"], 12)
    ciphertext = _decode(envelope["ciphertext"])
    if not 16 <= len(ciphertext) <= 128 * 1024 + 16:
        raise ConversationError("invalid encrypted identity ciphertext")
    try:
        raw = AESGCM(_key(password, salt)).decrypt(nonce, ciphertext, AAD)
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_strict)
    except (InvalidTag, UnicodeError, ValueError) as exc:
        raise ConversationError("wrong password or modified encrypted identity file") from exc
    if not isinstance(value, dict) or set(value) != {"schema_version", "identities"} or value["schema_version"] != 1:
        raise ConversationError("invalid decrypted identity file")
    identities = value["identities"]
    if not isinstance(identities, list):
        raise ConversationError("invalid decrypted identity file")
    IdentityDirectory(tuple(_record(item) for item in identities))
    if os.path.lexists(target) and not force:
        raise ConversationError("plaintext identity file already exists")
    if target.is_symlink():
        raise ConversationError("plaintext identity file must not be a symlink")
    if canonical:
        write_connector_identities(root, value)
    else:
        _write_json(target, value)
    return target
