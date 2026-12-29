import errno
from io import BytesIO

import pytest
from cryptography.fernet import Fernet

from doclens.storage import archive


def inputs():
    return {
        "database": BytesIO(b"PGDMP-private"),
        "documents": BytesIO(b"secret\x00doc" * 24),
    }


def test_only_authenticated_complete_streams(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "BLOCK", 32)
    key = Fernet.generate_key()
    contents = inputs()
    manifest = archive.save(
        tmp_path / "safe", key, {"marker": "confidential"}, contents.items()
    )
    for path in manifest.parent.iterdir():
        assert not any(
            raw in path.read_bytes()
            for raw in (b"secret", b"PGDMP", b"confidential", key)
        )
    bundle = archive.open_bundle(manifest, key)
    assert bundle.inventory == {"marker": "confidential"}
    for kind, stream in contents.items():
        assert b"".join(bundle.read(kind)) == stream.getvalue()
    with pytest.raises(ValueError):
        archive.open_bundle(manifest, Fernet.generate_key())
    files = manifest.parent / "documents.bin"
    raw = files.read_bytes()
    for change in (raw[:-1], raw + b"x", raw[::-1], raw[:23] + b"!" + raw[24:]):
        files.write_bytes(change)
        with pytest.raises(ValueError):
            archive.open_bundle(manifest, key)
        with pytest.raises(ValueError):
            b"".join(bundle.read("documents"))
    files.write_bytes(raw)
    manifest.write_bytes(manifest.read_bytes()[:-5])
    with pytest.raises(ValueError):
        archive.open_bundle(manifest, key)


def test_empty_store_and_disk_full(tmp_path, monkeypatch):
    key = Fernet.generate_key()
    data = inputs()
    data["documents"] = BytesIO(b"")
    dest = tmp_path / "empty"
    manifest = archive.save(dest, key, {}, data.items())
    assert list(archive.open_bundle(manifest, key).read("documents")) == []
    with pytest.raises(FileExistsError):
        archive.save(dest, key, {}, inputs().items())

    def full(fd):
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(archive.os, "fsync", full)
    with pytest.raises(OSError):
        archive.save(tmp_path / "failed", key, {}, inputs().items())
    assert not (tmp_path / "failed" / manifest.name).exists()
