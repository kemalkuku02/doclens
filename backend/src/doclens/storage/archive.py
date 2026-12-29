"""Small-site backup container. Each block is independently authenticated.

The encrypted manifest binds the order, length and digest of every ciphertext
to its stream. Readers revalidate each block immediately before using it.
"""

import hashlib
import json
import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from cryptography.fernet import Fernet, InvalidToken

BLOCK = 1024**2
MAX_TOKEN = 2 * 1024**2
MAX_MANIFEST = 64 * 1024**2
FORMAT = "doclens-backup-1"
NAMES = ("database", "documents")
MANIFEST = "manifest.fernet"
Data = dict[str, Any]


def _decrypt(cipher: Fernet, token: bytes) -> bytes:
    try:
        return cipher.decrypt(token)
    except InvalidToken:
        raise ValueError("Backup authentication failed") from None


@dataclass(frozen=True)
class Bundle:
    folder: Path
    inventory: Data
    cipher: Fernet
    streams: Data

    def read(self, name: str) -> Iterator[bytes]:
        if name not in NAMES:
            raise ValueError("Unknown backup stream")
        path = self.folder / (name + ".bin")
        if path.is_symlink() or not path.is_file():
            raise ValueError("Missing stream")
        with path.open("rb") as source:
            for length, digest in self.streams[name]:
                if not 0 < length <= MAX_TOKEN:
                    raise ValueError("Invalid block length")
                block = source.read(length)
                if len(block) != length or hashlib.sha256(block).hexdigest() != digest:
                    raise ValueError("Backup block checksum mismatch")
                yield _decrypt(self.cipher, block)
            if source.read(1):
                raise ValueError("Unexpected data")


def open_bundle(path: Path, key: bytes) -> Bundle:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_MANIFEST:
        raise ValueError("Invalid manifest")
    cipher = Fernet(key)
    data = json.loads(_decrypt(cipher, path.read_bytes()))
    if (
        data["format"] != FORMAT
        or set(data["streams"]) != set(NAMES)
        or not data["streams"]["database"]
    ):
        raise ValueError("Incomplete backup")
    bundle = Bundle(path.parent, data["inventory"], cipher, data["streams"])
    for name in NAMES:
        for _ in bundle.read(name):
            pass
    return bundle


def save(
    folder: Path, key: bytes, inventory: Data, sources: Iterable[tuple[str, BinaryIO]]
) -> Path:
    cipher = Fernet(key)
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    streams: Data = {}
    for name, source in sources:
        if name not in NAMES or name in streams:
            raise ValueError("Invalid stream")
        blocks = streams[name] = []
        with (folder / (name + ".bin")).open("xb") as output:
            while part := source.read(BLOCK):
                block = cipher.encrypt(part)
                if output.write(block) != len(block):
                    raise OSError("Short write")
                blocks.append([len(block), hashlib.sha256(block).hexdigest()])
            output.flush()
            os.fsync(output.fileno())
    data = json.dumps(
        {"format": FORMAT, "inventory": inventory, "streams": streams},
        separators=(",", ":"),
    ).encode()
    pending = folder / "manifest.pending"
    with pending.open("xb") as output:
        output.write(cipher.encrypt(data))
        output.flush()
        os.fsync(output.fileno())
    open_bundle(pending, key)
    final = folder / MANIFEST
    pending.rename(final)
    return final
