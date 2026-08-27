#!/usr/bin/env python3

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.test_report import make_case  # noqa: E402
from web import app  # noqa: E402


class WebAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        app.DATA_DIR = Path(cls.temp.name)
        app.PACKAGES_DIR = app.DATA_DIR / "packages"
        app.WEB_TOKEN = ""
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        cls.temp.cleanup()

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def get(self, path):
        with urllib.request.urlopen(self.url(path), timeout=3) as response:
            return response.status, response.headers, response.read()

    def post(self, path, payload, token=""):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-WhistleBridge-Token"] = token
        request = urllib.request.Request(
            self.url(path),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def hkex_case(self, identity=True, right_issue=True):
        case = make_case()
        case["selected_recipients"] = ["hkex-listing-complaint"]
        case["routing_nexus"] = [
            {
                "recipient_id": "hkex-listing-complaint",
                "entity": "Hong Kong Stock Exchange listing applicant process",
                "relationship": "The employer has publicly filed a Hong Kong listing application.",
                "status": "plausible",
                "source_ids": ["S1"],
                "notes": "Public filing lead; HKEX can verify internally.",
            }
        ]
        case["incident"]["issue_types"] = [
            "esg_disclosure_misstatement" if right_issue else "termination"
        ]
        case["incident"]["disclosure_reference"] = "Fictional ESG report, worker rights section"
        case["consent"]["identity_disclosure"] = identity
        return case

    def test_health_and_config_include_hong_kong_routes(self):
        status, _, body = self.get("/healthz")
        self.assertEqual(status, 200)
        self.assertIn("WhistleBridge", json.loads(body)["name"])
        _, _, body = self.get("/api/config")
        ids = {item["id"] for item in json.loads(body)["recipients"]}
        self.assertIn("hkex-listing-complaint", ids)
        self.assertIn("hk-sfc-market-complaint", ids)

    def test_plausible_nexus_is_accepted_through_web_api(self):
        status, payload = self.post("/api/assess", {"case": make_case()})
        self.assertEqual(status, 200)
        self.assertTrue(payload["assessment"]["recipients"][0]["eligible"])
        self.assertTrue(
            payload["assessment"]["recipients"][0]["needs_internal_nexus_verification"]
        )

    def test_hkex_requires_listing_issue_and_identity_consent(self):
        status, payload = self.post(
            "/api/assess", {"case": self.hkex_case(identity=False, right_issue=False)}
        )
        self.assertEqual(status, 200)
        blockers = payload["assessment"]["recipients"][0]["blockers"]
        self.assertTrue(any("Issue type" in item for item in blockers))
        self.assertIn("This channel requires identity disclosure consent", blockers)

    def test_hkex_passes_when_scope_and_identity_match(self):
        status, payload = self.post("/api/assess", {"case": self.hkex_case()})
        self.assertEqual(status, 200)
        self.assertTrue(payload["assessment"]["recipients"][0]["eligible"])

    def test_prepare_and_download_zip(self):
        status, payload = self.post("/api/prepare", {"case": make_case()})
        self.assertEqual(status, 201)
        self.assertTrue(payload["package_id"])
        status, headers, body = self.get(payload["download_url"])
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "application/zip")
        with zipfile.ZipFile(BytesIO(body)) as archive:
            names = archive.namelist()
        self.assertTrue(any(name.endswith("manifest.json") for name in names))
        self.assertTrue(any(name.endswith("case.json") for name in names))

    def test_web_api_rejects_local_file_paths(self):
        case = make_case()
        case["sources"][0].pop("url", None)
        case["sources"][0]["local_path"] = "/etc/passwd"
        status, payload = self.post("/api/assess", {"case": case})
        self.assertEqual(status, 400)
        self.assertIn("local_path", payload["error"])

    def test_optional_access_token_protects_mutations(self):
        original = app.WEB_TOKEN
        app.WEB_TOKEN = "test-token"
        try:
            status, _ = self.post("/api/assess", {"case": make_case()})
            self.assertEqual(status, 401)
            status, payload = self.post(
                "/api/assess", {"case": make_case()}, token="test-token"
            )
            self.assertEqual(status, 200)
            self.assertTrue(payload["ok"])
        finally:
            app.WEB_TOKEN = original


if __name__ == "__main__":
    unittest.main()
