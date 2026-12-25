import argparse
import os
import platform
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def port(number):
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", number))
        except OSError:
            return Check(str(number), False, "порт занят или недоступен")
    return Check(str(number), True, "свободен")


def docker(name, *args):
    if not shutil.which("docker"):
        return Check(name, False, "Docker не найден, установите Docker Desktop")
    try:
        version = subprocess.check_output(
            ["docker", *args], stderr=subprocess.DEVNULL, timeout=10, text=True
        ).strip()
        return Check(name, bool(version), version)
    except (OSError, subprocess.SubprocessError):
        return Check(name, False, "Проверьте запуск Docker Desktop и права доступа")


def doctor():
    free = shutil.disk_usage(ROOT).free / 2**30
    cpu = os.cpu_count() or 0
    weights = ROOT / "var/weights"
    return [
        Check("Python", sys.version_info >= (3, 11), platform.python_version()),
        Check("CPU", cpu > 0, f"{platform.system()} {platform.machine()}, {cpu} CPU"),
        Check("Диск", free >= 5, f"{free:.1f} GiB, проект {ROOT}"),
        docker("Docker", "version", "--format", "{{.Server.Version}}"),
        docker("Compose", "compose", "version", "--short"),
        port(8170), port(8171),
        Check("OCR", any(weights.glob("**/*.traineddata")) or any(weights.glob("**/*.pdiparams")),
              "var/weights, проверка наличия файлов"),
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["doctor"])
    parser.parse_args()
    checks = doctor()
    for c in checks:
        print("OK" if c.ok else "НЕТ", c.name, c.detail)
    return int(any(not c.ok and c.name != "OCR" for c in checks))


if __name__ == "__main__":
    sys.exit(main())
