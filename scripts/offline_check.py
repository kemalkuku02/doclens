"""Exercise CPU OCR with no public network attached to any data service."""

import hashlib
import json
import secrets
import subprocess
import time
from urllib.request import ProxyHandler, build_opener

from dev import ROOT, stack
from study import Study, study


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_networks(session):
    prefix, env = session.config

    def output(args):
        return subprocess.check_output(
            args, cwd=ROOT, env=env, text=True, timeout=30, stderr=subprocess.DEVNULL
        ).strip()

    for service in ("db", "api", "worker", "gateway"):
        cid = output([*prefix, "ps", "-q", service])

        def inspect(template, cid=cid):
            return json.loads(
                output(
                    ["docker", "inspect", "--format", "{{json " + template + "}}", cid]
                )
            )

        nets = inspect(".NetworkSettings.Networks")
        require(nets, "Missing container network")
        if service == "gateway":
            require(not inspect(".Mounts"), "The relay must not mount data")
            require(
                not any("PASSWORD=" in v for v in inspect(".Config.Env")),
                "Credential in relay",
            )
            require(
                all(
                    p["HostIp"] == "127.0.0.1"
                    for p in inspect(".NetworkSettings.Ports")["8000/tcp"]
                ),
                "Non-local binding",
            )
            continue
        require(
            not any((inspect(".NetworkSettings.Ports") or {}).values()),
            "Published data service",
        )
        for name in nets:
            require(
                output(
                    ["docker", "network", "inspect", "--format", "{{.Internal}}", name]
                )
                == "true",
                "Data service with an external route",
            )
        if service in ("worker", "api"):
            require(inspect(".Config.User") == "10001:10001", "Privileged data process")
            # A UDP connect only selects a route. No datagram or DNS query is sent.
            output(
                [
                    *prefix,
                    "exec",
                    "-T",
                    service,
                    "python",
                    "-c",
                    (
                        "import socket,errno,sys; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); "
                        "sys.exit(s.connect_ex(('192.0.2.1',9)) not in (errno.ENETUNREACH,errno.EHOSTUNREACH))"
                    ),
                ]
            )
            image = inspect(".Image")
            values = json.loads(
                output(
                    [
                        "docker",
                        "image",
                        "inspect",
                        "--format",
                        "{{json .Config.Env}}",
                        image,
                    ]
                )
            )
            require(not any("PASSWORD=" in v for v in values), "Credential in image")
            output(
                [
                    *prefix,
                    "exec",
                    "-T",
                    service,
                    "python",
                    "-c",
                    "import pathlib,sys; sys.exit(any((pathlib.Path('/app')/p).exists() for p in ['var','samples','fixtures','tests','.env','.git']))",
                ]
            )


def check():
    source = ROOT / "var/examples/scan-a.png"
    require(source.is_file(), "Create the synthetic examples first")
    with study() as session:
        verify_networks(session)
        require(session.get("/invoices")["items"] == [], "Profile was not empty")
        with build_opener(ProxyHandler({})).open(
            session.url + "/assets/licenses.txt", timeout=10
        ) as response:
            notices = response.read().decode("utf-8")
        require(
            all(
                name in notices
                for name in (
                    "The Inter Project Authors",
                    "lucide-react",
                    "react-dom",
                    "@tanstack/react-query",
                )
            ),
            "Missing third-party notices",
        )
        ready = session.get("/health/ready")
        require(all(ready.values()), "Service or OCR unavailable")
        name = secrets.token_hex(16) + ".png"
        data = source.read_bytes()
        start = time.monotonic()
        item = session.upload([(name, data)])["items"][0]
        record = session.wait(item)
        elapsed = round(time.monotonic() - start, 2)
        require(
            record["source_hash"] == hashlib.sha256(data).hexdigest(),
            "Source hash mismatch",
        )
        require(
            record["pages"][0]["engine"] == "ocr"
            and record["extractor_version"].startswith("cpu-ocr-"),
            "No pixel OCR",
        )
        require(
            record["invoice"]["lines"][0]["price"] == "5200.00"
            and record["invoice"]["total"] == "52000.00",
            "Wrong synthetic invoice",
        )
        base = (
            "/invoices/"
            + item["invoice_id"]
            + "/versions/"
            + record["document_version_id"]
        )
        require(session.get(base + "/original", raw=True) == data, "Original mismatch")
        require(
            session.get(base + "/pages/1", raw=True).startswith(b"\x89PNG"),
            "Missing preview",
        )
        prefix, env = session.config
        logs = subprocess.check_output(
            [*prefix, "logs", "--no-color"],
            env=env,
            cwd=ROOT,
            timeout=30,
            stderr=subprocess.STDOUT,
        )
        secrets_to_check = [
            session.code,
            *session.headers.values(),
            name,
            record["invoice"]["supplier_inn"],
            record["invoice"]["total"],
            record["invoice_id"],
            env["POSTGRES_PASSWORD"],
            env["DOCLENS_API_PASSWORD"],
            env["DOCLENS_WORKER_PASSWORD"],
        ]
        require(
            not any(value.encode() in logs for value in secrets_to_check if value),
            "Sensitive log content",
        )
        require(
            b'"stage":"extract"' in logs and b'"stage":"request"' in logs,
            "Missing structured logs",
        )
        stack("down", "test", session.run, browser=True)
        reopened = Study(session.run)
        verify_networks(reopened)
        require(
            reopened.get("/invoices/" + item["invoice_id"]) == record,
            "Record changed after restart",
        )
        require(
            reopened.get(base + "/original", raw=True) == data,
            "Original missing after restart",
        )
        return {
            "client_notices": True,
            "empty_start": True,
            "restart_verified": True,
            "api": "internal",
            "worker": "internal",
            "db": "internal",
            "ocr": record["extractor_version"],
            "source_verified": True,
            "logs_checked": True,
            "upload_to_read_seconds": elapsed,
        }


if __name__ == "__main__":
    print(json.dumps(check()))
