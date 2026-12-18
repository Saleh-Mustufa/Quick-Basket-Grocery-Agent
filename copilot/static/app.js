"use strict";

const state = {
  threadId: null,
  pendingApproval: null,
  busy: false,
};

const SUMMARY_FIELDS = [
  ["messages_in", "Messages in"],
  ["messages_out", "Messages out"],
  ["tool_calls", "Tool calls"],
  ["tool_errors", "Tool errors"],
  ["blocked", "Blocked"],
  ["refunds_approved", "Refunds approved"],
  ["refunds_rejected", "Refunds rejected"],
  ["errors", "Errors"],
];

function byId(id) {
  return document.getElementById(id);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text !== undefined && text !== null) {
    node.textContent = String(text);
  }
  return node;
}

async function api(url, options) {
  const requestOptions = Object.assign({ headers: { "Content-Type": "application/json" } }, options || {});
  const response = await fetch(url, requestOptions);
  let data = null;
  try {
    data = await response.json();
  } catch (error) {
    data = null;
  }
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    if (data && typeof data.detail === "string") {
      message = data.detail;
    } else if (data && data.detail) {
      message = JSON.stringify(data.detail);
    }
    throw new Error(message);
  }
  return data;
}

function setStatus(message, isError) {
  const status = byId("chat-status");
  status.textContent = message;
  if (isError) {
    status.setAttribute("data-error", "true");
  } else {
    status.removeAttribute("data-error");
  }
}

function setBusy(busy) {
  state.busy = busy;
  const ids = ["send-btn", "new-chat-btn", "approve-btn", "reject-btn"];
  ids.forEach((id) => {
    const button = byId(id);
    if (button) {
      button.disabled = busy;
    }
  });
}

function showError(id, message) {
  const node = byId(id);
  if (!node) {
    return;
  }
  node.textContent = message;
  node.hidden = false;
}

function hideError(id) {
  const node = byId(id);
  if (!node) {
    return;
  }
  node.textContent = "";
  node.hidden = true;
}

function scrollMessages() {
  const container = byId("chat-messages");
  container.scrollTop = container.scrollHeight;
}

function removeEmptyState() {
  const container = byId("chat-messages");
  const empty = container.querySelector(".empty-state");
  if (empty) {
    empty.remove();
  }
}

function renderEmptyChat() {
  const container = byId("chat-messages");
  container.replaceChildren();
  container.append(
    el("div", "empty-state", "No messages yet. Click New chat or send a customer message to begin.")
  );
}

function clearMessages() {
  byId("chat-messages").replaceChildren();
}

function appendMessage(role, text, options) {
  removeEmptyState();
  const container = byId("chat-messages");
  const article = el("article", `message message-${role}`);
  if (role !== "system") {
    article.append(el("div", "message-meta", role === "user" ? "Customer" : "Copilot"));
  }
  article.append(el("div", "message-body", text));
  if (options && options.blocked) {
    article.append(el("span", "badge badge-error", "Blocked by guardrail"));
  }
  container.append(article);
  scrollMessages();
}

function appendSystem(text) {
  removeEmptyState();
  const container = byId("chat-messages");
  const article = el("article", "message message-system");
  article.append(el("div", "message-body", text));
  container.append(article);
  scrollMessages();
}

function appendToolSteps(steps) {
  if (!Array.isArray(steps) || steps.length === 0) {
    return;
  }
  removeEmptyState();
  const container = byId("chat-messages");
  const wrapper = el("div", "tool-steps");
  wrapper.append(el("div", "tool-steps-title", "Tool activity"));
  steps.forEach((step) => {
    const line = el("div", "tool-step");
    const ok = step && step.ok !== false;
    const argsText =
      step && step.args && typeof step.args === "object"
        ? JSON.stringify(step.args)
        : String(step && step.args !== undefined && step.args !== null ? step.args : "");
    line.append(el("span", "", `${(step && step.tool) || "tool"}`));
    line.append(
      el("span", ok ? "tool-step-status-ok" : "tool-step-status-error", ok ? " ok" : " failed")
    );
    line.append(el("span", "", ` (${(step && step.ms) || 0} ms)`));
    if (argsText) {
      line.append(el("div", "", argsText));
    }
    wrapper.append(line);
  });
  container.append(wrapper);
  scrollMessages();
}

function hideApproval() {
  byId("approval-card").hidden = true;
  byId("approval-details").replaceChildren();
  byId("reject-reason").value = "";
  hideError("approval-error");
  state.pendingApproval = null;
}

