from __future__ import annotations

import base64
import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from pulseiq.recovery_bundle import MAGIC, RecoveryError, create_bundle, main, restore_bundle, verify_bundle

KEY = base64.urlsafe_b64encode(bytes(range(32))).decode()


def capture(tmp_path: Path) -> Path:
    source = tmp_path / "capture"
    source.mkdir()
    files = []
    for name, category, content in [
        ("app.dump", "database", b"synthetic db export"),
        ("identity.dump", "identity", b"synthetic identity export"),
        ("objects/row.csv", "object", b"a,b\n1,2\n"),
    ]:
        path = source / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content)
        files.append({"path": name, "category": category})
    (source / "capture.json").write_text(json.dumps({"files": files}))
    return source


def test_encrypted_exact_byte_roundtrip_and_no_overwrite(tmp_path: Path) -> None:
    source = capture(tmp_path)
    bundle = tmp_path / "backup.piq"
    result = create_bundle(source, bundle, key=KEY, capture_reference="synthetic/test-capture")
    assert result["files"] == 3 and result["live_restore_accepted"] is False
    assert b"synthetic db export" not in bundle.read_bytes() and b"row.csv" not in bundle.read_bytes()
    manifest, files = verify_bundle(bundle, key=KEY)
    assert manifest["live_restore_accepted"] is False
    restored = tmp_path / "restored"
    assert restore_bundle(bundle, restored, key=KEY)["checksums_verified"] is True
    for name, value in files.items():
        assert (restored / name).read_bytes() == value == (source / name).read_bytes()
    with pytest.raises(FileExistsError):
        restore_bundle(bundle, restored, key=KEY)
    with pytest.raises(FileExistsError):
        create_bundle(source, bundle, key=KEY, capture_reference="synthetic/test-capture")


def test_wrong_key_and_tamper_never_create_restore_destination(tmp_path: Path) -> None:
    bundle = tmp_path / "backup.piq"
    create_bundle(capture(tmp_path), bundle, key=KEY, capture_reference="synthetic/test-capture")
    with pytest.raises(RecoveryError):
        restore_bundle(bundle, tmp_path / "bad-key", key=base64.urlsafe_b64encode(b"z" * 32).decode())
    data = bytearray(bundle.read_bytes())
    data[-1] ^= 1
    bundle.write_bytes(data)
    with pytest.raises(RecoveryError):
        restore_bundle(bundle, tmp_path / "tampered", key=KEY)
    assert not (tmp_path / "bad-key").exists() and not (tmp_path / "tampered").exists()


@pytest.mark.parametrize("name", ["../escape", "/absolute", "C:/secret", "a\\b", "a//b", "./test", "manifest.json"])
def test_capture_rejects_unsafe_paths(tmp_path: Path, name: str) -> None:
    source = capture(tmp_path)
    manifest = json.loads((source / "capture.json").read_bytes())
    manifest["files"][0]["path"] = name
    (source / "capture.json").write_text(json.dumps(manifest))
    with pytest.raises(RecoveryError):
        create_bundle(source, tmp_path / "bad.piq", key=KEY, capture_reference="synthetic/test-capture")
    assert not (tmp_path / "bad.piq").exists()


@pytest.mark.parametrize("key", ["", "bad", "!" * 44, base64.urlsafe_b64encode(b"short").decode()])
def test_invalid_keys(tmp_path: Path, key: str) -> None:
    with pytest.raises(RecoveryError):
        create_bundle(capture(tmp_path), tmp_path / "backup.piq", key=key, capture_reference="test")


def test_missing_export_categories_and_duplicate_paths_rejected(tmp_path: Path) -> None:
    source = capture(tmp_path)
    manifest = json.loads((source / "capture.json").read_bytes())
    manifest["files"].pop()
    (source / "capture.json").write_text(json.dumps(manifest))
    with pytest.raises(RecoveryError):
        create_bundle(source, tmp_path / "bad.piq", key=KEY, capture_reference="test")
    manifest["files"].append(manifest["files"][0])
    (source / "capture.json").write_text(json.dumps(manifest))
    with pytest.raises(RecoveryError):
        create_bundle(source, tmp_path / "bad.piq", key=KEY, capture_reference="test")


def test_size_bound_is_enforced_before_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pulseiq.recovery_bundle.MAX_BYTES", 16)
    with pytest.raises(RecoveryError):
        create_bundle(capture(tmp_path), tmp_path / "big.piq", key=KEY, capture_reference="test")
    assert not (tmp_path / "big.piq").exists()


def test_cli_never_prints_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    source = capture(tmp_path)
    bundle = tmp_path / "backup.piq"
    monkeypatch.setenv("PULSEIQ_RECOVERY_KEY", KEY)
    assert main(["pack", str(source), "--destination", str(bundle), "--capture-reference", "test"]) == 0
    assert main(["verify", str(bundle)]) == 0
    assert main(["recover", str(bundle), "--destination", str(tmp_path / "restored")]) == 0
    assert main(["pack", str(source)]) == 1
    text = capsys.readouterr().out
    assert KEY not in text and "synthetic db export" not in text


