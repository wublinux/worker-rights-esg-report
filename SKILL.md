---
name: whistlebridge
description: Prepare evidence-based, privacy-preserving complaints for labour, supply-chain human-rights, ESG, listing-disclosure, and securities-regulatory channels. Use when a worker, union, NGO, journalist, or advocate needs to document alleged abuse or misleading corporate disclosures, identify plausible domestic or cross-border routes without obtaining confidential contracts, draft bilingual submissions, or operate the local Web/Docker workflow. Do not use for harassment, knowingly false accusations, market manipulation, publicity-only pressure, or bulk mail.
---

# WhistleBridge · 鸣桥

Turn a first-hand account or documented corporate-disclosure concern into a defensible complaint package. Treat regulatory and overseas reporting as a supplement to direct legal remedies, not a substitute.

## Non-negotiable safeguards

- Separate every claim into verified, first-hand, corroborated, disputed, or unverified. Never silently upgrade an allegation into fact.
- Prefer primary evidence and official sources. Do not rely only on social-media reposts or search snippets.
- Record a good-faith reason why each overseas recipient may be connected. Accept plausible public or first-hand signals; never require a worker to obtain or disclose confidential supply contracts.
- Label the connection as plausible or verified. State uncertainty and ask the recipient to check its own non-public procurement records. Do not target a recipient when no reasonable connection can be explained.
- Address each recipient separately and explain its nexus. Never mass-email, BCC, scrape addresses, or contact unrelated customers and investors.
- Minimise personal data. Redact identity numbers, home addresses, unrelated workers, signatures, bank details, medical data, and document metadata.
- Obtain the affected person's consent before disclosing identity or sensitive evidence. Warn that email headers, attachments, and accounts may reveal identity even when the body is anonymous.
- Do not send anything externally until the user has reviewed the exact drafts and explicitly approved every named recipient in the current conversation.
- Preserve domestic complaint, arbitration, and litigation deadlines. State that the package is not legal advice.
- Stop if the purpose is retaliation, coercion, market manipulation, doxxing, or knowingly false reporting.

## Workflow

1. Read references/evidence-and-privacy.md and collect the case in the structure documented in references/case-schema.md.
2. Build an evidence matrix. Record provenance, dates, direct knowledge, authenticity checks, contradictions, and disclosure risks.
3. Research the employer and alleged conduct using official notices, filings, company policies, public customer or market statements, trade signals, and first-hand materials. Do not ask the worker to obtain confidential contracts.
4. Read references/routing.md. Select the matching mode: local labour, supply-chain human rights, international mechanism, or listing/securities disclosure. A workplace incident may support a listing complaint only when a specific disclosure or listing-rule concern is identified.
5. Compare candidates with references/recipient-registry.json. Re-open each official source and update last_verified before use.
6. Explain why each selected channel is eligible, what it can realistically do, and what it cannot do. Ask the user to choose if materially different strategies remain.
7. Run the preparation tool:

       python3 scripts/report.py validate --case path/to/case.json
       python3 scripts/report.py prepare --case path/to/case.json --out complaint-package

   Or run the local Web interface with Docker as described in README.md.

8. Review complaint-package/risk-review.md, recipient-plan.md, evidence-index.csv, and every draft. Resolve all blockers before discussing delivery.
9. Ask for explicit, recipient-by-recipient approval. For email channels only, delivery requires the exact case ID and one approval flag per recipient:

       python3 scripts/report.py send --manifest complaint-package/manifest.json --confirm CASE_ID --approve-recipient RECIPIENT_ID --send

10. For web forms, provide the generated submission text and let the user submit it after reviewing the site's privacy and identity rules.

## Output standards

Produce a package containing:

- case-summary.md: a neutral chronology with fact-status labels;
- evidence-index.csv: source provenance and file hashes;
- recipient-plan.md: eligibility, nexus, expected remedy, and limitations;
- risk-review.md: privacy, retaliation, legal, evidentiary, and routing checks;
- drafts/: one tailored email or web-form draft per eligible recipient;
- manifest.json: immutable routing and delivery metadata.

Use neutral language such as "the affected workers report" for first-hand allegations and "the authority confirmed" only for official findings. Ask for investigation, preservation of records, non-retaliation, remedy, and a written response. Do not demand customer termination, sanctions, publicity, or compensation beyond what the evidence and channel support.

## Resources

- references/evidence-and-privacy.md: evidence grading, consent, redaction, and retaliation review.
- references/routing.md: recipient selection and jurisdiction rules.
- references/case-schema.md: input format and field meanings.
- references/recipient-registry.json: starter registry of official channels; verify before every use.
- assets/case-template.json: blank starter file.
- assets/generic-export-worker-case.json: fictional demonstration of plausible-nexus routing.

## Delivery boundary

Preparation is the default and is reversible. Sending is exceptional. The script refuses unapproved recipients, excessive batches, changed manifests, recipients with no explainable good-faith connection, or packages based only on unverified claims. It does not automate web forms or social-media publication.
