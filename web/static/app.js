"use strict";

const state = {
  config: null,
  packageId: null,
  caseId: null,
  downloadUrl: null,
  preparedRecipients: [],
};

const listingIssues = new Set([
  "esg_disclosure_misstatement",
  "material_omission",
  "listing_document_misstatement",
  "listing_rule_breach",
  "listed_issuer_governance",
  "false_or_misleading_disclosure",
  "corporate_fraud",
  "market_misconduct",
  "public_offering_misconduct",
  "listed_company_misconduct",
]);

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

function authHeaders() {
  const headers = { "Content-Type": "application/json" };
  const token = $("#web-token").value.trim();
  if (token) headers["X-WhistleBridge-Token"] = token;
  return headers;
}

async function requestJson(path, options = {}) {
  const response = await fetch(path, options);
  const payload = await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
  if (!response.ok || payload.ok === false) {
    throw new Error(payload.error || `请求失败：HTTP ${response.status}`);
  }
  return payload;
}

function textElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.textContent = text;
  return element;
}

function categoryGroup(category) {
  if (category === "domestic_labour") return "domestic_labour";
  if (category === "listing_disclosure" || category === "securities_regulation") return "listing";
  if (category === "international_human_rights" || category === "public_accountability" || category === "responsible_business") return "international";
  return "supply_chain";
}

function renderRecipients(recipients) {
  const grid = $("#recipient-grid");
  grid.replaceChildren();
  recipients.forEach((recipient) => {
    const card = document.createElement("article");
    card.className = "recipient-card";
    card.dataset.category = categoryGroup(recipient.category);
    card.dataset.recipientId = recipient.id;

    const selection = document.createElement("label");
    selection.className = "recipient-select";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "recipient-checkbox";
    checkbox.value = recipient.id;
    checkbox.setAttribute("aria-label", `选择 ${recipient.name}`);
    const copy = document.createElement("span");
    copy.append(textElement("strong", "", recipient.name));
    copy.append(textElement("small", "", recipient.scope));
    selection.append(checkbox, copy);

    const meta = document.createElement("div");
    meta.className = "recipient-meta";
    meta.append(
      textElement("span", "", recipient.country),
      textElement("span", "", recipient.channel === "email" ? "EMAIL" : "WEB FORM"),
      textElement("span", "", `核验 ${recipient.last_verified}`),
    );

    const nexus = document.createElement("div");
    nexus.className = "nexus-fields";
    if (recipient.requirements && recipient.requirements.plausible_nexus) {
      const nexusLabel = document.createElement("label");
      nexusLabel.textContent = "为什么认为这个渠道可能有关？";
      const textarea = document.createElement("textarea");
      textarea.className = "nexus-text";
      textarea.placeholder = "可写公开客户名单、出口产品、第一手工作知识等；无需合同或客户代码。";
      nexusLabel.append(textarea);
      const statusLabel = document.createElement("label");
      statusLabel.textContent = "关联把握";
      const select = document.createElement("select");
      select.className = "nexus-status";
      const plausible = new Option("合理线索，请对方内部核查", "plausible");
      const verified = new Option("已由独立材料确认", "verified");
      select.add(plausible);
      select.add(verified);
      statusLabel.append(select);
      nexus.append(nexusLabel, statusLabel);
    } else {
      nexus.append(textElement("small", "", "此渠道不要求商业关联说明，但仍会检查问题类型和隐私条件。"));
    }

    checkbox.addEventListener("change", () => {
      card.classList.toggle("selected", checkbox.checked);
    });

    card.append(selection, meta, nexus);
    card.title = recipient.limitations || "";
    grid.append(card);
  });
}

function selectedIssueTypes() {
  return $$("input[name='issue']:checked").map((input) => input.value);
}

function slugCaseId() {
  const existing = $("#case-id").value.trim();
  if (existing) return existing;
  const company = $("#company-name").value
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "")
    .slice(0, 36);
  const now = new Date();
  const date = now.toISOString().slice(0, 10).replaceAll("-", "");
  const time = now.toTimeString().slice(0, 5).replace(":", "");
  const value = `${company || "case"}-${date}-${time}`;
  $("#case-id").value = value;
  return value;
}

function selectedRecipientCards() {
  return $$(".recipient-card.selected");
}