def forged_bundle(tmp_path: Path, *, names=None, change=None, raw_manifest=None) -> Path:
    names = names or ["app.dump", "identity.dump", "objects/row.csv"]
    content = b"x"
    manifest = {
        "version": "pulseiq-recovery/1",
        "created_at": "2026-11-15T00:00:00+00:00",
        "capture_reference": "synthetic/authenticated-invalid-archive",
        "live_restore_accepted": False,
        "files": [
            {"path": name, "category": category, "bytes": 1, "sha256": hashlib.sha256(content).hexdigest()}
            for name, category in zip(names, ["database", "identity", "object"], strict=True)
        ],
    }
    if change:
        change(manifest)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in names:
            archive.writestr(name, content)
        archive.writestr("manifest.json", raw_manifest if raw_manifest is not None else json.dumps(manifest))
    nonce = b"test-nonce12"  # Fixed only inside this synthetic rejection fixture.
    encrypted = MAGIC + nonce + AESGCM(base64.urlsafe_b64decode(KEY)).encrypt(nonce, buffer.getvalue(), MAGIC)
    path = tmp_path / "authenticated-invalid.piq"
    path.write_bytes(encrypted)
    return path


@pytest.mark.parametrize(
    "change",
    [
        lambda value: value.update(production_accepted=True),
        lambda value: value.update(created_at="2026-11-15"),
        lambda value: value.update(capture_reference=""),
        lambda value: value["files"][0].update(bytes=True),
        lambda value: value["files"][0].update(category="configuration"),
        lambda value: value["files"][0].update(sha256="bad"),
        lambda value: value.update(files=[]),
    ],
)
def test_authenticated_malformed_manifest_never_creates_restore_directory(tmp_path: Path, change) -> None:
    bundle = forged_bundle(tmp_path, change=change)
    destination = tmp_path / "restored"
    with pytest.raises(RecoveryError):
        restore_bundle(bundle, destination, key=KEY)
    assert not destination.exists()


@pytest.mark.parametrize("names", [["a", "A", "z"], ["parent", "parent/child", "z"], ["../a", "b", "c"]])
def test_authenticated_archive_path_conflicts_are_rejected(tmp_path: Path, names) -> None:
    with pytest.raises(RecoveryError):
        restore_bundle(forged_bundle(tmp_path, names=names), tmp_path / "restored", key=KEY)
    assert not (tmp_path / "restored").exists()


@pytest.mark.parametrize(
    "raw", ['{"files":[],"files":[]}', '{"files":NaN}', '{"files":' + "[" * 1500 + "0" + "]" * 1500 + "}"]
)
def test_capture_parser_rejects_duplicate_nonfinite_and_excessive_nesting(tmp_path: Path, raw: str) -> None:
    source = capture(tmp_path)
    (source / "capture.json").write_text(raw)
    with pytest.raises(RecoveryError):
        create_bundle(source, tmp_path / "bad.piq", key=KEY, capture_reference="test")


def test_packer_rejects_reserved_manifest_parent_before_writing_output(tmp_path: Path) -> None:
    source = capture(tmp_path)
    (source / "manifest.json").mkdir()
    (source / "manifest.json" / "child").write_bytes(b"x")
    manifest = json.loads((source / "capture.json").read_bytes())
    manifest["files"].append({"path": "manifest.json/child", "category": "configuration"})
    (source / "capture.json").write_text(json.dumps(manifest))
    with pytest.raises(RecoveryError):
        create_bundle(source, tmp_path / "bad.piq", key=KEY, capture_reference="test")
    assert not (tmp_path / "bad.piq").exists()


def test_authenticated_manifest_size_is_bounded_before_parsing(tmp_path: Path, monkeypatch) -> None:
    bundle = forged_bundle(tmp_path)
    monkeypatch.setattr("pulseiq.recovery_bundle.MAX_MANIFEST_BYTES", 16)
    with pytest.raises(RecoveryError):
        verify_bundle(bundle, key=KEY)


def test_private_acl_failure_is_safe_cli_error(tmp_path: Path, monkeypatch, capsys) -> None:
    bundle = tmp_path / "backup.piq"
    create_bundle(capture(tmp_path), bundle, key=KEY, capture_reference="test")
    monkeypatch.setenv("PULSEIQ_RECOVERY_KEY", KEY)

    def denied(path):
        raise RuntimeError("synthetic permission error with private details")

    monkeypatch.setattr("pulseiq.recovery_bundle._protect_directory", denied)
    destination = tmp_path / "restored"
    assert main(["recover", str(bundle), "--destination", str(destination)]) == 1
    assert list(destination.iterdir()) == []
    assert "private details" not in capsys.readouterr().out
