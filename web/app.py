#!/usr/bin/env python3
"""WhistleBridge local Web application.

The Web API accepts text and URLs only. Local evidence paths remain CLI-only so a
network client cannot cause arbitrary files inside the container to be read.
"""

from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import secrets
import sys
import zipfile
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "web" / "static"
SCRIPTS_DIR = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import report  # noqa: E402


APP_NAME = "WhistleBridge · 鸣桥"
APP_VERSION = "0.2.0"
MAX_REQUEST_BYTES = 2 * 1024 * 1024
PACKAGE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
_default_data_dir = Path("/data") if Path("/data").is_dir() else ROOT / ".whistlebridge-data"
DATA_DIR = Path(
    os.environ.get("WHISTLEBRIDGE_DATA_DIR", str(_default_data_dir))
).expanduser().resolve()
PACKAGES_DIR = DATA_DIR / "packages"
WEB_TOKEN = os.environ.get("WHISTLEBRIDGE_WEB_TOKEN", "").strip()


class WebError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def load_registry() -> dict[str, Any]:
    return report.load_json(report.DEFAULT_REGISTRY)


def public_recipients() -> list[dict[str, Any]]:
    recipients = []
    for item in load_registry().get("recipients", []):
        recipients.append(
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "country": item.get("country"),
                "category": item.get("category") or infer_category(str(item.get("id", ""))),
                "channel": item.get("channel"),
                "url": item.get("url"),
                "scope": item.get("scope"),
                "limitations": item.get("limitations"),
                "requirements": item.get("requirements", {}),
                "last_verified": item.get("last_verified"),
            }
        )
    return recipients


def infer_category(recipient_id: str) -> str:
    if recipient_id == "cn-12333":
        return "domestic_labour"
    if recipient_id.startswith("hkex"):
        return "listing_disclosure"
    if recipient_id.startswith("hk-sfc"):
        return "securities_regulation"
    if recipient_id.startswith("ohchr"):
        return "international_human_rights"
    if recipient_id.startswith("bhrrc"):
        return "public_accountability"
    if recipient_id.startswith("oecd") or recipient_id == "de-ncp":
        return "responsible_business"
    return "supply_chain"


def sanitise_web_case(case: Any) -> dict[str, Any]:
    if not isinstance(case, dict):
        raise WebError("case must be a JSON object")
    clean = json.loads(json.dumps(case, ensure_ascii=False))
    attachments = clean.get("attachments", [])
    if attachments:
        raise WebError("The Web interface accepts text and URLs only; use the CLI for evidence files")
    for source in clean.get("sources", []):
        if isinstance(source, dict) and source.get("local_path"):
            raise WebError("local_path is not accepted by the Web interface")
    clean["attachments"] = []
    return clean


def new_package_id(case_id: str) -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dt%H%M%Sz")
    return f"{case_id}-{timestamp}-{secrets.token_hex(3)}"


def package_dir(package_id: str) -> Path:
    if not PACKAGE_ID_RE.fullmatch(package_id):
        raise WebError("Invalid package id")
    packages_root = PACKAGES_DIR.resolve()
    path = (packages_root / package_id).resolve()
    try:
        path.relative_to(packages_root)
    except ValueError as exc:
        raise WebError("Invalid package path") from exc
    if not path.is_dir():
        raise WebError("Package not found", 404)
    return path


def make_zip(path: Path) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file_path in sorted(path.rglob("*")):
            if file_path.is_file():
                archive.write(file_path, file_path.relative_to(path.parent))
    return buffer.getvalue()


