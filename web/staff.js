/* QuickBasket minimal staff/admin desk: plain JS, backend calls only. */
(function () {
  "use strict";

  var state = { token: null, role: null, name: null, currentTicket: null };

  function $(id) { return document.getElementById(id); }
  function setText(el, text) { if (el) el.textContent = text == null ? "" : String(text); }

  function clearStaffSession() {
    state.token = null;
    state.role = null;
    state.name = null;
    state.currentTicket = null;
    try { sessionStorage.removeItem("qb_staff_session"); } catch (err) { /* ignore */ }
  }

  function restoreSession() {
    try {
      var saved = sessionStorage.getItem("qb_staff_session");
      if (!saved) return false;
      var data = JSON.parse(saved);
      if (!data || !data.token) return false;
      state.token = data.token;
      state.role = data.role;
      state.name = data.name;
      return true;
    } catch (err) { return false; }
  }

  function saveSession() {
    try {
      sessionStorage.setItem("qb_staff_session", JSON.stringify({
        token: state.token, role: state.role, name: state.name
      }));
    } catch (err) { /* ignore */ }
  }

  function api(path, options) {
    options = options || {};
    var headers = options.headers || {};
    headers["Content-Type"] = "application/json";
    if (state.token) headers["Authorization"] = "Bearer " + state.token;
    return fetch("/api/" + path, {
      method: options.method || "GET",
      headers: headers,
      body: options.body ? JSON.stringify(options.body) : undefined
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        return { status: response.status, data: data };
      });
    });
  }

  function showStaffLogin(message) {
    clearStaffSession();
    $("staff-login-screen").classList.remove("hidden");
    $("staff-screen").classList.add("hidden");
    setText($("staff-login-error"), message || "");
  }

  function showStaffScreen() {
    $("staff-login-screen").classList.add("hidden");
    $("staff-screen").classList.remove("hidden");
    setText($("staff-name"), state.name || "");
    setText($("staff-role"), "Role: " + (state.role || ""));
    $("admin-panel").classList.toggle("hidden", state.role !== "admin");
    loadTickets();
    if (state.role === "admin") loadAdmin();
  }

  function renderTicketList(tickets) {
    var list = $("staff-ticket-list");
    list.textContent = "";
    if (!tickets || !tickets.length) {
      var empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "No open tickets.";
      list.appendChild(empty);
      return;
    }
    tickets.forEach(function (ticket) {
      var item = document.createElement("div");
      item.className = "ticket-item";
      var head = document.createElement("div");
      head.className = "ticket-head";
      var title = document.createElement("span");
      title.textContent = ticket.ticket_id + " · " + ticket.priority + " · " + ticket.status;
      var open = document.createElement("button");
      open.type = "button";
      open.className = "ghost small-btn";
      open.textContent = "Open";
      open.addEventListener("click", function () { showTicket(ticket.ticket_id); });
      head.appendChild(title);
      head.appendChild(open);
      item.appendChild(head);
      var summary = document.createElement("p");
      summary.className = "reply";
      summary.textContent = (ticket.customer_id || "") + " — " + (ticket.summary || "");
      item.appendChild(summary);
      list.appendChild(item);
    });
  }

  function loadTickets() {
    api("staff/tickets").then(function (result) {
      if (result.status === 401 || result.status === 403) {
        showStaffLogin("Your session ended. Please log in again.");
        return;
      }
      renderTicketList((result.data && result.data.tickets) || []);
    }).catch(function () {
      renderTicketList([]);
    });
  }

  function showTicket(ticketId) {
    api("staff/tickets/" + encodeURIComponent(ticketId)).then(function (result) {
      if (result.status !== 200) {
        setText($("detail-message"), (result.data && result.data.detail) || "Ticket not found.");
        return;
      }
      state.currentTicket = result.data;
      $("ticket-detail").classList.remove("hidden");
      setText($("detail-title"), "Ticket " + result.data.ticket_id);
      setText($("detail-body"), JSON.stringify(result.data, null, 2));
      $("status-select").value = result.data.status;
      setText($("detail-message"), "");
    });
  }

  function reply() {
    if (!state.currentTicket) return;
    var text = $("reply-text").value.trim();
    if (!text) return;
    api("staff/tickets/" + encodeURIComponent(state.currentTicket.ticket_id) + "/reply", {
      method: "POST", body: { text: text }
    }).then(function (result) {
      setText($("detail-message"), result.data && result.data.ok ? "Reply saved." :
        ((result.data && result.data.error) || "Could not save reply."));
      $("reply-text").value = "";
      refreshCurrent();
    });
  }

  function changeStatus() {
    if (!state.currentTicket) return;
    api("staff/tickets/" + encodeURIComponent(state.currentTicket.ticket_id) + "/status", {
      method: "POST", body: { status: $("status-select").value }
    }).then(function (result) {
      setText($("detail-message"), result.data && result.data.ok ? "Status changed." :
        ((result.data && result.data.error) || "Could not change status."));
      refreshCurrent();
    });
  }

  function approveRefund() {
    if (!state.currentTicket) return;
    api("staff/tickets/" + encodeURIComponent(state.currentTicket.ticket_id) + "/approve", {
      method: "POST"
    }).then(function (result) {
      setText($("detail-message"), result.data && result.data.ok ?
        ("Refund " + result.data.refund_id + " paid: Rs " + result.data.amount) :
        ((result.data && result.data.error) || "Could not approve refund."));
      refreshCurrent();
    });
  }

  function rejectRefund() {
    if (!state.currentTicket) return;
    var reason = $("reject-reason").value.trim();
    if (!reason) {
      setText($("detail-message"), "A reason is required to reject a refund.");
      return;
    }
    api("staff/tickets/" + encodeURIComponent(state.currentTicket.ticket_id) + "/reject", {
      method: "POST", body: { reason: reason }
    }).then(function (result) {
      setText($("detail-message"), result.data && result.data.ok ? "Refund rejected." :
        ((result.data && result.data.error) || "Could not reject refund."));
      refreshCurrent();
    });
  }

  function refreshCurrent() {
    loadTickets();
    if (state.currentTicket) showTicket(state.currentTicket.ticket_id);
  }

  function loadAdmin() {
    api("admin/overview").then(function (result) {
      if (result.status !== 200) return;
      var data = result.data || {};
      var counts = data.counts || {};
      setText($("admin-counts"), "Open: " + (counts.open || 0) +
        " · Urgent: " + (counts.urgent || 0) +
        " · Refund tickets: " + (counts.refund_tickets || 0) +
        " · Customers: " + (counts.customers || 0));
      var accounts = data.accounts || {};
      var text = "Demo accounts (fake, local only): ";
      ["staff", "admins"].forEach(function (group) {
        (accounts[group] || []).forEach(function (entry) {
          text += entry.username + " (" + entry.role + "), ";
        });
      });
      setText($("admin-accounts"), text);
    });
  }

  function onLoginSubmit(event) {
    event.preventDefault();
    setText($("staff-login-error"), "");
    api("staff/login", {
      method: "POST",
      body: { username: $("staff-username").value.trim(), password: $("staff-password").value }
    }).then(function (result) {
      if (result.status === 200 && result.data && result.data.token) {
        state.token = result.data.token;
        state.role = result.data.role;
        state.name = result.data.name || result.data.username;
        saveSession();
        showStaffScreen();
      } else if (result.status === 429) {
        setText($("staff-login-error"), (result.data && result.data.detail) ||
          "Too many wrong attempts. Please try again in 10 minutes.");
      } else {
        setText($("staff-login-error"), "Wrong username or password.");
      }
    }).catch(function () {
      setText($("staff-login-error"), "Could not reach the server. Please try again.");
    });
  }

  function logout() {
    var finish = function () { showStaffLogin(""); };
    if (state.token) {
      api("logout", { method: "POST" }).then(finish).catch(finish);
    } else { finish(); }
  }

  function init() {
    $("staff-login-form").addEventListener("submit", onLoginSubmit);
    $("staff-logout-btn").addEventListener("click", logout);
    $("refresh-btn").addEventListener("click", function () { loadTickets(); if (state.role === "admin") loadAdmin(); });
    $("close-detail-btn").addEventListener("click", function () { $("ticket-detail").classList.add("hidden"); });
    $("reply-btn").addEventListener("click", reply);
    $("status-btn").addEventListener("click", changeStatus);
    $("approve-btn").addEventListener("click", approveRefund);
    $("reject-btn").addEventListener("click", rejectRefund);
    if (restoreSession()) { showStaffScreen(); } else { showStaffLogin(""); }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