function renderApproval(approval) {
  const card = byId("approval-card");
  const details = byId("approval-details");
  details.replaceChildren();
  const requests = approval && Array.isArray(approval.requests) ? approval.requests : [];
  if (requests.length === 0) {
    card.hidden = true;
    return;
  }
  requests.forEach((request) => {
    const row = el("div", "approval-request");
    const fields = [
      ["Order", request.order_id],
      ["SKU", request.sku],
      ["Reason", request.reason],
      ["Amount", `Rs ${request.amount}`],
    ];
    fields.forEach(([label, value]) => {
      const field = el("div", "approval-field");
      field.append(el("span", "approval-field-label", label));
      field.append(el("span", "approval-field-value", value === undefined || value === null ? "—" : value));
      row.append(field);
    });
    details.append(row);
  });
  byId("reject-reason").value = "";
  hideError("approval-error");
  card.hidden = false;
}

function handleAgentResponse(data) {
  if (!data || typeof data !== "object") {
    setStatus("The server returned an empty response.", true);
    return;
  }
  if (data.tool_steps && data.tool_steps.length) {
    appendToolSteps(data.tool_steps);
  }
  if (data.status === "approval_required") {
    state.pendingApproval = data.approval || null;
    renderApproval(data.approval);
    setStatus("Waiting for staff approval.");
    return;
  }
  hideApproval();
  appendMessage("assistant", data.reply || "", data.blocked ? { blocked: true } : null);
  setStatus(data.blocked ? "Reply blocked by a guardrail." : "Reply ready.");
}

async function ensureChat() {
  if (state.threadId) {
    return state.threadId;
  }
  const data = await api("/api/chats", { method: "POST" });
  state.threadId = data.thread_id;
  state.pendingApproval = null;
  hideApproval();
  clearMessages();
  return state.threadId;
}

async function startNewChat() {
  if (state.busy) {
    return;
  }
  setBusy(true);
  setStatus("Starting a new chat...");
  try {
    const data = await api("/api/chats", { method: "POST" });
    state.threadId = data.thread_id;
    state.pendingApproval = null;
    hideApproval();
    clearMessages();
    appendSystem(`New chat started. Thread ${data.thread_id.slice(0, 8)}`);
    setStatus("New chat ready.");
  } catch (error) {
    setStatus(`Could not start a chat: ${error.message}`, true);
  } finally {
    setBusy(false);
  }
}

async function sendMessage(event) {
  event.preventDefault();
  if (state.busy) {
    return;
  }
  const input = byId("message-input");
  const message = input.value;
  setBusy(true);
  setStatus("Working...");
  try {
    await ensureChat();
    appendMessage("user", message);
    input.value = "";
    const data = await api(`/api/chats/${encodeURIComponent(state.threadId)}/messages`, {
      method: "POST",
      body: JSON.stringify({ message }),
    });
    handleAgentResponse(data);
  } catch (error) {
    appendMessage("assistant", `Something went wrong: ${error.message}`);
    setStatus(`Request failed: ${error.message}`, true);
  } finally {
    setBusy(false);
  }
}

async function decideApproval(decision) {
  if (state.busy || !state.threadId || !state.pendingApproval) {
    return;
  }
  const reason = byId("reject-reason").value.trim();
  if (decision === "reject" && !reason) {
    showError("approval-error", "A reason is required to reject a refund.");
    return;
  }
  hideError("approval-error");
  setBusy(true);
  setStatus("Sending decision to the server...");
  try {
    const data = await api(`/api/chats/${encodeURIComponent(state.threadId)}/approval`, {
      method: "POST",
      body: JSON.stringify({ decision, reason }),
    });
    state.pendingApproval = null;
    hideApproval();
    appendSystem(`Staff decision: ${decision}${reason ? ` (${reason})` : ""}`);
    handleAgentResponse(data);
  } catch (error) {
    showError("approval-error", error.message);
    setStatus(`Approval failed: ${error.message}`, true);
  } finally {
    setBusy(false);
  }
}

function renderSummary(summary) {
  const grid = byId("logs-summary");
  grid.replaceChildren();
  SUMMARY_FIELDS.forEach(([key, label]) => {
    const value = summary && typeof summary[key] === "number" ? summary[key] : 0;
    const card = el("div", "summary-card");
    card.append(el("span", "summary-label", label));
    const alert = value > 0 && ["tool_errors", "blocked", "refunds_rejected", "errors"].includes(key);
    card.append(el("span", alert ? "summary-value summary-value-alert" : "summary-value", value));
    grid.append(card);
  });
}

