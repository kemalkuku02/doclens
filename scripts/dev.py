import argparse
import os
import platform
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

if __package__:
    from .slots import active, volumes
else:
    from slots import active, volumes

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
        port(8170),
        port(8171),
        Check(
            "OCR",
            all(
                (weights / name).is_file()
                for name in (
                    "PP-OCRv6_det_small.onnx",
                    "cyrillic_PP-OCRv5_rec_mobile.onnx",
                )
            ),
            "var/weights, проверка наличия файлов",
        ),
    ]


def protect_directory(path):
    if path.is_symlink():
        raise SystemExit("Требуется защищённый каталог без ссылок")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "nt":
        user = subprocess.check_output(["whoami"], text=True).strip()
        subprocess.run(
            [
                "icacls",
                str(path),
                "/inheritance:r",
                "/grant:r",
                user + ":(OI)(CI)F",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
    else:
        path.chmod(0o700)


def compose_config(profile, run_id="", *, command="smoke", browser=False, replay=""):
    import re
    import secrets

    if profile not in ("local", "demo", "test") or command not in (
        "up",
        "prepare",
        "login",
        "smoke",
        "down",
        "discard-test",
        "diagnose",
    ):
        raise SystemExit("Неизвестный профиль или команда")
    if (
        (browser and profile != "test")
        or (replay and not browser)
        or (command == "discard-test" and not browser)
    ):
        raise SystemExit("Эта операция доступна только в одноразовом тесте")
    if profile == "test":
        if not re.fullmatch("[a-f0-9]{12}", run_id):
            raise SystemExit("test требует --run-id из 12 шестнадцатеричных цифр")
        suffix = "test_" + run_id
    else:
        suffix = profile
    project = "doclens_" + suffix
    secret = ROOT / "var" / suffix / "password"
    owned = secret.parent / "e2e"
    if browser and (not owned.is_file() or owned.read_text() != project):
        raise SystemExit("Нет маркера временного теста")
    if command == "prepare":
        protect_directory(secret.parent)
        try:
            fd = os.open(secret, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w") as stream:
                stream.write(secrets.token_hex(32))
    if not secret.exists():
        raise SystemExit("Сначала выполните prepare для выбранного профиля")
    password = secret.read_text()
    if not re.fullmatch("[a-f0-9]{64}", password):
        raise SystemExit("Проверьте файл пароля профиля")
    services = secret.parent / "services"
    if services.is_symlink() or secret.is_symlink():
        raise SystemExit("Проверьте хранилище учётных данных")
    if command in {"prepare", "up"} and not services.exists():
        protect_directory(secret.parent)
        with os.fdopen(
            os.open(services, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
        ) as stream:
            stream.write(secrets.token_hex(32) + "\n" + secrets.token_hex(32))
    keys = (
        services.read_text().splitlines() if services.exists() else ["unconfigured"] * 2
    )
    if services.exists() and (
        len(keys) != 2 or not all(re.fullmatch("[a-f0-9]{64}", key) for key in keys)
    ):
        raise SystemExit("Повреждены учётные данные служб")
    number = {"demo": 8171, "local": 8170, "test": 0}[profile]
    slot, state = active(ROOT) if profile == "demo" else ("original", {})
    database, documents = volumes(project, slot)
    env = dict(
        os.environ,
        POSTGRES_PASSWORD=password,
        DOCLENS_API_PASSWORD=keys[0],
        DOCLENS_WORKER_PASSWORD=keys[1],
        DB_NAME=project,
        DOCLENS_PROFILE=profile,
        API_PORT=str(number),
        DOCLENS_DATABASE_VOLUME=database,
        DOCLENS_DOCUMENT_VOLUME=documents,
        DOCLENS_TEACHING_REPLAY=state.get("replay", "")
        if profile == "demo"
        else replay,
        DOCLENS_IMAGE="doclens_demo-api" if browser else project + "-api",
        DOCLENS_WORKER_IMAGE="doclens_demo-worker" if browser else project + "-worker",
    )

    extra = (
        ["-f", "compose.demo.yaml"]
        if profile == "demo" and (ROOT / "var/examples").is_dir()
        else []
    )

    if browser and (secret.parent / "measure").is_file():
        extra.extend(["-f", "compose.study.yaml"])
    return ["docker", "compose", "-f", "compose.yaml", *extra, "-p", project], env


def make_test(run):
    import re

    if not re.fullmatch("[a-f0-9]{12}", run):
        raise SystemExit("Некорректный тестовый профиль")
    project = "doclens_test_" + run
    folder = ROOT / "var" / ("test_" + run)
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    present = subprocess.check_output(
        [
            "docker",
            "volume",
            "ls",
            "--filter",
            "name=" + project,
            "--format",
            "{{.Name}}",
        ],
        text=True,
    )
    if present.strip():
        raise SystemExit("Тестовые тома с таким именем уже существуют")
    (folder / "e2e").write_text(project)
    stack("prepare", "test", run, browser=True)


def discard_test(run):
    folder = ROOT / "var" / ("test_" + run)
    stack("discard-test", "test", run, browser=True)
    for name in ("e2e", "password", "services", "measure"):
        (folder / name).unlink(missing_ok=True)
    folder.rmdir()


def stack(command, profile, run_id, *, browser=False, replay="", without_models=False):
    import json
    import re
    from urllib.request import ProxyHandler, build_opener

    prefix, env = compose_config(
        profile, run_id, command=command, browser=browser, replay=replay
    )
    number = int(env["API_PORT"])

    def compose(*args, capture=False):
        return subprocess.run(
            [*prefix, *args],
            cwd=ROOT,
            env=env,
            check=True,
            text=True,
            capture_output=capture,
        ).stdout

    if command == "prepare":
        if not browser:
            weights = ROOT / "var/weights"
            weights.mkdir(parents=True, exist_ok=True)
            if not without_models:
                subprocess.run(
                    [sys.executable, str(ROOT / "scripts/prepare_models.py")],
                    env=dict(os.environ, DOCLENS_WEIGHTS=str(weights)),
                    check=True,
                )
            compose("build")
            compose("pull", "--policy", "missing", "db")
    elif command == "discard-test":
        compose("down", "--volumes", "--timeout", "4")
    elif command == "diagnose":
        from datetime import UTC, datetime

        result = json.loads(
            compose(
                "exec",
                "-T",
                "api",
                "python",
                "-m",
                "doclens.cli",
                "diagnose",
                capture=True,
            )
        )
        receipt = (
            ROOT
            / "var"
            / profile
            / ("last-backup-" + env["DOCLENS_DATABASE_VOLUME"] + ".json")
        )
        hours = None
        if receipt.is_file():
            try:
                at = datetime.fromisoformat(
                    json.loads(receipt.read_text(encoding="utf-8"))["created_at"]
                )
                hours = (datetime.now(UTC) - at).total_seconds() / 3600
            except (OSError, ValueError, TypeError, KeyError):
                hours = None
        if profile == "local" and (hours is None or hours < 0 or hours > 24):
            result["alerts"].append("BACKUP_OVERDUE")
        result["backup_age_hours"] = round(hours, 2) if hours is not None else None
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif command == "login":
        login = compose(
            "exec", "-T", "api", "python", "-m", "doclens.cli", "login", capture=browser
        )
        if browser:
            return login.strip().split()[-1]
    elif command == "down":
        compose("down")
    else:
        if command == "up":
            compose("up", "--wait", "--no-build", "--pull", "never", "db")
            compose(
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "-e",
                "POSTGRES_USER=doclens",
                "-e",
                "POSTGRES_PASSWORD",
                "-e",
                "DOCLENS_API_PASSWORD",
                "-e",
                "DOCLENS_WORKER_PASSWORD",
                "api",
                "python",
                "-m",
                "doclens.storage.bootstrap",
            )
            compose("up", "--wait", "--no-build", "--pull", "never")
        address = compose("port", "gateway", "8000", capture=True).strip()
        if not re.fullmatch(r"127\.0\.0\.1:\d+", address) or (
            number and address != f"127.0.0.1:{number}"
        ):
            raise SystemExit("Неожиданный адрес API")
        local = build_opener(ProxyHandler({}))
        with local.open(f"http://{address}/api/v1/health/live", timeout=5) as response:
            result = json.load(response)
            if result.get("status") != "ok" or not result.get("version"):
                raise SystemExit("Ошибка проверки API")
            if browser:
                return f"http://{address}"
            print(f"http://{address}", result["version"])
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=["doctor", "prepare", "up", "down", "smoke", "login", "diagnose"],
    )
    parser.add_argument("--profile", choices=["demo", "test", "local"])
    parser.add_argument("--run-id", default="")
    parser.add_argument(
        "--without-models",
        action="store_true",
        help="Подготовить стенд без загрузки весов OCR",
    )
    args = parser.parse_args()
    if args.command != "doctor":
        if not args.profile:
            parser.error("Укажите --profile")
        return stack(
            args.command, args.profile, args.run_id, without_models=args.without_models
        )
    checks = doctor()
    for c in checks:
        print("OK" if c.ok else "НЕТ", c.name, c.detail)
    return int(any(not c.ok and c.name != "OCR" for c in checks))


if __name__ == "__main__":
    sys.exit(main())