class Handler(BaseHTTPRequestHandler):
    server_version = "WhistleBridge/0.2"

    def log_message(self, format_string: str, *args: Any) -> None:
        sys.stderr.write(
            f"{self.log_date_time_string()} {self.client_address[0]} {format_string % args}\n"
        )

    def security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'",
        )
        self.send_header("Cache-Control", "no-store")

    def send_json(self, data: Any, status: int = 200) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def send_error_json(self, exc: Exception) -> None:
        if isinstance(exc, WebError):
            status = exc.status
        elif isinstance(exc, report.CaseError):
            status = 400
        else:
            status = 500
        message = str(exc) if status < 500 else "Internal server error"
        self.send_json({"ok": False, "error": message}, status)

    def read_json(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise WebError("Invalid Content-Length") from exc
        if length <= 0 or length > MAX_REQUEST_BYTES:
            raise WebError("Request body must be between 1 byte and 2 MiB", 413)
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip()
        if content_type != "application/json":
            raise WebError("Content-Type must be application/json", 415)
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WebError("Invalid UTF-8 JSON") from exc
        if not isinstance(data, dict):
            raise WebError("Expected a JSON object")
        return data

    def require_token(self) -> None:
        if WEB_TOKEN and not secrets.compare_digest(
            self.headers.get("X-WhistleBridge-Token", ""), WEB_TOKEN
        ):
            raise WebError("Web access token is missing or incorrect", 401)

    def do_GET(self) -> None:  # noqa: N802
        try:
            parsed = urlparse(self.path)
            if parsed.path == "/healthz":
                self.send_json({"ok": True, "name": APP_NAME, "version": APP_VERSION})
                return
            if parsed.path == "/api/config":
                self.send_json(
                    {
                        "ok": True,
                        "name": APP_NAME,
                        "version": APP_VERSION,
                        "token_required": bool(WEB_TOKEN),
                        "recipients": public_recipients(),
                    }
                )
                return
            if parsed.path.startswith("/api/download/"):
                self.require_token()
                filename = unquote(parsed.path.rsplit("/", 1)[-1])
                if not filename.endswith(".zip"):
                    raise WebError("Download must end in .zip", 404)
                package_id = filename[:-4]
                payload = make_zip(package_dir(package_id))
                self.send_response(HTTPStatus.OK)
                self.security_headers()
                self.send_header("Content-Type", "application/zip")
                self.send_header(
                    "Content-Disposition", f'attachment; filename="{package_id}.zip"'
                )
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_static(parsed.path)
        except Exception as exc:  # boundary: convert to safe JSON error
            self.send_error_json(exc)

    def do_POST(self) -> None:  # noqa: N802
        try:
            self.require_token()
            parsed = urlparse(self.path)
            data = self.read_json()
            if parsed.path == "/api/assess":
                case = sanitise_web_case(data.get("case"))
                assessment = report.assess_case(case, load_registry(), DATA_DIR)
                self.send_json({"ok": True, "assessment": assessment})
                return
            if parsed.path == "/api/prepare":
                case = sanitise_web_case(data.get("case"))
                case_id = str(case.get("case_id", ""))
                if not report.CASE_ID_RE.fullmatch(case_id):
                    raise WebError("case_id is invalid")
                PACKAGES_DIR.mkdir(parents=True, exist_ok=True)
                package_id = new_package_id(case_id)
                root = PACKAGES_DIR / package_id
                root.mkdir(mode=0o700)
                case_path = root / "case.json"
                case_path.write_text(
                    json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                output = root / "complaint-package"
                manifest = report.prepare_package(
                    case_path, report.DEFAULT_REGISTRY, output, False
                )
                self.send_json(
                    {
                        "ok": True,
                        "package_id": package_id,
                        "case_id": case_id,
                        "download_url": f"/api/download/{package_id}.zip",
                        "recipients": manifest.get("recipients", []),
                        "warnings": manifest.get("warnings", []),
                    },
                    201,
                )
                return
            if parsed.path == "/api/send":
                package_id = str(data.get("package_id", ""))
                root = package_dir(package_id)
                approved = data.get("approved_recipient_ids", [])
                if not isinstance(approved, list) or not all(
                    isinstance(item, str) for item in approved
                ):
                    raise WebError("approved_recipient_ids must be a list of IDs")
                really_send = data.get("send") is True
                results = report.send_package(
                    root / "complaint-package" / "manifest.json",
                    str(data.get("confirm", "")),
                    approved,
                    really_send,
                )
                if really_send:
                    log_path = root / "delivery-log.json"
                    log_path.write_text(
                        json.dumps(results, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                    )
                self.send_json(
                    {"ok": True, "mode": "sent" if really_send else "preview", "results": results}
                )
                return
            raise WebError("API endpoint not found", 404)
        except Exception as exc:  # boundary: convert to safe JSON error
            self.send_error_json(exc)

    def send_static(self, request_path: str) -> None:
        relative = "index.html" if request_path in {"", "/"} else unquote(request_path.lstrip("/"))
        path = (STATIC_DIR / relative).resolve()
        try:
            path.relative_to(STATIC_DIR)
        except ValueError as exc:
            raise WebError("Static path not found", 404) from exc
        if not path.is_file():
            raise WebError("Page not found", 404)
        payload = path.read_bytes()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if mime.startswith("text/") or mime in {"application/javascript", "application/json"}:
            mime += "; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.security_headers()
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main() -> None:
    PACKAGES_DIR.mkdir(parents=True, exist_ok=True)
    host = os.environ.get("WHISTLEBRIDGE_HOST", "127.0.0.1")
    try:
        port = int(os.environ.get("WHISTLEBRIDGE_PORT", "8787"))
    except ValueError as exc:
        raise SystemExit("WHISTLEBRIDGE_PORT must be an integer") from exc
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"{APP_NAME} listening on http://{host}:{port}", flush=True)
    if not WEB_TOKEN:
        print("No Web token configured. Keep this service on a trusted local interface.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
