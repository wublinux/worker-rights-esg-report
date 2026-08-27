# Case input schema

The preparation script accepts UTF-8 JSON. Start from assets/case-template.json.

## Required top-level fields

- case_id: stable lowercase letters, numbers, periods, underscores, or hyphens; no worker name.
- title: neutral case title.
- company: name, country, and optional identifiers.
- incident: country, location, bilingual summaries, issue types, and seriousness/public-interest flags.
- reporter: anonymous, confidential, or identified; reply_to is optional during preparation.
- consent: explicit booleans for identity disclosure, third-party personal data, and public disclosure.
- claims: propositions with status, source IDs, and an include flag.
- sources: provenance records for evidence and public sources.
- routing_nexus: one good-faith routing rationale per proposed overseas recipient. Confidential contracts are not required.
- requested_remedies: proportionate actions requested from recipients.
- selected_recipients: IDs from recipient-registry.json.
- attachments: local files to hash and list. Only attach necessary, redacted copies.

## Claim object

Each claim contains:

- id: unique stable ID such as C1;
- text_zh and text_en: source-language proposition and reviewed translation;
- status: verified, first_hand, corroborated, disputed, or unverified;
- source_ids: one or more source IDs;
- include: whether the claim appears in drafts.

Unverified claims may be retained as research leads but are excluded from drafts. Disputed claims are shown with a warning and make the package non-sendable until the dispute is fairly described.

## Source object

Each source contains id, title, publisher, date, type, and either url or local_path. Supported types are official, company, first_hand, media, ngo, academic, and other. Set contains_personal_data accurately.

For a local file, the tool records SHA-256 and size. Missing files block sending. URLs are recorded but not downloaded; the investigator must open and authenticate them.

## Routing-nexus object

Each link contains:

- recipient_id: exact registry ID;
- entity: connected buyer, parent, or regulated enterprise;
- relationship: concise explanation of why the recipient may be connected;
- status: plausible, verified, uncertain, disputed, or expired;
- source_ids: public or first-hand signals supporting the rationale;
- notes: what is known, what remains confidential or unknown, and what the recipient should check internally.

Both plausible and verified rationales satisfy routing. Plausible may rely on a public customer list, export or product information, credible trade data, or first-hand operational knowledge. Say clearly that the reporter lacks access to confidential procurement records and ask the recipient to verify internally. A bare guess with no explainable connection is uncertain and does not satisfy routing.

A first-hand source may use a short note instead of attaching a confidential document. Do not expose customer codes, order numbers, trade secrets, or details that could identify the worker merely to prove routing.

## Issue types and regulatory routing

Use concrete issue types. Labour and supply-chain examples include termination, alleged_coerced_resignation, forced_labour, retaliation, discrimination, wage_violation, and unsafe_workplace. Listing and securities examples include listing_rule_breach, listing_document_misstatement, esg_disclosure_misstatement, material_omission, listed_issuer_governance, listed_company_misconduct, market_misconduct, public_offering_misconduct, false_or_misleading_disclosure, and corporate_fraud.

Adding a listing-related issue type is a factual assertion about disclosure or regulated conduct, not merely a strategy for increasing pressure. Identify the document or statement involved and support the claim separately.

## Consent

All three consent booleans must be present. False does not invalidate preparation. It changes what may be included and blocks channels that require public disclosure or identified victims. Consent is case-specific and can be withdrawn before sending.

## Registry freshness

The sender blocks recipient records older than 180 days. This is a backstop, not a guarantee: re-open every official page immediately before submission and update last_verified only after checking the channel, address, scope, and privacy terms.
