"""Disposable, loopback-only system test. No proxy, redirects or user credentials."""

import json
import re
import secrets
import time
from contextlib import contextmanager
from http.client import HTTPConnection

from dev import ROOT, compose_config, discard_test, make_test, stack


class Study:
    def __init__(self, run):
        self.run = run
        self.config = compose_config("test", run, browser=True)
        self.url = stack("up", "test", run, browser=True)
        if not re.fullmatch("http://127[.]0[.]0[.]1:[0-9]{1,5}", self.url):
            raise ValueError("Invalid address")
        self.port = int(self.url.rsplit(":", 1)[1])
        self.code = stack("login", "test", run, browser=True)
        self.headers = {"Origin": self.url}
        data = self.post("/sessions", {"code": self.code})
        self.headers["X-CSRF-Token"] = data["csrf"]

    def call(self, method, path, body=None, *, headers=None, raw=False):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=140)
        try:
            conn.request(
                method, "/api/v1" + path, body, {**self.headers, **(headers or {})}
            )
            response = conn.getresponse()
            content = response.read()
            if response.status // 100 != 2:
                raise RuntimeError(f"Local server returned HTTP {response.status}")
            if cookie := response.getheader("set-cookie"):
                self.headers["Cookie"] = cookie.split(";")[0]
            return content if raw else json.loads(content)
        finally:
            conn.close()

    def get(self, path, **options):
        return self.call("GET", path, **options)

    def post(self, path, data, *, version=None, key=None):
        headers = {
            "Idempotency-Key": key or secrets.token_hex(16),
            "Content-Type": "application/json",
        }
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return self.call("POST", path, json.dumps(data).encode(), headers=headers)

    def upload(self, files, *, kind="invoices"):
        boundary = secrets.token_hex(16)
        body = bytearray()
        field = "files" if kind == "invoices" else "file"
        for name, data in files:
            if not re.fullmatch(r"[a-zA-Z0-9._-]+", name):
                raise ValueError("Unsafe study filename")
            body.extend(
                (
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{name}"\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n"
                ).encode()
            )
            body.extend(data)
            body.extend(b"\r\n")
        body.extend(f"--{boundary}--\r\n".encode())
        return self.call(
            "POST",
            "/invoices" if kind == "invoices" else "/imports/" + kind + "/preview",
            body,
            headers={
                "Idempotency-Key": secrets.token_hex(16),
                "Content-Type": "multipart/form-data; boundary=" + boundary,
            },
        )

    def wait(self, item, timeout=130):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.get("/jobs/" + item["job_id"])
            if job["status"] == "ready":
                return self.get("/invoices/" + item["invoice_id"])
            if job["status"] != "processing" and job["status"] != "queued":
                raise RuntimeError("Processing did not complete")
            time.sleep(0.35)
        raise TimeoutError("Job timed out")


@contextmanager
def study(*, measure=False):
    run = secrets.token_hex(6)
    make_test(run)
    try:
        if measure:
            (ROOT / "var" / ("test_" + run) / "measure").touch()
        yield Study(run)
    finally:
        discard_test(run)
