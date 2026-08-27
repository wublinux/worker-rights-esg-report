#!/usr/bin/env python3
"""Prepare and carefully deliver jurisdiction-matched worker-rights complaints.

The standard library is intentionally sufficient. Preparation is the default; email
delivery requires an exact case confirmation, individual recipient approvals, an
unchanged manifest, and an explicit --send flag.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import mimetypes
import os
import re
import smtplib
import ssl
import sys
from email import policy
from email.generator import BytesGenerator
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import make_msgid
from pathlib import Path
from typing import Any


SKILL_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = SKILL_ROOT / "references" / "recipient-registry.json"
CASE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,95}$")
CLAIM_STATUSES = {"verified", "first_hand", "corroborated", "disputed", "unverified"}
SOURCE_TYPES = {"official", "company", "first_hand", "media", "ngo", "academic", "other"}
NEXUS_STATUSES = {"verified", "plausible", "uncertain", "disputed", "expired"}
CHANNELS = {"email", "web_form", "directory"}
MAX_REGISTRY_AGE_DAYS = 180
MAX_EMAIL_RECIPIENTS = 5
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_TOTAL_ATTACHMENT_BYTES = 15 * 1024 * 1024


class CaseError(ValueError):
    """Raised for invalid or unsafe input."""


def load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CaseError(f"File not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise CaseError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise CaseError(f"Expected a JSON object in {path}")
    return data


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_line(value: Any) -> str:
    return " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split())


def safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-.")
    return cleaned[:100] or "draft"


def registry_index(registry: dict[str, Any]) -> dict[str, dict[str, Any]]:
    recipients = registry.get("recipients")
    if not isinstance(recipients, list):
        raise CaseError("Registry recipients must be a list")
    index: dict[str, dict[str, Any]] = {}
    for item in recipients:
        if not isinstance(item, dict) or not item.get("id"):
            raise CaseError("Every registry recipient needs an id")
        recipient_id = str(item["id"])
        if recipient_id in index:
            raise CaseError(f"Duplicate registry recipient id: {recipient_id}")
        if item.get("channel") not in CHANNELS:
            raise CaseError(f"Unsupported channel for {recipient_id}: {item.get('channel')}")
        index[recipient_id] = item
    return index


def resolve_local_path(case_dir: Path, value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (case_dir / path).resolve()


def routing_nexus_items(case: dict[str, Any]) -> list[dict[str, Any]]:
    """Return routing rationales, accepting the short-lived v1 field for compatibility."""
    items = case.get("routing_nexus")
    if items is None:
        items = case.get("business_links", [])
    return items if isinstance(items, list) else []


def attachment_items(case: dict[str, Any], case_dir: Path) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for raw in case.get("attachments", []):
        if isinstance(raw, str):
            item = {"local_path": raw, "contains_personal_data": False}
        elif isinstance(raw, dict):
            item = dict(raw)
        else:
            raise CaseError("Each attachment must be a path string or object")
        local_path = item.get("local_path")
        if not local_path:
            raise CaseError("Each attachment needs local_path")
        item["resolved_path"] = resolve_local_path(case_dir, str(local_path))
        result.append(item)
    return result


def validate_structure(
    case: dict[str, Any], registry: dict[str, Any], case_dir: Path
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    required = [
        "case_id",
        "title",
        "company",
        "incident",
        "reporter",
        "consent",
        "claims",
        "sources",
        "routing_nexus",
        "requested_remedies",
        "selected_recipients",
        "attachments",
    ]
    for key in required:
        if key not in case:
            errors.append(f"Missing top-level field: {key}")

    case_id = case.get("case_id")
    if not isinstance(case_id, str) or not CASE_ID_RE.fullmatch(case_id):
        errors.append("case_id must be 3-96 lowercase letters, numbers, dots, underscores, or hyphens")

    company = case.get("company")
    if not isinstance(company, dict) or not company.get("name") or not company.get("country"):
        errors.append("company needs name and country")

    incident = case.get("incident")
    if not isinstance(incident, dict):
        errors.append("incident must be an object")
    else:
        for field in ("country", "summary_zh", "summary_en", "issue_types"):
            if not incident.get(field):
                errors.append(f"incident needs {field}")
        for field in ("serious_or_systemic", "public_interest"):
            if not isinstance(incident.get(field), bool):
                errors.append(f"incident.{field} must be true or false")

    reporter = case.get("reporter")
    if not isinstance(reporter, dict) or reporter.get("mode") not in {
        "anonymous",
        "confidential",
        "identified",
    }:
        errors.append("reporter.mode must be anonymous, confidential, or identified")

    consent = case.get("consent")
    if not isinstance(consent, dict):
        errors.append("consent must be an object")
    else:
        for field in ("identity_disclosure", "third_party_personal_data", "public_disclosure"):
            if not isinstance(consent.get(field), bool):
                errors.append(f"consent.{field} must be true or false")

    sources = case.get("sources")
    source_ids: set[str] = set()
    source_by_id: dict[str, dict[str, Any]] = {}
    if not isinstance(sources, list) or not sources:
        errors.append("sources must be a non-empty list")
    else:
        for position, source in enumerate(sources, 1):
            if not isinstance(source, dict):
                errors.append(f"Source #{position} must be an object")
                continue
            source_id = source.get("id")
            if not source_id or source_id in source_ids:
                errors.append(f"Source #{position} has a missing or duplicate id")
                continue
            source_ids.add(str(source_id))
            source_by_id[str(source_id)] = source
            if source.get("type") not in SOURCE_TYPES:
                errors.append(f"Source {source_id} has unsupported type: {source.get('type')}")
            if not source.get("title") or not source.get("date"):
                errors.append(f"Source {source_id} needs title and date")
            if not source.get("url") and not source.get("local_path"):
                if source.get("type") != "first_hand" or not source.get("note"):
                    errors.append(f"Source {source_id} needs url, local_path, or a first_hand note")
            if source.get("local_path"):
                local_path = resolve_local_path(case_dir, str(source["local_path"]))
                if not local_path.is_file():
                    errors.append(f"Source {source_id} local file does not exist: {local_path}")
            if not isinstance(source.get("contains_personal_data"), bool):
                errors.append(f"Source {source_id}.contains_personal_data must be true or false")

    claims = case.get("claims")
    claim_ids: set[str] = set()
    if not isinstance(claims, list) or not claims:
        errors.append("claims must be a non-empty list")
    else:
        for position, claim in enumerate(claims, 1):
            if not isinstance(claim, dict):
                errors.append(f"Claim #{position} must be an object")
                continue
            claim_id = claim.get("id")
            if not claim_id or claim_id in claim_ids:
                errors.append(f"Claim #{position} has a missing or duplicate id")
                continue
            claim_ids.add(str(claim_id))
            if claim.get("status") not in CLAIM_STATUSES:
                errors.append(f"Claim {claim_id} has unsupported status: {claim.get('status')}")
            if not claim.get("text_zh") or not claim.get("text_en"):
                errors.append(f"Claim {claim_id} needs text_zh and text_en")
            if not isinstance(claim.get("include"), bool):
                errors.append(f"Claim {claim_id}.include must be true or false")
            claim_sources = claim.get("source_ids")
            if not isinstance(claim_sources, list) or not claim_sources:
                errors.append(f"Claim {claim_id} needs at least one source_id")
            else:
                for source_id in claim_sources:
                    if source_id not in source_ids:
                        errors.append(f"Claim {claim_id} references unknown source {source_id}")
            if claim.get("status") == "verified":
                types = {
                    source_by_id[source_id].get("type")
                    for source_id in claim.get("source_ids", [])
                    if source_id in source_by_id
                }
                if types and types <= {"media", "other"}:
                    warnings.append(
                        f"Claim {claim_id} is marked verified but has only media/other sources; obtain the primary source"
                    )

    links = case.get("routing_nexus")
    if not isinstance(links, list):
        errors.append("routing_nexus must be a list")
    else:
        for position, link in enumerate(links, 1):
            if not isinstance(link, dict):
                errors.append(f"Routing nexus #{position} must be an object")
                continue
            if not link.get("recipient_id") or not link.get("entity") or not link.get("relationship"):
                errors.append(f"Routing nexus #{position} needs recipient_id, entity, and relationship")
            if link.get("status") not in NEXUS_STATUSES:
                errors.append(f"Routing nexus #{position} has unsupported status: {link.get('status')}")
            link_sources = link.get("source_ids")
            if not isinstance(link_sources, list) or not link_sources:
                errors.append(f"Routing nexus #{position} needs source_ids")
            else:
                for source_id in link_sources:
                    if source_id not in source_ids:
                        errors.append(f"Routing nexus #{position} references unknown source {source_id}")

    remedies = case.get("requested_remedies")
    if not isinstance(remedies, list) or not remedies or not all(isinstance(x, str) and x.strip() for x in remedies):
        errors.append("requested_remedies must be a non-empty list of strings")

    selected = case.get("selected_recipients")
    try:
        recipients = registry_index(registry)
    except CaseError as exc:
        errors.append(str(exc))
        recipients = {}
    if not isinstance(selected, list) or not selected:
        errors.append("selected_recipients must be a non-empty list")
    else:
        if len(selected) != len(set(selected)):
            errors.append("selected_recipients contains duplicates")
        for recipient_id in selected:
            if recipient_id not in recipients:
                errors.append(f"Unknown selected recipient: {recipient_id}")

    try:
        attachments = attachment_items(case, case_dir)
    except CaseError as exc:
        errors.append(str(exc))
        attachments = []
    total_bytes = 0
    for item in attachments:
        path = item["resolved_path"]
        if not path.is_file():
            errors.append(f"Attachment does not exist: {path}")
            continue
        size = path.stat().st_size
        total_bytes += size
        if size > MAX_ATTACHMENT_BYTES:
            errors.append(f"Attachment exceeds 10 MiB: {path}")
    if total_bytes > MAX_TOTAL_ATTACHMENT_BYTES:
        errors.append("Attachments exceed the 15 MiB package limit")

    return errors, warnings


def requirement_assessment(
    case: dict[str, Any], recipient: dict[str, Any]
) -> tuple[list[str], str, bool]:
    blockers: list[str] = []
    requirements = recipient.get("requirements", {})
    recipient_id = recipient["id"]
    links = [
        link
        for link in routing_nexus_items(case)
        if link.get("recipient_id") == recipient_id
    ]
    usable_nexus = [
        link for link in links if link.get("status") in {"verified", "plausible"}
    ]
    nexus = "No overseas business nexus is required by this registry entry."
    needs_internal_verification = False
    if requirements.get("plausible_nexus"):
        if not usable_nexus:
            blockers.append("No good-faith, explainable basis for routing to this recipient")
            if links:
                nexus = "; ".join(
                    f"{safe_line(link.get('status'))}: {safe_line(link.get('relationship'))}"
                    for link in links
                )
            else:
                nexus = "No routing-nexus record supplied."
        else:
            nexus = "; ".join(
                f"{safe_line(link.get('status'))} — {safe_line(link.get('entity'))}: {safe_line(link.get('relationship'))}"
                for link in usable_nexus
            )
            needs_internal_verification = any(
                link.get("status") == "plausible" for link in usable_nexus
            )

    incident = case.get("incident", {})
    consent = case.get("consent", {})
    required_issues = set(requirements.get("issue_any", []))
    case_issues = set(incident.get("issue_types", []))
    if required_issues and not required_issues.intersection(case_issues):
        blockers.append(
            "Issue type does not match this channel; identify a listing, disclosure, securities, or other in-scope concern"
        )
    if requirements.get("identity_disclosure_consent") and not consent.get("identity_disclosure"):
        blockers.append("This channel requires identity disclosure consent")
    if requirements.get("serious_or_systemic") and not incident.get("serious_or_systemic"):
        blockers.append("Case is not marked serious or systemic for this mechanism")
    if requirements.get("public_interest") and not incident.get("public_interest"):
        blockers.append("Case is not marked as a public-interest matter")
    if requirements.get("public_disclosure_consent") and not consent.get("public_disclosure"):
        blockers.append("Affected-person consent for public disclosure is absent")

    if requirements.get("non_media_evidence"):
        sources = {source["id"]: source for source in case.get("sources", [])}
        included = [claim for claim in case.get("claims", []) if claim.get("include")]
        source_types = {
            sources[source_id].get("type")
            for claim in included
            for source_id in claim.get("source_ids", [])
            if source_id in sources
        }
        if not source_types.intersection({"official", "company", "first_hand", "ngo", "academic"}):
            blockers.append("Submission appears to rely exclusively on media or other secondary material")

    try:
        last_verified = dt.date.fromisoformat(str(recipient.get("last_verified")))
        age = (dt.date.today() - last_verified).days
        if age > MAX_REGISTRY_AGE_DAYS:
            blockers.append(f"Recipient details are stale ({age} days old); re-verify the official source")
        if age < -2:
            blockers.append("Recipient last_verified date is unexpectedly in the future")
    except ValueError:
        blockers.append("Recipient last_verified is missing or invalid")

    return blockers, nexus, needs_internal_verification


def assess_case(
    case: dict[str, Any], registry: dict[str, Any], case_dir: Path
) -> dict[str, Any]:
    errors, warnings = validate_structure(case, registry, case_dir)
    global_blockers: list[str] = []
    if case.get("demo_only") is True:
        global_blockers.append("Case is marked demo_only and cannot be delivered")
    included = [claim for claim in case.get("claims", []) if claim.get("include")]
    if not any(claim.get("status") in {"verified", "first_hand", "corroborated"} for claim in included):
        global_blockers.append("No included claim has a usable evidence grade")
    for claim in included:
        if claim.get("status") == "unverified":
            global_blockers.append(f"Included claim {claim.get('id')} is unverified")
        elif claim.get("status") == "disputed":
            global_blockers.append(f"Included claim {claim.get('id')} is disputed and needs balanced resolution")

    consent = case.get("consent", {})
    personal_sources = [
        source.get("id")
        for source in case.get("sources", [])
        if source.get("contains_personal_data")
    ]
    personal_attachments = []
    try:
        personal_attachments = [
            str(item.get("local_path"))
            for item in attachment_items(case, case_dir)
            if item.get("contains_personal_data")
        ]
    except CaseError:
        pass
    if (personal_sources or personal_attachments) and not (
        consent.get("identity_disclosure") or consent.get("third_party_personal_data")
    ):
        global_blockers.append("Personal-data evidence is selected without matching disclosure consent")

    try:
        recipients = registry_index(registry)
    except CaseError:
        recipients = {}
    recipient_results: list[dict[str, Any]] = []
    for recipient_id in case.get("selected_recipients", []):
        recipient = recipients.get(recipient_id)
        if not recipient:
            continue
        blockers, nexus, needs_internal_verification = requirement_assessment(case, recipient)
        combined = list(dict.fromkeys(global_blockers + blockers))
        eligible = not errors and not combined
        recipient_results.append(
            {
                "id": recipient_id,
                "name": recipient.get("name"),
                "channel": recipient.get("channel"),
                "category": recipient.get("category", "worker_rights"),
                "email": recipient.get("email"),
                "url": recipient.get("url"),
                "official_source": recipient.get("official_source"),
                "last_verified": recipient.get("last_verified"),
                "scope": recipient.get("scope"),
                "expected_remedy": recipient.get("expected_remedy"),
                "limitations": recipient.get("limitations"),
                "nexus": nexus,
                "needs_internal_nexus_verification": needs_internal_verification,
                "blockers": combined,
                "eligible": eligible,
                "email_sendable": eligible and recipient.get("channel") == "email" and bool(recipient.get("email")),
            }
        )

    return {
        "errors": errors,
        "warnings": warnings,
        "global_blockers": list(dict.fromkeys(global_blockers)),
        "recipients": recipient_results,
    }


def claim_label(status: str) -> str:
    return {
        "verified": "VERIFIED / 已核实",
        "first_hand": "FIRST-HAND / 当事人陈述",
        "corroborated": "CORROBORATED / 已有佐证的陈述",
        "disputed": "DISPUTED / 存在争议",
        "unverified": "UNVERIFIED / 未核实",
    }.get(status, status.upper())


def render_case_summary(case: dict[str, Any]) -> str:
    company = case["company"]
    incident = case["incident"]
    lines = [
        f"# {case['title']}",
        "",
        f"- Case ID: {case['case_id']}",
        f"- Employer: {company['name']}",
        f"- Incident location: {incident.get('location', '')}, {incident['country']}",
        f"- Reporter mode: {case['reporter']['mode']}",
        "",
        "## Neutral summary",
        "",
        incident["summary_en"],
        "",
        incident["summary_zh"],
        "",
        "## Included claims",
        "",
    ]
    for claim in case["claims"]:
        if not claim.get("include") or claim.get("status") == "unverified":
            continue
        lines.extend(
            [
                f"### {claim['id']} — {claim_label(claim['status'])}",
                "",
                claim["text_en"],
                "",
                claim["text_zh"],
                "",
                f"Sources: {', '.join(claim['source_ids'])}",
                "",
            ]
        )
    excluded = [
        claim
        for claim in case["claims"]
        if not claim.get("include") or claim.get("status") == "unverified"
    ]
    if excluded:
        lines.extend(["## Excluded research leads", ""])
        for claim in excluded:
            lines.append(f"- {claim['id']} [{claim_label(claim['status'])}]: {claim['text_en']}")
        lines.append("")
    lines.extend(
        [
            "## Requested remedies",
            "",
            *[f"- {item}" for item in case["requested_remedies"]],
            "",
            "This package is an evidence-organising aid, not legal advice. Overseas reporting does not suspend domestic deadlines.",
            "",
        ]
    )
    return "\n".join(lines)


def render_recipient_plan(assessment: dict[str, Any]) -> str:
    lines = ["# Recipient plan", ""]
    for item in assessment["recipients"]:
        lines.extend(
            [
                f"## {item['name']} ({item['id']})",
                "",
                f"- Channel: {item['channel']}",
                f"- Eligibility: {'PASS' if item['eligible'] else 'BLOCKED'}",
                f"- Nexus: {item['nexus']}",
                f"- Recipient asked to verify confidential relationship internally: {item['needs_internal_nexus_verification']}",
                f"- Scope: {item['scope']}",
                f"- Expected remedy: {item['expected_remedy']}",
                f"- Limitations: {item['limitations']}",
                f"- Official source: {item['official_source']}",
                f"- Last verified: {item['last_verified']}",
            ]
        )
        if item["blockers"]:
            lines.append("- Blockers:")
            lines.extend(f"  - {blocker}" for blocker in item["blockers"])
        lines.append("")
    return "\n".join(lines)


def render_risk_review(case: dict[str, Any], assessment: dict[str, Any]) -> str:
    consent = case["consent"]
    lines = [
        "# Risk review",
        "",
        f"- Structural validation: {'PASS' if not assessment['errors'] else 'FAIL'}",
        f"- Identity disclosure consent: {consent['identity_disclosure']}",
        f"- Third-party personal-data consent: {consent['third_party_personal_data']}",
        f"- Public disclosure consent: {consent['public_disclosure']}",
        "- Domestic deadlines checked: NOT AUTOMATICALLY VERIFIED — obtain local advice.",
        "- Retaliation plan checked: NOT AUTOMATICALLY VERIFIED — review before any submission.",
        "- Attachment metadata redacted: NOT AUTOMATICALLY VERIFIED — inspect manually.",
        "",
    ]
    if assessment["errors"]:
        lines.extend(["## Validation errors", "", *[f"- {item}" for item in assessment["errors"]], ""])
    if assessment["global_blockers"]:
        lines.extend(
            ["## Global delivery blockers", "", *[f"- {item}" for item in assessment["global_blockers"]], ""]
        )
    if assessment["warnings"]:
        lines.extend(["## Warnings", "", *[f"- {item}" for item in assessment["warnings"]], ""])
    lines.extend(
        [
            "## Mandatory human review",
            "",
            "Confirm factual accuracy, translation, recipient nexus, consent, anonymity limits, publication rules, proportionality, and current channel details. Review every draft. Preparation does not authorise delivery.",
            "",
        ]
    )
    return "\n".join(lines)


def render_body(case: dict[str, Any], recipient: dict[str, Any]) -> str:
    sources = {source["id"]: source for source in case["sources"]}
    included = [
        claim
        for claim in case["claims"]
        if claim.get("include") and claim.get("status") != "unverified"
    ]
    regulatory_category = recipient.get("category") in {
        "listing_disclosure",
        "securities_regulation",
    }
    concern_label = (
        "corporate disclosure and regulatory concern"
        if regulatory_category
        else "labour and human-rights concern"
    )
    lines = [
        f"Case ID: {case['case_id']}",
        f"Reporter mode: {case['reporter']['mode']}",
        "Confidentiality request: Please protect the reporter and affected workers from identification and retaliation to the fullest extent permitted by your process.",
        "",
        "Dear recipient team,",
        "",
        f"I am submitting a {concern_label} regarding {case['company']['name']} in {case['incident'].get('location', case['incident']['country'])}.",
        "",
        "Why this channel is relevant:",
        recipient["nexus"],
    ]
    if recipient.get("needs_internal_nexus_verification"):
        lines.extend(
            [
                "",
                "The reporter does not have access to confidential procurement or supplier records. The routing basis above is provided in good faith and is not an assertion that a current contract has been independently confirmed. Please check your internal procurement and due-diligence systems and protect any identifying details.",
                "",
                "举报人无法接触涉密采购或供应商记录。上述投递依据属于善意合理线索，并非声称已经独立确认当前合同关系。请使用贵方内部采购和尽职调查系统核查，并保护可能识别员工身份的信息。",
            ]
        )
    lines.extend(
        [
        "",
        "Neutral summary:",
        case["incident"]["summary_en"],
        "",
        "Claims and evidence status:",
        ]
    )
    disclosure_reference = safe_line(case.get("incident", {}).get("disclosure_reference"))
    if disclosure_reference:
        lines.extend(
            [
                "",
                f"Relevant listing, ESG, or public disclosure: {disclosure_reference}",
            ]
        )
    for claim in included:
        lines.append(f"- {claim['id']} [{claim_label(claim['status'])}]: {claim['text_en']}")
        source_titles = [sources[source_id]["title"] for source_id in claim["source_ids"] if source_id in sources]
        lines.append(f"  Sources: {'; '.join(source_titles)}")
    lines.extend(["", "Requested actions:"])
    lines.extend(f"- {item}" for item in case["requested_remedies"])
    lines.extend(
        [
            "",
            "Please confirm receipt, explain whether this matter falls within your mandate, preserve relevant information, and describe any investigation or remedy process available. If this is not the correct channel, please identify the appropriate official channel where permissible.",
            "",
            "The submission distinguishes verified facts from first-hand, corroborated, disputed, and unverified material. Unverified research leads are not included as factual allegations. This submission is not a request for publicity or automatic commercial sanctions.",
            "",
            "中文摘要：",
            case["incident"]["summary_zh"],
            "",
            "此材料仅请求依法依规调查、保护举报人与受影响员工、保存记录并提供适当补救；未核实线索未作为事实指控。",
            "",
            "Sincerely,",
            "Reporter identity withheld or supplied separately according to the selected mode",
            "",
        ]
    )
    return "\n".join(lines)


def add_attachments(message: EmailMessage, case: dict[str, Any], case_dir: Path) -> None:
    for item in attachment_items(case, case_dir):
        path: Path = item["resolved_path"]
        mime, _ = mimetypes.guess_type(path.name)
        if mime and "/" in mime:
            maintype, subtype = mime.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"
        message.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name)


def write_email_draft(
    path: Path,
    case: dict[str, Any],
    recipient: dict[str, Any],
    case_dir: Path,
) -> None:
    message = EmailMessage()
    message["From"] = "REPORTER_EMAIL"
    message["To"] = safe_line(recipient["email"])
    message["Subject"] = safe_line(
        f"Confidential {('listing and disclosure' if recipient.get('category') in {'listing_disclosure', 'securities_regulation'} else 'labour and human-rights')} concern — {case['company']['name']} — {case['case_id']}"
    )
    reply_to = safe_line(case.get("reporter", {}).get("reply_to"))
    if reply_to:
        message["Reply-To"] = reply_to
    message.set_content(render_body(case, recipient))
    add_attachments(message, case, case_dir)
    with path.open("wb") as handle:
        BytesGenerator(handle, policy=policy.default).flatten(message)


def write_manual_draft(path: Path, case: dict[str, Any], recipient: dict[str, Any]) -> None:
    content = "\n".join(
        [
            f"# Manual submission — {recipient['name']}",
            "",
            f"- Channel: {recipient['channel']}",
            f"- URL: {recipient['url']}",
            f"- Last verified: {recipient['last_verified']}",
            "- Automation: disabled; review the site's current privacy and identity rules, then submit manually.",
            "",
            "## Proposed submission text",
            "",
            render_body(case, recipient),
        ]
    )
    path.write_text(content, encoding="utf-8")


def write_blocked_note(path: Path, recipient: dict[str, Any]) -> None:
    lines = [
        f"# BLOCKED — {recipient['name']}",
        "",
        "No submission draft was generated because the routing or evidence gate failed.",
        "",
        *[f"- {blocker}" for blocker in recipient["blockers"]],
        "",
        f"Official source to re-check: {recipient['official_source']}",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_evidence_index(path: Path, case: dict[str, Any], case_dir: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "id",
                "title",
                "publisher",
                "date",
                "type",
                "url",
                "local_path",
                "note",
                "sha256",
                "bytes",
                "contains_personal_data",
            ],
        )
        writer.writeheader()
        for source in case["sources"]:
            local_path = source.get("local_path", "")
            digest = ""
            size: int | str = ""
            if local_path:
                resolved = resolve_local_path(case_dir, str(local_path))
                if resolved.is_file():
                    digest = sha256_file(resolved)
                    size = resolved.stat().st_size
            writer.writerow(
                {
                    "id": source["id"],
                    "title": source["title"],
                    "publisher": source.get("publisher", ""),
                    "date": source.get("date", ""),
                    "type": source.get("type", ""),
                    "url": source.get("url", ""),
                    "local_path": local_path,
                    "note": source.get("note", ""),
                    "sha256": digest,
                    "bytes": size,
                    "contains_personal_data": source.get("contains_personal_data", False),
                }
            )


def package_hashes(output_dir: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for path in sorted(output_dir.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            hashes[str(path.relative_to(output_dir))] = sha256_file(path)
    return hashes


def manifest_digest(manifest: dict[str, Any]) -> str:
    payload = dict(manifest)
    payload.pop("manifest_digest", None)
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(canonical)


def prepare_package(
    case_path: Path, registry_path: Path, output_dir: Path, overwrite: bool
) -> dict[str, Any]:
    case = load_json(case_path)
    registry = load_json(registry_path)
    case_dir = case_path.resolve().parent
    assessment = assess_case(case, registry, case_dir)
    if assessment["errors"]:
        raise CaseError("Cannot prepare package:\n- " + "\n- ".join(assessment["errors"]))
    if output_dir.exists() and any(output_dir.iterdir()) and not overwrite:
        raise CaseError(f"Output directory is not empty: {output_dir}. Use --overwrite to replace generated files.")
    output_dir.mkdir(parents=True, exist_ok=True)
    drafts_dir = output_dir / "drafts"
    drafts_dir.mkdir(exist_ok=True)

    (output_dir / "case-summary.md").write_text(render_case_summary(case), encoding="utf-8")
    (output_dir / "recipient-plan.md").write_text(render_recipient_plan(assessment), encoding="utf-8")
    (output_dir / "risk-review.md").write_text(render_risk_review(case, assessment), encoding="utf-8")
    write_evidence_index(output_dir / "evidence-index.csv", case, case_dir)

    manifest_recipients: list[dict[str, Any]] = []
    for recipient in assessment["recipients"]:
        stem = safe_filename(recipient["id"])
        if not recipient["eligible"]:
            draft_path = drafts_dir / f"{stem}-BLOCKED.md"
            write_blocked_note(draft_path, recipient)
        elif recipient["channel"] == "email":
            draft_path = drafts_dir / f"{stem}.eml"
            write_email_draft(draft_path, case, recipient, case_dir)
        else:
            draft_path = drafts_dir / f"{stem}.md"
            write_manual_draft(draft_path, case, recipient)
        manifest_recipients.append(
            {
                "id": recipient["id"],
                "name": recipient["name"],
                "channel": recipient["channel"],
                "email": recipient.get("email"),
                "eligible": recipient["eligible"],
                "email_sendable": recipient["email_sendable"],
                "blockers": recipient["blockers"],
                "draft_path": str(draft_path.relative_to(output_dir)),
            }
        )

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "case_id": case["case_id"],
        "case_title": case["title"],
        "registry_sha256": sha256_file(registry_path),
        "preparation_only": True,
        "warnings": assessment["warnings"],
        "global_blockers": assessment["global_blockers"],
        "recipients": manifest_recipients,
    }
    manifest["file_hashes"] = package_hashes(output_dir)
    manifest["manifest_digest"] = manifest_digest(manifest)
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest


def verify_manifest(manifest_path: Path, manifest: dict[str, Any]) -> None:
    expected_digest = manifest.get("manifest_digest")
    if not expected_digest or expected_digest != manifest_digest(manifest):
        raise CaseError("Manifest digest mismatch; re-run prepare")
    output_dir = manifest_path.resolve().parent
    expected_hashes = manifest.get("file_hashes")
    if not isinstance(expected_hashes, dict):
        raise CaseError("Manifest file_hashes are missing")
    for relative, expected in expected_hashes.items():
        path = (output_dir / relative).resolve()
        try:
            path.relative_to(output_dir)
        except ValueError as exc:
            raise CaseError(f"Manifest path escapes package: {relative}") from exc
        if not path.is_file() or sha256_file(path) != expected:
            raise CaseError(f"Package file changed or is missing: {relative}; re-run prepare")


def smtp_config() -> dict[str, Any]:
    def setting(new_name: str, legacy_name: str, default: str = "") -> str:
        return os.environ.get(new_name, os.environ.get(legacy_name, default)).strip()

    host = setting("WHISTLEBRIDGE_SMTP_HOST", "WRER_SMTP_HOST")
    from_addr = setting("WHISTLEBRIDGE_FROM", "WRER_FROM")
    if not host or not from_addr:
        raise CaseError("Set WHISTLEBRIDGE_SMTP_HOST and WHISTLEBRIDGE_FROM before sending")
    security = setting("WHISTLEBRIDGE_SMTP_SECURITY", "WRER_SMTP_SECURITY", "starttls").lower()
    if security not in {"starttls", "ssl", "none"}:
        raise CaseError("WHISTLEBRIDGE_SMTP_SECURITY must be starttls, ssl, or none")
    default_port = 465 if security == "ssl" else 587
    try:
        port = int(setting("WHISTLEBRIDGE_SMTP_PORT", "WRER_SMTP_PORT", str(default_port)))
    except ValueError as exc:
        raise CaseError("WHISTLEBRIDGE_SMTP_PORT must be an integer") from exc
    return {
        "host": host,
        "port": port,
        "from_addr": from_addr,
        "username": setting("WHISTLEBRIDGE_SMTP_USERNAME", "WRER_SMTP_USERNAME"),
        "password": os.environ.get(
            "WHISTLEBRIDGE_SMTP_PASSWORD", os.environ.get("WRER_SMTP_PASSWORD", "")
        ),
        "security": security,
    }


def send_package(
    manifest_path: Path,
    confirm: str,
    approved_ids: list[str],
    really_send: bool,
) -> list[dict[str, str]]:
    manifest = load_json(manifest_path)
    verify_manifest(manifest_path, manifest)
    case_id = manifest.get("case_id")
    if confirm != case_id:
        raise CaseError("--confirm must exactly match the manifest case_id")
    if not approved_ids:
        raise CaseError("Approve each recipient with a separate --approve-recipient flag")
    if len(approved_ids) != len(set(approved_ids)):
        raise CaseError("Duplicate recipient approval")
    if len(approved_ids) > MAX_EMAIL_RECIPIENTS:
        raise CaseError(f"At most {MAX_EMAIL_RECIPIENTS} recipients may be sent per invocation")

    recipients = {item["id"]: item for item in manifest.get("recipients", [])}
    selected: list[dict[str, Any]] = []
    for recipient_id in approved_ids:
        recipient = recipients.get(recipient_id)
        if not recipient:
            raise CaseError(f"Approved recipient is not in the manifest: {recipient_id}")
        if not recipient.get("email_sendable"):
            reasons = "; ".join(recipient.get("blockers", [])) or "channel is not email-sendable"
            raise CaseError(f"Recipient {recipient_id} is blocked: {reasons}")
        selected.append(recipient)

    preview = [
        {
            "id": item["id"],
            "name": item["name"],
            "email": item["email"],
            "draft_path": item["draft_path"],
        }
        for item in selected
    ]
    if not really_send:
        return preview

    config = smtp_config()
    context = ssl.create_default_context()
    if config["security"] == "ssl":
        smtp: smtplib.SMTP = smtplib.SMTP_SSL(
            config["host"], config["port"], context=context, timeout=30
        )
    else:
        smtp = smtplib.SMTP(config["host"], config["port"], timeout=30)
    results: list[dict[str, str]] = []
    try:
        smtp.ehlo()
        if config["security"] == "starttls":
            smtp.starttls(context=context)
            smtp.ehlo()
        if config["username"]:
            smtp.login(config["username"], config["password"])
        package_dir = manifest_path.resolve().parent
        for recipient in selected:
            draft_path = package_dir / recipient["draft_path"]
            message = BytesParser(policy=policy.default).parsebytes(draft_path.read_bytes())
            if message.get("From"):
                message.replace_header("From", config["from_addr"])
            else:
                message["From"] = config["from_addr"]
            if message.get("To"):
                message.replace_header("To", recipient["email"])
            else:
                message["To"] = recipient["email"]
            if not message.get("Message-ID"):
                message["Message-ID"] = make_msgid()
            smtp.send_message(message, from_addr=config["from_addr"], to_addrs=[recipient["email"]])
            results.append(
                {
                    "id": recipient["id"],
                    "email": recipient["email"],
                    "message_id": str(message["Message-ID"]),
                    "sent_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                }
            )
    finally:
        try:
            smtp.quit()
        except smtplib.SMTPException:
            smtp.close()
    return results


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prepare evidence-based worker-rights complaint packages; sending is opt-in and gated."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_parser = subparsers.add_parser("validate", help="Validate a case and show routing gates")
    validate_parser.add_argument("--case", required=True, type=Path)
    validate_parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)

    prepare_parser = subparsers.add_parser("prepare", help="Generate a reviewable complaint package")
    prepare_parser.add_argument("--case", required=True, type=Path)
    prepare_parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    prepare_parser.add_argument("--out", required=True, type=Path)
    prepare_parser.add_argument("--overwrite", action="store_true")

    send_parser = subparsers.add_parser("send", help="Deliver individually approved email drafts")
    send_parser.add_argument("--manifest", required=True, type=Path)
    send_parser.add_argument("--confirm", required=True)
    send_parser.add_argument("--approve-recipient", action="append", default=[])
    send_parser.add_argument("--send", action="store_true", help="Actually connect to SMTP; omit for preview")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "validate":
            case = load_json(args.case)
            registry = load_json(args.registry)
            assessment = assess_case(case, registry, args.case.resolve().parent)
            print(json.dumps(assessment, indent=2, ensure_ascii=False))
            return 1 if assessment["errors"] else 0
        if args.command == "prepare":
            manifest = prepare_package(args.case, args.registry, args.out, args.overwrite)
            print(
                json.dumps(
                    {
                        "package": str(args.out.resolve()),
                        "case_id": manifest["case_id"],
                        "recipients": manifest["recipients"],
                        "warnings": manifest["warnings"],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 0
        if args.command == "send":
            results = send_package(
                args.manifest, args.confirm, args.approve_recipient, args.send
            )
            print(json.dumps({"mode": "sent" if args.send else "preview", "recipients": results}, indent=2))
            return 0
    except (CaseError, OSError, smtplib.SMTPException) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
