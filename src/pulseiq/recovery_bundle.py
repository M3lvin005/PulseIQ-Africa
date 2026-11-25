"""Bounded encrypted recovery bundles for operator-captured pilot exports.

This packages exports; it does not assert database/object consistency, execute
SQL, restore over an existing directory, or certify a live recovery drill.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import io
import json
import os
import re
import secrets
import subprocess
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from pulseiq.pilot_setup import _protect_directory

MAGIC = b"PULSEIQ-RECOVERY/1\n"
MAX_BYTES = 64 * 1024 * 1024
MAX_FILES = 2048
MAX_MANIFEST_BYTES = 1024 * 1024
_CATEGORIES = {"database", "identity", "object", "configuration"}
_WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class RecoveryError(ValueError):
    """Non-sensitive operator error; never include export contents or secrets."""


def _key(value: str) -> bytes:
    try:
        decoded = base64.b64decode(value, altchars=b"-_", validate=True)
    except (ValueError, binascii.Error) as exc:
        raise RecoveryError("A base64-encoded 32-byte recovery key is required.") from exc
    if len(decoded) != 32:
        raise RecoveryError("A base64-encoded 32-byte recovery key is required.")
    return decoded


def _relative(value: object) -> str:
    if not isinstance(value, str) or len(value) > 240 or "\\" in value or ":" in value:
        raise RecoveryError("Invalid relative export path.")
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in value.split("/")):
        raise RecoveryError("Invalid relative export path.")
    if any(ord(character) < 32 for character in value):
        raise RecoveryError("Invalid relative export path.")
    if any(
        not re.fullmatch(r"[A-Za-z0-9_.-]+", part)
        or part.endswith((".", " "))
        or part.split(".")[0].casefold() in _WINDOWS_RESERVED
        for part in path.parts
    ):
        raise RecoveryError("Export paths must be portable between supported systems.")
    return value


def _no_path_conflicts(names: list[str]) -> None:
    folded = {name.casefold() for name in names}
    if len(folded) != len(names):
        raise RecoveryError("Duplicate recovery paths.")
    for name in folded:
        if any(str(parent) in folded for parent in PurePosixPath(name).parents if str(parent) != "."):
            raise RecoveryError("An export cannot also be a parent directory.")


def _bounded(path: Path, limit: int = MAX_BYTES) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise RecoveryError("Export is missing, linked or above the recovery size limit.")
    with path.open("rb") as source:
        content = source.read(limit + 1)
    if len(content) > limit:
        raise RecoveryError("Recovery size limit exceeded.")
    return content


def _json(content: bytes) -> dict[str, Any]:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate manifest field.")
            result[key] = value
        return result

    def finite(value: str) -> Any:
        raise ValueError("Non-finite manifest value.")

    try:
        result = json.loads(content, object_pairs_hook=unique, parse_constant=finite)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise RecoveryError("Invalid recovery manifest.") from exc
    if not isinstance(result, dict):
        raise RecoveryError("Invalid recovery manifest.")
    pending: list[tuple[Any, int]] = [(result, 0)]
    while pending:
        value, depth = pending.pop()
        if depth > 32:
            raise RecoveryError("Recovery manifest nesting exceeds supported bounds.")
        if isinstance(value, dict):
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)
    return result


def create_bundle(source: Path, destination: Path, *, key: str, capture_reference: str) -> dict[str, object]:
    """Read capture.json and explicit files only; encrypt manifest and file names."""
    secret = _key(key)
    if (
        not isinstance(capture_reference, str)
        or not capture_reference.strip()
        or len(capture_reference) > 160
        or any(ord(c) < 32 for c in capture_reference)
    ):
        raise RecoveryError("A bounded consistency-capture reference is required.")
    root = source.resolve(strict=True)
    capture = _json(_bounded(root / "capture.json", 256 * 1024))
    entries = capture.get("files")
    if set(capture) != {"files"} or not isinstance(entries, list) or not 1 <= len(entries) <= MAX_FILES:
        raise RecoveryError("Capture must enumerate between 1 and 2048 explicit exports.")
    buffer = io.BytesIO()
    manifest_files: list[dict[str, object]] = []
    seen: set[str] = set()
    total = 0
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        for item in entries:
            if (
                not isinstance(item, dict)
                or set(item) != {"path", "category"}
                or not isinstance(item["category"], str)
                or item["category"] not in _CATEGORIES
            ):
                raise RecoveryError("Every export needs an explicit path and supported category.")
            name = _relative(item["path"])
            # Casefold also prevents collisions on Windows restore targets.
            if name.casefold() in seen or name.casefold() in {"manifest.json", "capture.json"}:
                raise RecoveryError("Duplicate or reserved export path.")
            seen.add(name.casefold())
            _no_path_conflicts([*seen, "manifest.json", "capture.json"])
            path = root.joinpath(*PurePosixPath(name).parts)
            if path.resolve(strict=True) != path.absolute() or not path.resolve().is_relative_to(root):
                raise RecoveryError("Linked or out-of-scope export paths are not accepted.")
            content = _bounded(path, MAX_BYTES - total)
            total += len(content)
            manifest_files.append(
                {
                    "path": name,
                    "category": item["category"],
                    "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                }
            )
            archive.writestr(name, content)
        if not {"database", "identity", "object"} <= {entry["category"] for entry in manifest_files}:
            raise RecoveryError("Database, identity and object exports must all be represented.")
        manifest = {
            "version": "pulseiq-recovery/1",
            "created_at": datetime.now(UTC).isoformat(),
            "capture_reference": capture_reference,
            "files": manifest_files,
            "live_restore_accepted": False,
        }
        manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
        if len(manifest_bytes) > MAX_MANIFEST_BYTES:
            raise RecoveryError("Recovery manifest exceeds the bounded size limit.")
        archive.writestr("manifest.json", manifest_bytes)
    plaintext = buffer.getvalue()
    if len(plaintext) > MAX_BYTES:
        raise RecoveryError("Recovery bundle exceeds the 64 MiB pilot limit.")
    nonce = secrets.token_bytes(12)
    encrypted = MAGIC + nonce + AESGCM(secret).encrypt(nonce, plaintext, MAGIC)
    # The caller chooses a private destination; never silently overwrite a backup.
    with destination.open("xb") as output:
        output.write(encrypted)
    if os.name != "nt":
        destination.chmod(0o600)
    return {
        "bundle_sha256": hashlib.sha256(encrypted).hexdigest(),
        "files": len(manifest_files),
        "plaintext_bytes": total,
        "live_restore_accepted": False,
    }


def verify_bundle(bundle: Path, *, key: str) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Authenticate the entire container before looking at paths or plaintext."""
    encrypted = _bounded(bundle, MAX_BYTES + len(MAGIC) + 28)
    if not encrypted.startswith(MAGIC) or len(encrypted) < len(MAGIC) + 28:
        raise RecoveryError("Unrecognized encrypted recovery bundle.")
    offset = len(MAGIC)
    try:
        plaintext = AESGCM(_key(key)).decrypt(encrypted[offset : offset + 12], encrypted[offset + 12 :], MAGIC)
    except InvalidTag as exc:
        raise RecoveryError("Recovery authentication failed; no files were restored.") from exc
    try:
        with zipfile.ZipFile(io.BytesIO(plaintext)) as archive:
            entries = archive.infolist()
            if (
                not 2 <= len(entries) <= MAX_FILES + 1
                or any(item.compress_type != zipfile.ZIP_STORED or item.is_dir() for item in entries)
                or sum(item.file_size for item in entries) > MAX_BYTES
            ):
                raise RecoveryError("Invalid bounded recovery archive.")
            names = [item.filename for item in entries]
            for name in names:
                _relative(name)
            _no_path_conflicts(names)
            if archive.getinfo("manifest.json").file_size > MAX_MANIFEST_BYTES:
                raise RecoveryError("Recovery manifest exceeds the bounded size limit.")
            manifest = _json(archive.read("manifest.json"))
            if (
                set(manifest) != {"version", "created_at", "capture_reference", "files", "live_restore_accepted"}
                or manifest.get("version") != "pulseiq-recovery/1"
                or manifest.get("live_restore_accepted") is not False
                or not isinstance(manifest.get("files"), list)
                or not 1 <= len(manifest["files"]) <= MAX_FILES
                or not isinstance(manifest.get("capture_reference"), str)
                or not manifest["capture_reference"].strip()
                or len(manifest["capture_reference"]) > 160
                or any(ord(c) < 32 for c in manifest["capture_reference"])
                or not isinstance(manifest.get("created_at"), str)
            ):
                raise RecoveryError("Invalid recovery manifest.")
            created_at = datetime.fromisoformat(manifest["created_at"])
            if created_at.tzinfo is None:
                raise RecoveryError("Recovery capture time must have a timezone.")
            files: dict[str, bytes] = {}
            for item in manifest["files"]:
                if not isinstance(item, dict) or set(item) != {"path", "category", "bytes", "sha256"}:
                    raise RecoveryError("Invalid recovery manifest entry.")
                name = _relative(item["path"])
                if (
                    name in files
                    or name.casefold() in {"manifest.json", "capture.json"}
                    or not isinstance(item["category"], str)
                    or item["category"] not in _CATEGORIES
                    or type(item["bytes"]) is not int
                    or not 0 <= item["bytes"] <= MAX_BYTES
                    or not isinstance(item["sha256"], str)
                    or re.fullmatch(r"[a-f0-9]{64}", item["sha256"]) is None
                ):
                    raise RecoveryError("Invalid recovery manifest entry.")
                content = archive.read(name)
                if len(content) != item["bytes"] or hashlib.sha256(content).hexdigest() != item["sha256"]:
                    raise RecoveryError("Recovered export checksum mismatch.")
                files[name] = content
            if set(names) != {"manifest.json", *files}:
                raise RecoveryError("Recovery archive has unlisted exports.")
            if not {"database", "identity", "object"} <= {entry["category"] for entry in manifest["files"]}:
                raise RecoveryError("Database, identity and object exports must all be represented.")
    except (zipfile.BadZipFile, KeyError, TypeError, RuntimeError, ValueError) as exc:
        raise RecoveryError("Invalid recovery archive.") from exc
    return manifest, files


