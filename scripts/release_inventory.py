"""Offline release inventory. Read local audit exports and lockfiles, never upload contents."""

import hashlib
import json
import re
import subprocess
import tomllib
from datetime import UTC, datetime
from importlib.metadata import metadata
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "var/release"
MEDIA = re.compile(
    r"docs/(?:quality/screens/[\w.-]+\.png|media/doclens-v\d+\.\d+\.mp4)"
)
PRIVATE = re.compile(
    rb"-----BEGIN (?:OPENSSH |RSA |EC |DSA |ENCRYPTED )?PRIVATE KEY-----"
    rb"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}"
    rb"|(?:sk-proj-|xox[bp]-)[A-Za-z0-9_-]{20,}|AKIA[A-Z0-9]{16}"
    rb"|(?:postgresql|https?)://[^/\s:]{1,60}:[^/\s@]{8,}@"
)


def check_file(name: str, data: bytes):
    file = PurePosixPath(name.lower())
    if MEDIA.fullmatch(name):
        return
    if (
        file.suffix
        in {
            ".pem",
            ".key",
            ".sqlite",
            ".dump",
            ".fernet",
            ".onnx",
            ".pdf",
            ".jpg",
            ".jpeg",
            ".png",
            ".xlsx",
            ".xls",
            ".mp4",
            ".webm",
            ".bin",
            ".log",
            ".zip",
            ".tar",
            ".gz",
        }
        or any(
            part
            in {
                "samples",
                "var",
                ".venv",
                "node_modules",
                ".git",
                "__pycache__",
                "dist",
                "test-results",
            }
            for part in file.parts
        )
        or (file.name.startswith(".env") and name != ".env.example")
        or b"\0" in data
        or PRIVATE.search(data)
    ):
        raise ValueError(f"Check file before publishing: {name}")


def verify_tree():
    names = (
        subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
        .decode()
        .split("\0")
    )
    count = 0
    for name in filter(None, names):
        path = ROOT / name
        if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"Link in release: {name}")
        check_file(name, path.read_bytes())
        count += 1
    return count


def dependencies(item, source):
    name, version = item["name"], item["version"]
    if source == "npm":
        license_name = item.get("license")
    else:
        info = metadata(name)
        if info["Version"] != version:
            raise ValueError(f"Locked version not installed: {name}")
        license_name = (
            info.get("License-Expression")
            or info.get("License")
            or " / ".join(
                value.split(" :: ")[-1]
                for value in info.get_all("Classifier", [])
                if value.startswith("License ::")
            )
        )
    if not license_name or not license_name.strip():
        raise ValueError(f"No license metadata: {name}")
    return {"name": name, "version": version, "license": license_name.strip()}


def summarize(py, npm, n_py, n_npm):
    summary = py["summary"]
    if (
        summary["audited_packages"] != n_py
        or summary["vulnerabilities"] != len(py["vulnerabilities"])
        or summary["adverse_statuses"]
        or npm["metadata"]["dependencies"]["total"] != n_npm
        or npm["metadata"]["vulnerabilities"]["total"] != len(npm["vulnerabilities"])
    ):
        raise ValueError("Check lockfiles, audit status and counts")
    return {
        "python": [
            {key: item[key] for key in ("dependency", "id", "aliases", "fix_versions")}
            for item in py["vulnerabilities"]
        ],
        "npm": sorted(npm["vulnerabilities"]),
    }


def inventory():
    def read(file):
        return file.read_text(encoding="utf-8-sig")

    def read_audit(name):
        path = OUT / name
        return json.loads(read(path))

    lock = ROOT / "backend/uv.lock"
    web = ROOT / "frontend/package-lock.json"
    pkgs = tomllib.loads(read(lock))["package"]
    node = json.loads(read(web))["packages"]
    python = [dependencies(p, "uv") for p in pkgs if p["name"] != "doclens"]
    npm = [
        dependencies({"name": k.split("node_modules/")[-1], **p}, "npm")
        for k, p in node.items()
        if k
    ]
    audit = summarize(
        read_audit("advisories-py.json"),
        read_audit("advisories-web.json"),
        len(python),
        len(npm),
    )
    return {
        "at_utc": datetime.now(UTC).isoformat(),
        "version": node[""]["version"],
        "locks_sha256_lf": {
            path.relative_to(ROOT).as_posix(): hashlib.sha256(
                read(path).encode()
            ).hexdigest()
            for path in (lock, web)
        },
        "tracked_files_checked": verify_tree(),
        "audit": audit,
        "python": python,
        "npm": npm,
    }


if __name__ == "__main__":
    result = inventory()
    (OUT / "inventory.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {k: len(v) if k in {"python", "npm"} else v for k, v in result.items()}
        )
    )