function buildCase() {
  const form = $("#case-form");
  if (!form.reportValidity()) throw new Error("请先填写所有必填字段。");
  const issues = selectedIssueTypes();
  if (!issues.length) throw new Error("请至少选择一种问题类型。");
  const selectedCards = selectedRecipientCards();
  if (!selectedCards.length) throw new Error("请至少选择一个投诉渠道。");
  const disclosureReference = $("#disclosure-reference").value.trim();
  if (issues.some((issue) => listingIssues.has(issue)) && !disclosureReference) {
    throw new Error("选择上市或证券问题时，请填写相关上市文件、ESG 报告或公告。");
  }

  const sourceType = $("#source-type").value;
  const sourceUrl = $("#source-url").value.trim();
  const sourceNote = $("#source-note").value.trim();
  if (sourceType !== "first_hand" && !sourceUrl) {
    throw new Error("政府、公司、媒体或研究来源需要填写网址。");
  }

  const today = new Date().toISOString().slice(0, 10);
  const sources = [{
    id: "S1",
    title: "Reporter-provided source for core claim",
    publisher: sourceType === "first_hand" ? "Affected worker or direct witness" : "Source named by reporter",
    date: today,
    type: sourceType,
    contains_personal_data: false,
  }];
  if (sourceUrl) sources[0].url = sourceUrl;
  if (!sourceUrl) sources[0].note = sourceNote || "First-hand account; identifying details withheld for safety.";

  const routingNexus = [];
  selectedCards.forEach((card, index) => {
    const recipientId = card.dataset.recipientId;
    const recipient = state.config.recipients.find((item) => item.id === recipientId);
    if (!recipient || !recipient.requirements || !recipient.requirements.plausible_nexus) return;
    const relationship = card.querySelector(".nexus-text").value.trim();
    if (!relationship) throw new Error(`请说明为什么 ${recipient.name} 可能有关联。`);
    const sourceId = `R${index + 1}`;
    sources.push({
      id: sourceId,
      title: `Good-faith routing basis for ${recipient.name}`,
      publisher: "Reporter",
      date: today,
      type: "first_hand",
      note: relationship,
      contains_personal_data: false,
    });
    routingNexus.push({
      recipient_id: recipientId,
      entity: recipient.name,
      relationship,
      status: card.querySelector(".nexus-status").value,
      source_ids: [sourceId],
      notes: "The reporter cannot access confidential procurement records; recipient is asked to verify internally.",
    });
  });

  const identityConsent = $("#consent-identity").checked;
  return {
    case_id: slugCaseId(),
    title: `Concern regarding ${$("#company-name").value.trim()}`,
    company: {
      name: $("#company-name").value.trim(),
      country: $("#company-country").value.trim().toUpperCase(),
      identifiers: [],
    },
    incident: {
      country: $("#company-country").value.trim().toUpperCase(),
      location: $("#location").value.trim(),
      start_date: today,
      end_date: today,
      summary_zh: $("#summary-zh").value.trim(),
      summary_en: $("#summary-en").value.trim(),
      disclosure_reference: disclosureReference,
      issue_types: issues,
      serious_or_systemic: issues.includes("forced_labour") || issues.includes("retaliation"),
      public_interest: issues.some((issue) => listingIssues.has(issue)),
    },
    reporter: {
      mode: identityConsent ? "confidential" : "anonymous",
      reply_to: "",
    },
    consent: {
      identity_disclosure: identityConsent,
      third_party_personal_data: $("#consent-third-party").checked,
      public_disclosure: $("#consent-public").checked,
    },
    claims: [{
      id: "C1",
      text_zh: $("#claim-zh").value.trim(),
      text_en: $("#claim-en").value.trim(),
      status: $("#claim-status").value,
      source_ids: ["S1"],
      include: true,
    }],
    sources,
    routing_nexus: routingNexus,
    requested_remedies: [
      "Assess whether this matter falls within the recipient's mandate and preserve relevant records.",
      "Where a business relationship is non-public, check internal procurement and due-diligence systems rather than requiring workers to produce confidential contracts.",
      "Protect affected people from retaliation and provide a written description of available investigation or remedy steps.",
    ],
    selected_recipients: selectedCards.map((card) => card.dataset.recipientId),
    attachments: [],
  };
}

function setStatus(message, kind = "") {
  const status = $("#status-message");
  status.className = `status-message ${kind}`.trim();
  status.textContent = message;
}

function renderAssessment(assessment) {
  const section = $("#result-section");
  const container = $("#assessment-results");
  section.hidden = false;
  container.replaceChildren();
  if (assessment.errors && assessment.errors.length) {
    setStatus(`案件结构存在 ${assessment.errors.length} 个问题。`, "error");
  } else {
    const passes = assessment.recipients.filter((item) => item.eligible).length;
    setStatus(`${passes} 个渠道通过，${assessment.recipients.length - passes} 个渠道需要补充信息。`, passes ? "success" : "error");
  }
  assessment.recipients.forEach((recipient) => {
    const card = document.createElement("article");
    card.className = "assessment-card";
    const header = document.createElement("header");
    header.append(
      textElement("h3", "", recipient.name),
      textElement("strong", recipient.eligible ? "pass" : "blocked", recipient.eligible ? "可投递" : "暂缓"),
    );
    card.append(header, textElement("p", "", recipient.nexus));
    if (recipient.blockers && recipient.blockers.length) {
      const list = document.createElement("ul");
      recipient.blockers.forEach((blocker) => list.append(textElement("li", "", blocker)));
      card.append(list);
    }
    const configRecipient = state.config.recipients.find((item) => item.id === recipient.id);
    if (recipient.eligible && recipient.channel !== "email" && configRecipient) {
      const link = textElement("a", "", "打开官方表单 ↗");
      link.href = configRecipient.url;
      link.target = "_blank";
      link.rel = "noreferrer noopener";
      card.append(link);
    }
    container.append(card);
  });
  section.scrollIntoView({ behavior: "smooth", block: "start" });
}