def restore_bundle(bundle: Path, destination: Path, *, key: str) -> dict[str, object]:
    """Recover into a new private directory only; SQL/object import is separate."""
    manifest, files = verify_bundle(bundle, key=key)
    # Validate everything before creating a destination. Existing directories are
    # deliberately refused, including empty ones; no operational data is replaced.
    destination.mkdir(mode=0o700)
    _protect_directory(destination)
    for name, content in files.items():
        target = destination.joinpath(*PurePosixPath(name).parts)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with target.open("xb") as output:
            output.write(content)
        if os.name != "nt":
            target.chmod(0o600)
    with (destination / "manifest.json").open("x", encoding="utf-8") as output:
        json.dump(manifest, output, sort_keys=True, indent=2)
    return {"recovered_files": len(files), "checksums_verified": True, "live_restore_accepted": False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("pack", "verify", "recover"))
    parser.add_argument("path", type=Path)
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--capture-reference")
    args = parser.parse_args(argv)
    try:
        key = os.environ.get("PULSEIQ_RECOVERY_KEY", "")
        if args.command == "pack":
            if args.destination is None or args.capture_reference is None:
                raise RecoveryError("Pack requires destination and capture reference.")
            result = create_bundle(args.path, args.destination, key=key, capture_reference=args.capture_reference)
        elif args.command == "recover":
            if args.destination is None:
                raise RecoveryError("Recover requires a new destination directory.")
            result = restore_bundle(args.path, args.destination, key=key)
        else:
            _, exports = verify_bundle(args.path, key=key)
            result = {"files": len(exports), "checksums_verified": True, "live_restore_accepted": False}
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError):
        print(json.dumps({"error": "Recovery operation failed; check private configuration and export inputs."}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
