/* QuickBasket customer chat: plain JS, no secrets, backend calls only (W1-W8). */
(function () {
  "use strict";

  var state = {
    token: null,
    customerId: null,
    name: null,
    chatId: null,
    busy: false
  };

  function $(id) { return document.getElementById(id); }

  function setText(el, text) {
    if (el) el.textContent = text == null ? "" : String(text);
  }

  function newChatId() {
    return "chat-" + Date.now() + "-" + Math.random().toString(36).slice(2, 10);
  }

  function restoreSession() {
    try {
      var saved = sessionStorage.getItem("qb_session");
      if (!saved) return false;
      var data = JSON.parse(saved);
      if (!data || !data.token || !data.customer_id) return false;
      state.token = data.token;
      state.customerId = data.customer_id;
      state.name = data.name || data.customer_id;
      return true;
    } catch (err) {
      return false;
    }
  }

  function saveSession() {
    try {
      sessionStorage.setItem("qb_session", JSON.stringify({
        token: state.token,
        customer_id: state.customerId,
        name: state.name
      }));
    } catch (err) { /* storage may be disabled */ }
  }

  function clearSession() {
    state.token = null;
    state.customerId = null;
    state.name = null;
    state.chatId = null;
    state.busy = false;
    try { sessionStorage.removeItem("qb_session"); } catch (err) { /* ignore */ }
  }

  function api(path, options) {
    options = options || {};
    var headers = options.headers || {};
    headers["Content-Type"] = "application/json";
    if (state.token) {
      headers["Authorization"] = "Bearer " + state.token;
    }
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

  function showLogin(message) {
    clearSession();
    $("login-screen").classList.remove("hidden");
    $("chat-screen").classList.add("hidden");
    setText($("login-error"), message || "");
  }

  function showChat() {
    $("login-screen").classList.add("hidden");
    $("chat-screen").classList.remove("hidden");
    setText($("customer-name"), state.name ? "Hi, " + state.name : "");
    setText($("login-error"), "");
    if (!state.chatId) state.chatId = newChatId();
  }

  function addBubble(role, text) {
    var bubble = document.createElement("div");
    bubble.className = "bubble " + role;
    bubble.textContent = text;
    $("messages").appendChild(bubble);
    $("messages").scrollTop = $("messages").scrollHeight;
    return bubble;
  }

  function addSources(bubble, sources) {
    if (!sources || !sources.length) return;
    var wrap = document.createElement("div");
    wrap.className = "sources";
    wrap.appendChild(document.createTextNode("Sources: "));
    sources.forEach(function (source) {
      var chip = document.createElement("span");
      chip.className = "source-chip";
      chip.textContent = source;
      wrap.appendChild(chip);
    });
    bubble.appendChild(wrap);
  }

  function addTicketCard(bubble, ticket) {
    if (!ticket || !ticket.ticket_id) return;
    var card = document.createElement("div");
    card.className = "ticket-card";
    card.textContent = "Ticket " + ticket.ticket_id + " · " + ticket.status +
      " — Our team replies within 24 hours.";
    bubble.appendChild(card);
  }

  function setBusy(busy) {
    state.busy = busy;
    $("send-btn").disabled = busy;
    $("talk-person-btn").disabled = busy;
    $("typing").classList.toggle("hidden", !busy);
  }

  function sendMessage(text) {
    var message = (text || "").trim();
    if (!message || state.busy) return;
    setBusy(true);
    addBubble("user", message);
    $("message-input").value = "";
    api("chat", {
      method: "POST",
      body: { chat_id: state.chatId, message: message }
    }).then(function (result) {
      if (result.status === 401) {
        showLogin("Your session ended. Please log in again.");
        return;
      }
      if (result.status === 429) {
        addBubble("assistant", (result.data && result.data.detail) ||
          "You have sent too many messages. Please wait a few minutes and try again.");
        return;
      }
      if (result.status !== 200) {
        addBubble("assistant", "Sorry, something went wrong. Please try again.");
        return;
      }
      var data = result.data || {};
      var bubble = addBubble("assistant", data.reply || "");
      addSources(bubble, data.sources || []);
      addTicketCard(bubble, data.ticket);
    }).catch(function () {
      addBubble("assistant", "Sorry, I could not reach the server. Please try again.");
    }).finally(function () {
      setBusy(false);
      $("messages").scrollTop = $("messages").scrollHeight;
    });
  }

  function renderTickets(tickets) {
    var list = $("tickets-list");
    list.textContent = "";
    if (!tickets || !tickets.length) {
      var empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "You have no tickets yet.";
      list.appendChild(empty);
      return;
    }
    tickets.forEach(function (ticket) {
      var item = document.createElement("div");
      item.className = "ticket-item";
      var head = document.createElement("div");
      head.className = "ticket-head";
      var number = document.createElement("span");
      number.textContent = ticket.ticket_id;
      var status = document.createElement("span");
      status.className = "badge";
      status.textContent = ticket.status;
      head.appendChild(number);
      head.appendChild(status);
      item.appendChild(head);
      var summary = document.createElement("p");
      summary.className = "reply";
      summary.textContent = ticket.summary || "";
      item.appendChild(summary);
      if (ticket.staff_reply) {
        var reply = document.createElement("p");
        reply.className = "reply";
        reply.textContent = "Staff reply: " + ticket.staff_reply;
        item.appendChild(reply);
      }
      list.appendChild(item);
    });
  }

  function loadTickets() {
    api("tickets").then(function (result) {
      if (result.status === 401) {
        showLogin("Your session ended. Please log in again.");
        return;
      }
      $("tickets-panel").classList.remove("hidden");
      renderTickets((result.data && result.data.tickets) || []);
    }).catch(function () {
      $("tickets-panel").classList.remove("hidden");
      renderTickets([]);
    });
  }

  function onLoginSubmit(event) {
    event.preventDefault();
    var customerId = $("customer-id").value.trim();
    var last4 = $("last4").value.trim();
    setText($("login-error"), "");
    $("login-btn").disabled = true;
    api("login", {
      method: "POST",
      body: { customer_id: customerId, last4: last4 }
    }).then(function (result) {
      if (result.status === 200 && result.data && result.data.token) {
        state.token = result.data.token;
        state.customerId = result.data.customer_id;
        state.name = result.data.name || result.data.customer_id;
        state.chatId = newChatId();
        saveSession();
        $("messages").textContent = "";
        $("tickets-panel").classList.add("hidden");
        showChat();
        addBubble("assistant", "Hi! I'm the QuickBasket assistant. How can I help you today?");
      } else if (result.status === 429) {
        setText($("login-error"), (result.data && result.data.detail) ||
          "Too many wrong attempts. Please try again in 10 minutes.");
      } else {
        setText($("login-error"), "Wrong customer ID or digits.");
      }
    }).catch(function () {
      setText($("login-error"), "Could not reach the server. Please try again.");
    }).finally(function () {
      $("login-btn").disabled = false;
    });
  }

  function onChatSubmit(event) {
    event.preventDefault();
    sendMessage($("message-input").value);
  }

  function startNewChat() {
    state.chatId = newChatId();
    $("messages").textContent = "";
    $("tickets-panel").classList.add("hidden");
    addBubble("assistant", "Started a new chat. How can I help?");
  }

  function logout() {
    var finish = function () {
      showLogin("");
      $("messages").textContent = "";
      $("tickets-panel").classList.add("hidden");
    };
    if (state.token) {
      api("logout", { method: "POST" }).then(finish).catch(finish);
    } else {
      finish();
    }
  }

  function init() {
    $("login-form").addEventListener("submit", onLoginSubmit);
    $("chat-form").addEventListener("submit", onChatSubmit);
    $("new-chat-btn").addEventListener("click", startNewChat);
    $("logout-btn").addEventListener("click", logout);
    $("talk-person-btn").addEventListener("click", function () {
      sendMessage("I want to talk to a person");
    });
    $("my-tickets-btn").addEventListener("click", loadTickets);
    $("close-tickets-btn").addEventListener("click", function () {
      $("tickets-panel").classList.add("hidden");
    });
    $("message-input").addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        sendMessage($("message-input").value);
      }
    });
    if (restoreSession()) {
      showChat();
      addBubble("assistant", "Welcome back! How can I help you today?");
    } else {
      showLogin("");
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
