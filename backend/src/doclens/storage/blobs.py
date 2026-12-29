import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO
from uuid import UUID, uuid4

from doclens.application.errors import Problem, missing
from doclens.extraction.ingest import MAX_FILE, XLSX, DocumentInfo, invalid, limit
from doclens.extraction.isolated import parse_file
from doclens.storage.db import Database

EXT = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".xlsx": XLSX,
}


@dataclass(frozen=True)
class Limits:
    max_bytes: int = MAX_FILE


@dataclass(frozen=True)
class BlobRef:
    id: UUID
    workspace_id: UUID
    path: Path
    sha256: str
    size_bytes: int
    media_type: str
    pages: int = 0

    def verify(self) -> None:
        try:
            with self.path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() == self.sha256:
                    return
        except OSError:
            pass
        raise Problem(
            409,
            "SOURCE_CHANGED",
            "Оригинал изменён или недоступен. Проверьте хранилище",
        )


def validate_name(filename: str) -> str:
    if (
        not filename
        or len(filename) > 255
        or any(c in filename for c in "/\\:")
        or any(ord(c) < 32 for c in filename)
        or filename in {".", ".."}
    ):
        raise Problem(422, "INVALID_NAME", "Передайте только имя файла без пути")
    suffix = Path(filename).suffix.lower()
    if suffix not in EXT:
        raise invalid()
    return EXT[suffix]


class BlobStore:
    def __init__(self, db: Database):
        self.db = db
        self.root = db.settings.data_dir / "blobs"

    def get(self, workspace_id: UUID, blob_id: UUID) -> BlobRef:
        if workspace_id != self.db.workspace_id:
            raise missing()
        with self.db.open_uow(workspace_id) as u:
            row = u.find(
                "SELECT * FROM blobs WHERE workspace_id=:ws AND id=:id", id=blob_id
            )
        if not row:
            raise missing()
        path = self.root / str(row["storage_key"])
        if path.is_symlink() or not path.is_file():
            raise missing()
        return BlobRef(
            blob_id,
            workspace_id,
            path,
            row["sha256"],
            row["size_bytes"],
            row["media_type"],
        )

    def put_stream(
        self,
        stream: BinaryIO,
        limits: Limits = Limits(),
        *,
        filename: str,
        kind: str = "invoices",
    ) -> BlobRef:
        expected = validate_name(filename)
        with self.db.open_uow(self.db.workspace_id) as u:
            u.require_writable()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink():
            raise Problem(503, "VOLUME_UNAVAILABLE", "Проверьте том документов")
        digest = hashlib.sha256()
        size = 0
        with NamedTemporaryFile(
            dir=self.root, suffix=".part", delete_on_close=False
        ) as out:
            while chunk := stream.read(65536):
                size += len(chunk)
                if size > min(limits.max_bytes, MAX_FILE):
                    raise limit("Файл превышает лимит загрузки")
                digest.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            stage = Path(out.name)
            info = DocumentInfo(**parse_file(stage, "inspect", options={"kind": kind}))
            if expected != info.media_type:
                raise invalid()
            key = uuid4()
            final = self.root / str(key)
            os.replace(stage, final)
        return self._persist(key, digest.hexdigest(), size, info.media_type, info.pages)

    def put_preview(self, path: Path) -> str:
        # Only worker-rendered pages, held in its private temporary directory.
        size = path.stat().st_size
        if not 33 <= size <= 80 * 1024**2:
            raise limit("Страница превышает лимит просмотра")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or path.is_symlink():
            raise invalid()
        key = uuid4()
        digest = hashlib.sha256()
        with (
            path.open("rb") as stream,
            NamedTemporaryFile(
                dir=self.root, suffix=".part", delete_on_close=False
            ) as out,
        ):
            if stream.read(8) != bytes.fromhex("89504e470d0a1a0a"):
                raise invalid()
            stream.seek(0)
            while chunk := stream.read(65536):
                out.write(chunk)
                digest.update(chunk)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(out.name, self.root / str(key))
        return str(
            self._persist(
                key, digest.hexdigest(), size, "image/png", 1, preview=True
            ).id
        )

    def _persist(
        self,
        key: UUID,
        sha: str,
        size: int,
        media_type: str,
        pages: int,
        *,
        preview: bool = False,
    ) -> BlobRef:
        final = self.root / str(key)
        ws = self.db.workspace_id
        with self.db.open_uow(ws) as u:
            u.require_writable(preview=preview)
            row = u.one(
                """INSERT INTO blobs(workspace_id,storage_key,sha256,media_type,size_bytes)
                 VALUES(:ws,:key,:sha,:mime,:size)
                 ON CONFLICT(workspace_id,sha256) DO UPDATE SET sha256=excluded.sha256
                 RETURNING id,storage_key""",
                key=key,
                sha=sha,
                mime=media_type,
                size=size,
            )
        current = BlobRef(
            row["id"],
            ws,
            self.root / str(row["storage_key"]),
            sha,
            size,
            media_type,
            pages,
        )
        if row["storage_key"] != key:
            current.verify()
            final.unlink()
        return current
