"""Split the conversation identity mapping by external provider."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

from .connector_paths import (connectors_directory, discord_accounts, ensure_private_connector_ignores,
                              github_config, integrations_directory, migrate_connector_directories)
from .conversation_identity import Developer, IdentityDirectory, _record, _unique_object
from .conversation_models import ConversationError
from .conversation_store import _private_directory, _write_json


GITHUB_FIELDS = ("developer_id", "display_name", "github_login", "git_emails", "git_names",
                 "role", "enabled", "can_create_issue", "repository_allowlist")


def connector_identities_present(root: Path) -> bool:
    return (os.path.lexists(github_config(root)) or os.path.lexists(discord_accounts(root))
            or os.path.lexists(root / "connectors/github/config.json")
            or os.path.lexists(root / "connectors/discord/accounts.json"))


def _read_private(path: Path) -> dict[str, Any]:
    try:
        connectors = path.parent.parent
        integrations = connectors.parent
        integration_info = integrations.lstat() if integrations.name == "integrations" else None
        root_info = connectors.lstat()
        parent = path.parent.lstat()
        info = path.lstat()
        if (integration_info is not None and (not stat.S_ISDIR(integration_info.st_mode)
                or stat.S_ISLNK(integration_info.st_mode) or integration_info.st_mode & 0o077)
                or not stat.S_ISDIR(root_info.st_mode) or stat.S_ISLNK(root_info.st_mode)
                or root_info.st_mode & 0o077
                or not stat.S_ISDIR(parent.st_mode) or stat.S_ISLNK(parent.st_mode)
                or parent.st_mode & 0o077 or not stat.S_ISREG(info.st_mode)
                or stat.S_ISLNK(info.st_mode) or info.st_mode & 0o077 or info.st_size > 128 * 1024):
            raise ConversationError(f"connector file must be private and regular: {path}")
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, ValueError) as exc:
        raise ConversationError(f"cannot read connector file: {path}") from exc
    if not isinstance(value, dict):
        raise ConversationError(f"invalid connector file: {path}")
    return value


def load_connector_identities(root: Path) -> IdentityDirectory:
    base = connectors_directory(root)
    if not os.path.lexists(base) and os.path.lexists(root / "connectors"):
        base = root / "connectors"
    github = _read_private(base / "github/config.json")
    discord = _read_private(base / "discord/accounts.json")
    if (set(github) != {"schema_version", "identities"}
            or type(github["schema_version"]) is not int or github["schema_version"] != 1
            or not isinstance(github["identities"], list)
            or set(discord) != {"schema_version", "accounts"}
            or type(discord["schema_version"]) is not int or discord["schema_version"] != 1
            or not isinstance(discord["accounts"], list)):
        raise ConversationError("invalid connector identity schema")
    accounts: dict[str, list[dict[str, str]]] = {}
    for item in discord["accounts"]:
        if (not isinstance(item, dict) or set(item) != {"developer_id", "external_user_id"}
                or not isinstance(item["developer_id"], str)
                or not isinstance(item["external_user_id"], str)):
            raise ConversationError("invalid Discord account mapping")
        accounts.setdefault(item["developer_id"], []).append(
            {"adapter": "discord", "external_user_id": item["external_user_id"]})
    developers: list[Developer] = []
    for record in github["identities"]:
        if not isinstance(record, dict) or set(record) != set(GITHUB_FIELDS):
            raise ConversationError("invalid GitHub identity mapping")
        developer_id = record["developer_id"]
        if not isinstance(developer_id, str):
            raise ConversationError("invalid GitHub developer identity")
        developers.append(_record({**record, "external_accounts": accounts.pop(developer_id, [])}))
    if accounts:
        raise ConversationError("Discord mapping refers to an unknown developer")
    return IdentityDirectory(tuple(developers))


def identity_value(directory: IdentityDirectory) -> dict[str, Any]:
    return {"schema_version": 1, "identities": [
        {**{field: list(getattr(item, field)) if field in {"git_emails", "git_names", "repository_allowlist"}
             else getattr(item, field) for field in GITHUB_FIELDS},
         "external_accounts": [{"adapter": adapter, "external_user_id": external_id}
                               for adapter, external_id in item.external_accounts]}
        for item in directory.developers]}


def write_connector_identities(root: Path, value: dict[str, Any]) -> None:
    if (not isinstance(value, dict) or set(value) != {"schema_version", "identities"}
            or value["schema_version"] != 1 or not isinstance(value["identities"], list)):
        raise ConversationError("invalid identity mapping")
    directory = IdentityDirectory(tuple(_record(item) for item in value["identities"]))
    github_records = []
    discord_records = []
    for item in identity_value(directory)["identities"]:
        accounts = item.pop("external_accounts")
        if any(account["adapter"] != "discord" for account in accounts):
            raise ConversationError("non-Discord external accounts need a provider connector before migration")
        github_records.append(item)
        discord_records.extend({"developer_id": item["developer_id"],
                                "external_user_id": account["external_user_id"]} for account in accounts)
    ensure_private_connector_ignores(root)
    integrations = integrations_directory(root)
    if not os.path.lexists(integrations):
        integrations.mkdir(mode=0o700)
    _private_directory(integrations)
    connectors = connectors_directory(root)
    if not os.path.lexists(connectors):
        connectors.mkdir(mode=0o700)
    _private_directory(connectors)
    for provider in ("github", "discord"):
        path = connectors / provider
        if not os.path.lexists(path):
            path.mkdir(mode=0o700)
        _private_directory(path)
    _write_json(discord_accounts(root), {"schema_version": 1, "accounts": discord_records})
    _write_json(github_config(root), {"schema_version": 1, "identities": github_records})
    if identity_value(load_connector_identities(root)) != identity_value(directory):
        raise ConversationError("connector identity migration did not preserve the mapping")


def migrate_connector_layout(root: Path) -> list[str]:
    """Move legacy provider files after validating all identity data first."""
    legacy_identities = root / "conversations" / "identities.json"
    if connector_identities_present(root):
        if os.path.lexists(legacy_identities):
            raise ConversationError("both old and new identity mappings exist")
        value = None
    elif os.path.lexists(legacy_identities):
        original = IdentityDirectory.load(legacy_identities)
        value = identity_value(original)
    else:
        value = None
    encrypted_legacy = legacy_identities.with_name("identities.json.enc")
    encrypted_target = connectors_directory(root) / "identities.json.enc"
    if os.path.lexists(encrypted_legacy) and os.path.lexists(encrypted_target):
        raise ConversationError("both old and new encrypted identity backups exist")
    moved = migrate_connector_directories(root)
    if value is not None:
        write_connector_identities(root, value)
    if os.path.lexists(encrypted_legacy):
        integrations = integrations_directory(root)
        if not os.path.lexists(integrations):
            integrations.mkdir(mode=0o700)
        connectors = connectors_directory(root)
        if not os.path.lexists(connectors):
            connectors.mkdir(mode=0o700)
        os.replace(encrypted_legacy, encrypted_target)
    if value is not None:
        legacy_identities.unlink()
    return moved + (["integrations/connectors/github/config.json",
                     "integrations/connectors/discord/accounts.json"] if value is not None else [])
