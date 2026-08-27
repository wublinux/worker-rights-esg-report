#!/usr/bin/env python3

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import report


class FakeSMTP:
    instances = []

    def __init__(self, host, port, timeout=30, **kwargs):
        self.host = host
        self.port = port
        self.messages = []
        FakeSMTP.instances.append(self)

    def ehlo(self):
        return 250, b"ok"

    def starttls(self, context=None):
        return 220, b"ready"

    def login(self, username, password):
        return 235, b"ok"

    def send_message(self, message, from_addr=None, to_addrs=None):
        self.messages.append((message, from_addr, to_addrs))
        return {}

    def quit(self):
        return 221, b"bye"

    def close(self):
        return None


def make_registry() -> dict:
    registry = json.loads(report.DEFAULT_REGISTRY.read_text(encoding="utf-8"))
    today = dt.date.today().isoformat()
    for recipient in registry["recipients"]:
        recipient["last_verified"] = today
    return registry


def make_case() -> dict:
    return {
        "case_id": "safe-test-2026",
        "title": "Redacted test case",
        "company": {"name": "Example Components Ltd.", "country": "CN", "identifiers": []},
        "incident": {
            "country": "CN",
            "location": "Example City",
            "start_date": "2026-01-01",
            "end_date": "2026-01-02",
            "summary_zh": "员工陈述与文件显示发生了劳动权益问题。",
            "summary_en": "A worker account and document indicate a workplace-rights concern.",
            "issue_types": ["termination"],
            "serious_or_systemic": False,
            "public_interest": False,
        },
        "reporter": {"mode": "confidential", "reply_to": "safe-reply@example.org"},
        "consent": {
            "identity_disclosure": False,
            "third_party_personal_data": False,
            "public_disclosure": False,
        },
        "claims": [
            {
                "id": "C1",
                "text_zh": "员工收到书面解除通知。",
                "text_en": "The worker received a written termination notice.",
                "status": "verified",
                "source_ids": ["S1"],
                "include": True,
            }
        ],
        "sources": [
            {
                "id": "S1",
                "title": "Redacted termination notice",
                "publisher": "Employer",
                "date": "2026-01-02",
                "type": "company",
                "url": "https://example.org/redacted-evidence-record",
                "contains_personal_data": False,
            }
        ],
        "routing_nexus": [
            {
                "recipient_id": "bmw-supply-chain",
                "entity": "BMW Group",
                "relationship": "The employer's public customer statement names BMW; confidential current procurement details are unavailable to the worker.",
                "status": "plausible",
                "source_ids": ["S1"],
                "notes": "Test fixture only.",
            }
        ],
        "requested_remedies": [
            "Investigate the reported conduct and preserve relevant records.",
            "Prevent retaliation and provide a written response.",
        ],
        "selected_recipients": ["bmw-supply-chain"],
        "attachments": [],
    }


class ReportTests(unittest.TestCase):
    def setUp(self):
        FakeSMTP.instances.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.case_path = self.root / "case.json"
        self.registry_path = self.root / "registry.json"
        self.registry_path.write_text(json.dumps(make_registry()), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def write_case(self, case: dict) -> None:
        self.case_path.write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")

    def test_plausible_nexus_produces_sendable_email(self):
        self.write_case(make_case())
        output = self.root / "package"
        manifest = report.prepare_package(self.case_path, self.registry_path, output, False)
        recipient = manifest["recipients"][0]
        self.assertTrue(recipient["email_sendable"])
        self.assertTrue((output / recipient["draft_path"]).is_file())
        draft = (output / recipient["draft_path"]).read_text(encoding="utf-8")
        self.assertIn("does not have access to confidential procurement", draft)
        preview = report.send_package(
            output / "manifest.json", "safe-test-2026", ["bmw-supply-chain"], False
        )
        self.assertEqual(preview[0]["email"], "humanrights.sscm@bmwgroup.com")

    def test_unverified_included_claim_blocks_delivery(self):
        case = make_case()
        case["claims"][0]["status"] = "unverified"
        self.write_case(case)
        assessment = report.assess_case(case, make_registry(), self.root)
        self.assertIn("Included claim C1 is unverified", assessment["global_blockers"])
        output = self.root / "package"
        manifest = report.prepare_package(self.case_path, self.registry_path, output, False)
        self.assertFalse(manifest["recipients"][0]["email_sendable"])

    def test_unexplained_uncertain_nexus_does_not_satisfy_routing(self):
        case = make_case()
        case["routing_nexus"][0]["status"] = "uncertain"
        assessment = report.assess_case(case, make_registry(), self.root)
        self.assertFalse(assessment["recipients"][0]["eligible"])
        self.assertIn(
            "No good-faith, explainable basis for routing to this recipient",
            assessment["recipients"][0]["blockers"],
        )

    def test_manifest_change_is_detected(self):
        self.write_case(make_case())
        output = self.root / "package"
        manifest = report.prepare_package(self.case_path, self.registry_path, output, False)
        draft = output / manifest["recipients"][0]["draft_path"]
        draft.write_bytes(draft.read_bytes() + b"\nchanged")
        with self.assertRaises(report.CaseError):
            report.send_package(
                output / "manifest.json", "safe-test-2026", ["bmw-supply-chain"], False
            )

    def test_actual_send_requires_exact_approval_and_uses_one_recipient(self):
        self.write_case(make_case())
        output = self.root / "package"
        report.prepare_package(self.case_path, self.registry_path, output, False)
        env = {
            "WHISTLEBRIDGE_SMTP_HOST": "smtp.example.org",
            "WHISTLEBRIDGE_SMTP_PORT": "587",
            "WHISTLEBRIDGE_SMTP_SECURITY": "starttls",
            "WHISTLEBRIDGE_FROM": "reporter@example.org",
            "WHISTLEBRIDGE_SMTP_USERNAME": "reporter@example.org",
            "WHISTLEBRIDGE_SMTP_PASSWORD": "test-secret",
        }
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(
            report.smtplib, "SMTP", FakeSMTP
        ):
            result = report.send_package(
                output / "manifest.json", "safe-test-2026", ["bmw-supply-chain"], True
            )
        self.assertEqual(len(result), 1)
        self.assertEqual(len(FakeSMTP.instances), 1)
        sent = FakeSMTP.instances[0].messages
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][1], "reporter@example.org")
        self.assertEqual(sent[0][2], ["humanrights.sscm@bmwgroup.com"])

    def test_wrong_case_confirmation_is_rejected(self):
        self.write_case(make_case())
        output = self.root / "package"
        report.prepare_package(self.case_path, self.registry_path, output, False)
        with self.assertRaises(report.CaseError):
            report.send_package(
                output / "manifest.json", "wrong-case", ["bmw-supply-chain"], False
            )


if __name__ == "__main__":
    unittest.main()
