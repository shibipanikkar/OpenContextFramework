(() => {
  "use strict";

  const { API_BASE_URL, API_KEY } = window.APP_CONFIG;
  const ASK_STREAM_URL = "/orchestrator/ask/stream";
  const SESSION_STORAGE_KEY = "sc_chat_session_id";
  const ROLE_STORAGE_KEY = "sc_chat_role";

  const messagesEl = document.getElementById("messages");
  const composerEl = document.getElementById("composer");
  const inputEl = document.getElementById("questionInput");
  const sendBtn = document.getElementById("sendBtn");
  const newChatBtn = document.getElementById("newChatBtn");
  const roleSelect = document.getElementById("roleSelect");
  const sessionLabel = document.getElementById("sessionLabel");
  const statusIndicator = document.getElementById("statusIndicator");

  let sessionId = localStorage.getItem(SESSION_STORAGE_KEY);
  if (!sessionId) {
    sessionId = generateSessionId();
    localStorage.setItem(SESSION_STORAGE_KEY, sessionId);
  }
  updateSessionLabel();

  const savedRole = localStorage.getItem(ROLE_STORAGE_KEY);
  if (savedRole) roleSelect.value = savedRole;
  roleSelect.addEventListener("change", () => localStorage.setItem(ROLE_STORAGE_KEY, roleSelect.value));

  let isBusy = false;
  // Chart.js instances currently rendered, so we can .destroy() them
  // before clearing the message list (otherwise they leak canvases/
  // memory across a long session).
  let activeCharts = [];
  let vizCounter = 0;

  // ── Helpers ──

  function generateSessionId() {
    if (crypto && crypto.randomUUID) return crypto.randomUUID();
    return "sess-" + Math.random().toString(36).slice(2) + Date.now();
  }

  function updateSessionLabel() {
    sessionLabel.textContent = "Session: " + sessionId.slice(0, 8) + "…";
  }

  function setBusy(busy) {
    isBusy = busy;
    sendBtn.disabled = busy;
    inputEl.disabled = busy;
    statusIndicator.innerHTML = busy
      ? '<span class="status-dot busy"></span> Thinking…'
      : '<span class="status-dot"></span> Ready';
  }

  function scrollToBottom() {
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  function clearWelcome() {
    const welcome = messagesEl.querySelector(".welcome");
    if (welcome) welcome.remove();
  }

  function escapeHtml(str) {
    const div = document.createElement("div");
    div.textContent = str;
    return div.innerHTML;
  }

  function formatTime(date) {
    return date.toLocaleTimeString([], { hour12: false });
  }

  function formatDuration(ms) {
    if (ms < 1000) return `${Math.round(ms)}ms`;
    return `${(ms / 1000).toFixed(1)}s`;
  }

  // Server-Sent Events over a POST fetch — the native EventSource API
  // only supports GET with no custom headers, but we need POST (a JSON
  // body) plus X-Backend-Api-Key, so we parse the "data: {...}\n\n"
  // stream ourselves from a regular fetch() response body.
  async function streamSSE(path, body, onEvent) {
    const headers = { "Content-Type": "application/json" };
    if (API_KEY) headers["X-Backend-Api-Key"] = API_KEY;
    const res = await fetch(API_BASE_URL + path, { method: "POST", headers, body: JSON.stringify(body) });
    if (!res.ok || !res.body) {
      const text = await res.text().catch(() => "");
      const err = new Error(`${res.status} ${text}`);
      err.status = res.status;
      throw err;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let sepIndex;
      while ((sepIndex = buffer.indexOf("\n\n")) !== -1) {
        const rawEvent = buffer.slice(0, sepIndex);
        buffer = buffer.slice(sepIndex + 2);
        const dataLine = rawEvent.split("\n").find((line) => line.startsWith("data:"));
        if (!dataLine) continue;
        try {
          onEvent(JSON.parse(dataLine.slice(5).trim()));
        } catch (e) {
          console.warn("Could not parse SSE event:", dataLine, e);
        }
      }
    }
  }

  // ── Rendering ──

  function addUserMessage(text, askedAt) {
    clearWelcome();
    const row = document.createElement("div");
    row.className = "msg-row user";
    row.innerHTML = `
      <div class="avatar">You</div>
      <div class="bubble-col">
        <div class="bubble">${escapeHtml(text)}</div>
        <div class="timestamp">Asked at ${formatTime(askedAt)}</div>
      </div>
    `;
    messagesEl.appendChild(row);
    scrollToBottom();
  }

  function addThinkingMessage() {
    const row = document.createElement("div");
    row.className = "msg-row assistant";
    row.dataset.thinking = "true";
    row.innerHTML = `
      <div class="avatar">SVC</div>
      <div class="bubble-col">
        <div class="bubble thinking-bubble">
          <div class="thinking-current">
            <span class="thinking-spinner"></span>
            <span class="thinking-current-text">Starting…</span>
          </div>
          <div class="thinking-history"></div>
        </div>
      </div>
    `;
    messagesEl.appendChild(row);
    scrollToBottom();
    return row;
  }

  // Updates the live activity line in a "thinking" bubble, pushing the
  // previous line into a short, fading history so the user can see
  // recent progress (e.g. which ContextTaps have already been called)
  // rather than just the current step.
  function updateThinkingMessage(row, message) {
    const currentEl = row.querySelector(".thinking-current-text");
    const historyEl = row.querySelector(".thinking-history");
    if (currentEl.textContent && currentEl.textContent !== message) {
      const line = document.createElement("div");
      line.className = "thinking-history-line";
      line.textContent = currentEl.textContent;
      historyEl.appendChild(line);
      while (historyEl.children.length > 4) historyEl.removeChild(historyEl.firstChild);
    }
    currentEl.textContent = message;
    scrollToBottom();
  }

  function metaChipsHtml(response, elapsedMs) {
    const chips = [];
    if (response.domains_used && response.domains_used.length) {
      chips.push(`domains: ${response.domains_used.join(", ")}`);
    }
    chips.push(`took ${formatDuration(elapsedMs)}`);
    if (response.trace_id) chips.push(`trace: ${response.trace_id.slice(0, 8)}…`);
    return `<div class="meta-chips">${chips.map((c) => `<span class="meta-chip">${escapeHtml(c)}</span>`).join("")}</div>`;
  }

  function renderVisualization(viz, container) {
    const vizId = `viz-${++vizCounter}`;
    const block = document.createElement("div");
    block.className = "viz-block";
    block.innerHTML = `<div class="viz-title">${escapeHtml(viz.title || viz.tap_id)}</div>`;

    if (viz.type === "table") {
      const tableDiv = document.createElement("div");
      tableDiv.id = vizId;
      tableDiv.className = "viz-table";
      block.appendChild(tableDiv);
      container.appendChild(block);
      // eslint-disable-next-line no-undef
      new Tabulator(`#${vizId}`, {
        data: viz.data,
        autoColumns: true,
        layout: "fitDataStretch",
        pagination: true,
        paginationSize: 10,
        height: viz.data.length > 10 ? 360 : undefined,
      });
      return;
    }

    // bar / line / pie via Chart.js
    const wrap = document.createElement("div");
    wrap.className = "viz-chart-canvas-wrap";
    const canvas = document.createElement("canvas");
    canvas.id = vizId;
    wrap.appendChild(canvas);
    block.appendChild(wrap);
    container.appendChild(block);

    const xField = viz.x_field || Object.keys(viz.data[0] || {})[0];
    const yField = viz.y_field || Object.keys(viz.data[0] || {})[1];
    const labels = viz.data.map((row) => row[xField]);
    const values = viz.data.map((row) => Number(row[yField]) || 0);

    // eslint-disable-next-line no-undef
    const chart = new Chart(canvas.getContext("2d"), {
      type: viz.type === "pie" ? "pie" : viz.type === "line" ? "line" : "bar",
      data: {
        labels,
        datasets: [{
          label: viz.y_field || "value",
          data: values,
          backgroundColor: ["#38bdf8", "#22c55e", "#f59e0b", "#f472b6", "#a78bfa", "#fb7185", "#34d399", "#facc15"],
          borderColor: "#38bdf8",
          fill: viz.type === "line" ? false : true,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: viz.type === "pie" } },
        scales: viz.type === "pie" ? {} : {
          x: { ticks: { color: "#94a3b8" }, grid: { color: "#334155" } },
          y: { ticks: { color: "#94a3b8" }, grid: { color: "#334155" } },
        },
      },
    });
    activeCharts.push(chart);
  }

  // Reveals `text` word-by-word into `el` as plain text (a typewriter
  // effect, like modern chat UIs) — markdown is rendered properly only
  // once the reveal finishes, since partial markdown mid-reveal (e.g.
  // an unclosed "**bold") would render broken HTML. Caps the total
  // animation time for long answers so it never feels sluggish.
  function typewriterReveal(el, text) {
    const TICK_MS = 25;
    const MAX_TICKS = 160; // ~4s ceiling regardless of answer length
    const words = text.match(/\S+\s*/g) || [];
    const wordsPerTick = Math.max(1, Math.ceil(words.length / MAX_TICKS));

    return new Promise((resolve) => {
      let i = 0;
      el.textContent = "";
      el.classList.add("typing");
      (function tick() {
        if (i >= words.length) {
          el.classList.remove("typing");
          resolve();
          return;
        }
        el.textContent += words.slice(i, i + wordsPerTick).join("");
        i += wordsPerTick;
        scrollToBottom();
        setTimeout(tick, TICK_MS);
      })();
    });
  }

  async function addAssistantMessage(response, elapsedMs) {
    const row = document.createElement("div");
    row.className = "msg-row assistant";
    const bubbleCol = document.createElement("div");
    bubbleCol.className = "bubble-col";

    const bubble = document.createElement("div");
    bubble.className = "bubble";
    bubbleCol.appendChild(bubble);

    row.innerHTML = `<div class="avatar">SVC</div>`;
    row.appendChild(bubbleCol);
    messagesEl.appendChild(row);
    scrollToBottom();

    await typewriterReveal(bubble, response.answer || "");
    // eslint-disable-next-line no-undef
    bubble.innerHTML = marked.parse(response.answer || "");

    (response.visualizations || []).forEach((viz) => {
      if (!viz.data || !viz.data.length) return;
      renderVisualization(viz, bubbleCol);
    });

    const meta = document.createElement("div");
    meta.innerHTML = metaChipsHtml(response, elapsedMs);
    bubbleCol.appendChild(meta.firstElementChild);
    scrollToBottom();
  }

  function addErrorMessage(message) {
    const row = document.createElement("div");
    row.className = "msg-row assistant";
    row.innerHTML = `
      <div class="avatar">SVC</div>
      <div class="bubble-col">
        <div class="bubble error-bubble">${escapeHtml(message)}</div>
      </div>
    `;
    messagesEl.appendChild(row);
    scrollToBottom();
  }

  // ── Actions ──

  async function askQuestion(question) {
    const askedAt = new Date();
    addUserMessage(question, askedAt);
    const thinkingRow = addThinkingMessage();
    setBusy(true);

    const startedAt = performance.now();
    let settled = false;
    try {
      await streamSSE(
        ASK_STREAM_URL,
        { question, role: roleSelect.value || null, session_id: sessionId },
        (event) => {
          if (settled) return;
          if (event.type === "done") {
            settled = true;
            thinkingRow.remove();
            addAssistantMessage(event.data, performance.now() - startedAt);
          } else if (event.type === "error") {
            settled = true;
            thinkingRow.remove();
            addErrorMessage(event.data.message || "Something went wrong.");
          } else {
            // decompose_started, tap_calling, heartbeat, etc. — just
            // update the live activity line.
            updateThinkingMessage(thinkingRow, event.message);
          }
        }
      );
    } catch (err) {
      if (!settled) {
        thinkingRow.remove();
        if (err.status === 401) {
          addErrorMessage("Not authorized to reach the backend (check API key configuration).");
        } else {
          addErrorMessage(`Something went wrong: ${err.message}`);
        }
      }
    } finally {
      setBusy(false);
    }
  }

  composerEl.addEventListener("submit", (e) => {
    e.preventDefault();
    if (isBusy) return;
    const question = inputEl.value.trim();
    if (!question) return;
    inputEl.value = "";
    inputEl.style.height = "auto";
    askQuestion(question);
  });

  inputEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      composerEl.requestSubmit();
    }
  });

  inputEl.addEventListener("input", () => {
    inputEl.style.height = "auto";
    inputEl.style.height = Math.min(inputEl.scrollHeight, 160) + "px";
  });

  newChatBtn.addEventListener("click", () => {
    if (isBusy) return;
    activeCharts.forEach((c) => c.destroy());
    activeCharts = [];
    sessionId = generateSessionId();
    localStorage.setItem(SESSION_STORAGE_KEY, sessionId);
    updateSessionLabel();
    messagesEl.innerHTML = `
      <div class="welcome">
        <h2>👋 New conversation started</h2>
        <p>Ask me anything about your service coverage.</p>
      </div>
    `;
  });
})();