function setWorking(button, working, label) {
  button.disabled = working;
  if (!button.dataset.originalLabel) button.dataset.originalLabel = button.textContent;
  button.textContent = working ? label : button.dataset.originalLabel;
}

async function assessCase() {
  const button = $("#assess-button");
  try {
    setWorking(button, true, "检查中…");
    const payload = await requestJson("/api/assess", {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify({ case: buildCase() }),
    });
    renderAssessment(payload.assessment);
  } catch (error) {
    $("#result-section").hidden = false;
    setStatus(error.message, "error");
  } finally {
    setWorking(button, false, "");
  }
}

async function prepareCase(event) {
  event.preventDefault();
  const button = $("#prepare-button");
  try {
    setWorking(button, true, "生成中…");
    const caseData = buildCase();
    const assessmentPayload = await requestJson("/api/assess", {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify({ case: caseData }),
    });
    renderAssessment(assessmentPayload.assessment);
    const payload = await requestJson("/api/prepare", {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify({ case: caseData }),
    });
    state.packageId = payload.package_id;
    state.caseId = payload.case_id;
    state.downloadUrl = payload.download_url;
    state.preparedRecipients = payload.recipients;
    $("#package-section").hidden = false;
    $("#download-link").href = payload.download_url;
    renderSendPanel(payload.recipients);
    $("#package-section").scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (error) {
    $("#result-section").hidden = false;
    setStatus(error.message, "error");
  } finally {
    setWorking(button, false, "");
  }
}

function renderSendPanel(recipients) {
  const sendable = recipients.filter((item) => item.email_sendable);
  const panel = $("#send-panel");
  const container = $("#send-recipients");
  container.replaceChildren();
  panel.hidden = !sendable.length;
  sendable.forEach((recipient) => {
    const label = document.createElement("label");
    label.className = "send-recipient";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = recipient.id;
    label.append(checkbox, document.createTextNode(`${recipient.name} — ${recipient.email}`));
    container.append(label);
  });
  $("#send-confirm").value = "";
  $("#send-confirm").placeholder = state.caseId || "案件代号";
}

async function downloadPackage(event) {
  event.preventDefault();
  if (!state.downloadUrl) return;
  try {
    const headers = {};
    const token = $("#web-token").value.trim();
    if (token) headers["X-WhistleBridge-Token"] = token;
    const response = await fetch(state.downloadUrl, { headers });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.error || "下载失败");
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${state.packageId}.zip`;
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  } catch (error) {
    setStatus(error.message, "error");
  }
}

async function sendEmails(reallySend) {
  const approved = $$("#send-recipients input:checked").map((input) => input.value);
  const status = $("#send-status");
  if (!approved.length) {
    status.className = "status-message error";
    status.textContent = "请逐个选择要批准的邮件收件人。";
    return;
  }
  try {
    const payload = await requestJson("/api/send", {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify({
        package_id: state.packageId,
        confirm: $("#send-confirm").value.trim(),
        approved_recipient_ids: approved,
        send: reallySend,
      }),
    });
    status.className = "status-message success";
    status.textContent = reallySend
      ? `已分别发送 ${payload.results.length} 封邮件。`
      : `预览通过：将分别发送 ${payload.results.length} 封邮件。尚未发送。`;
  } catch (error) {
    status.className = "status-message error";
    status.textContent = error.message;
  }
}

function applyFilter(filter) {
  $$(".recipient-card").forEach((card) => {
    card.hidden = filter !== "all" && card.dataset.category !== filter;
  });
  $$(".filter").forEach((button) => button.classList.toggle("active", button.dataset.filter === filter));
}

async function initialise() {
  try {
    state.config = await requestJson("/api/config");
    $("#token-wrap").hidden = !state.config.token_required;
    renderRecipients(state.config.recipients);
  } catch (error) {
    $("#result-section").hidden = false;
    setStatus(`无法载入渠道注册表：${error.message}`, "error");
  }
}

$("#case-form").addEventListener("submit", prepareCase);
$("#assess-button").addEventListener("click", assessCase);
$("#download-link").addEventListener("click", downloadPackage);
$("#send-preview").addEventListener("click", () => sendEmails(false));
$("#send-now").addEventListener("click", () => sendEmails(true));
$("#company-name").addEventListener("blur", slugCaseId);
$$('.filter').forEach((button) => button.addEventListener("click", () => applyFilter(button.dataset.filter)));

initialise();