function formatLogDetails(record) {
  const extras = [];
  Object.keys(record || {}).forEach((key) => {
    if (key === "time" || key === "level" || key === "event") {
      return;
    }
    let value = record[key];
    if (value && typeof value === "object") {
      value = JSON.stringify(value);
    }
    extras.push(`${key}=${value}`);
  });
  return extras.join(" | ");
}

function renderLogLines(records) {
  const surface = byId("log-lines");
  surface.replaceChildren();
  if (!Array.isArray(records) || records.length === 0) {
    surface.append(el("div", "log-empty", "No log lines yet."));
    return;
  }
  records.forEach((record) => {
    const line = el("div", "log-line");
    line.append(el("span", "log-time", `${record.time || ""} `));
    const level = String(record.level || "INFO").toUpperCase();
    const levelClass = `log-level log-level-${level.toLowerCase()}`;
    line.append(el("span", levelClass, `[${level}] `));
    line.append(el("span", "log-event", `${record.event || ""}`));
    const details = formatLogDetails(record);
    if (details) {
      line.append(el("span", "log-detail", ` — ${details}`));
    }
    surface.append(line);
  });
}

async function loadLogs() {
  hideError("logs-error");
  const lastInput = byId("log-last");
  let last = parseInt(lastInput.value, 10);
  if (!Number.isFinite(last) || last < 1) {
    last = 20;
  }
  if (last > 200) {
    last = 200;
  }
  lastInput.value = String(last);
  try {
    const [summary, records] = await Promise.all([
      api("/api/logs/summary"),
      api(`/api/logs?last=${last}`),
    ]);
    renderSummary(summary);
    renderLogLines(records);
  } catch (error) {
    showError("logs-error", `Could not load logs: ${error.message}`);
  }
}

function renderTriage(result) {
  const box = byId("triage-result");
  box.replaceChildren();
  box.hidden = false;
  const grid = el("div", "triage-grid");
  const fields = [
    ["Category", result && result.category !== undefined ? result.category : ""],
    ["Priority", result && result.priority !== undefined ? result.priority : ""],
    ["Language", result && result.language !== undefined ? result.language : ""],
    ["Order ID", result && result.order_id ? result.order_id : "none"],
    ["Needs human", result && result.needs_human ? "Yes" : "No"],
    ["Summary", result && result.summary !== undefined ? result.summary : "", true],
  ];
  fields.forEach(([label, value, wide]) => {
    const field = el("div", wide ? "triage-field triage-field-wide" : "triage-field");
    field.append(el("span", "triage-field-label", label));
    field.append(el("span", "triage-field-value", value));
    grid.append(field);
  });
  box.append(grid);
}

async function submitTriage(event) {
  event.preventDefault();
  hideError("triage-error");
  const input = byId("triage-input");
  const button = byId("triage-btn");
  button.disabled = true;
  try {
    const data = await api("/api/triage", {
      method: "POST",
      body: JSON.stringify({ message: input.value }),
    });
    renderTriage(data);
  } catch (error) {
    byId("triage-result").hidden = true;
    showError("triage-error", `Triage failed: ${error.message}`);
  } finally {
    button.disabled = false;
  }
}

function activateTab(name) {
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  tabs.forEach((tab) => {
    const selected = tab.getAttribute("data-tab") === name;
    tab.setAttribute("aria-selected", selected ? "true" : "false");
    tab.setAttribute("tabindex", selected ? "0" : "-1");
  });
  ["chat", "logs", "triage"].forEach((section) => {
    const panel = byId(`panel-${section}`);
    if (panel) {
      panel.hidden = section !== name;
    }
  });
  if (name === "logs") {
    loadLogs();
  }
}

function init() {
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  tabs.forEach((tab) => {
    tab.addEventListener("click", () => activateTab(tab.getAttribute("data-tab")));
  });
  byId("new-chat-btn").addEventListener("click", startNewChat);
  byId("chat-form").addEventListener("submit", sendMessage);
  byId("approve-btn").addEventListener("click", () => decideApproval("approve"));
  byId("reject-btn").addEventListener("click", () => decideApproval("reject"));
  byId("refresh-logs-btn").addEventListener("click", loadLogs);
  byId("triage-form").addEventListener("submit", submitTriage);
  renderEmptyChat();
  activateTab("chat");
}

document.addEventListener("DOMContentLoaded", init);
