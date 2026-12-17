const state = {
  activeScreen: "chat",
  retailers: [],
  selectedPhone: null,
  selectedRetailerId: null,
  agentConsole: null,
  selectedAgentId: "",
  selectedHandoverRetailerId: null,
  clusters: [],
  priceRunsData: null,
  health: null,
  ws: null,
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatInr(amount) {
  return "Rs. " + Math.round(Number(amount || 0)).toLocaleString("en-IN");
}

function formatShortTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function showToast(message, type = "info") {
  const container = document.getElementById("toastContainer");
  if (!container || !message) return;
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.setAttribute("role", "status");
  toast.innerHTML = `
    <span>${escapeHtml(message)}</span>
    <button type="button" class="toast-close" aria-label="Dismiss notification">&times;</button>
  `;
  const removeToast = () => toast.remove();
  toast.querySelector(".toast-close").addEventListener("click", removeToast);
  container.appendChild(toast);
  setTimeout(removeToast, 4200);
}

function renderPriceDirectionBadge(trend) {
  if (!trend || trend.length < 2) {
    return `<span class="price-dir flat" aria-label="Price unchanged">▬ New</span>`;
  }
  const prev = Number(trend[trend.length - 2].avg_price);
  const curr = Number(trend[trend.length - 1].avg_price);
  const diff = curr - prev;
  const pct = prev > 0 ? ((diff / prev) * 100).toFixed(1) : "0.0";
  if (Math.abs(diff) < 0.5) {
    return `<span class="price-dir flat" aria-label="Price unchanged">▬ 0.0%</span>`;
  }
  if (diff > 0) {
    return `<span class="price-dir up" aria-label="Price up ${pct} percent">▲ +Rs. ${Math.round(diff)} (+${pct}%)</span>`;
  }
  return `<span class="price-dir down" aria-label="Price down ${Math.abs(Number(pct))} percent">▼ -Rs. ${Math.round(Math.abs(diff))} (${pct}%)</span>`;
}

function setBanner(id, type, message) {
  const el = document.getElementById(id);
  if (!el) return;
  if (!message) {
    el.className = "state-banner hidden";
    el.innerHTML = "";
    return;
  }
  el.className = `state-banner ${type}`;
  el.innerHTML = `<span>${escapeHtml(message)}</span>`;
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, options);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || `Request failed (${resp.status})`);
  }
  return data;
}

function renderSparklineSvg(trend) {
  if (!trend || trend.length < 2) {
    return `<span class="muted">No 24h history</span>`;
  }
  const vals = trend.map((t) => Number(t.avg_price));
  const min = Math.min(...vals);
  const max = Math.max(...vals);
  const span = max - min || 1;
  const w = 110;
  const h = 28;
  const pts = vals
    .map((v, idx) => {
      const x = ((idx / (vals.length - 1)) * (w - 4) + 2).toFixed(1);
      const y = (h - 4 - ((v - min) / span) * (h - 8)).toFixed(1);
      return `${x},${y}`;
    })
    .join(" ");

  const first = vals[0];
  const last = vals[vals.length - 1];
  const stroke = last > first ? "#b42318" : last < first ? "#1b6b3a" : "#5b695e";
  const pct = first > 0 ? (((last - first) / first) * 100).toFixed(1) : "0.0";
  const sign = Number(pct) > 0 ? "+" : "";

  return `
    <div class="sparkline-wrap">
      <span class="muted">24h: ${sign}${pct}%</span>
      <svg class="sparkline-svg" viewBox="0 0 ${w} ${h}" aria-label="24 hour price trend">
        <polyline fill="none" stroke="${stroke}" stroke-width="2" points="${pts}" />
      </svg>
    </div>
  `;
}

// --- Screen Switching ---
function switchScreen(screenName) {
  state.activeScreen = screenName;
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const active = btn.dataset.screen === screenName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  document.querySelectorAll(".screen").forEach((sec) => {
    sec.classList.toggle("active", sec.id === `screen-${screenName}`);
  });

  if (screenName === "agent") {
    loadAgentConsole();
  } else if (screenName === "clusters") {
    loadClustersAndFeed();
  }
}

// --- Screen 1: WhatsApp Chat Simulator ---
async function loadRetailers() {
  setBanner("retailerListState", "loading", "Loading retailers...");
  try {
    const search = document.getElementById("retailerSearch").value.trim();
    const district = document.getElementById("retailerDistrictFilter").value;
    const params = new URLSearchParams({ limit: "100" });
    if (search) params.set("search", search);
    if (district) params.set("district", district);

    const data = await apiJson(`/api/retailers?${params.toString()}`);
    state.retailers = data.retailers || [];

    if (state.retailers.length === 0) {
      setBanner("retailerListState", "empty", "No matching retailers found.");
      document.getElementById("retailerList").innerHTML = "";
      return;
    }

    setBanner("retailerListState", "", "");
    renderRetailerList();

    if (!state.selectedPhone) {
      await selectRetailer(state.retailers[0].phone);
    }
  } catch (err) {
    setBanner("retailerListState", "error", err.message);
  }
}

function syncQuickRetailerSelect() {
  const sel = document.getElementById("waRetailerQuickSelect");
  if (!sel) return;
  const options = state.retailers
    .map((r) => {
      const label = `${r.shop_name || r.phone} (${r.district || "New"})${r.conversation_state === "human_handover" ? " [Waiting]" : ""}`;
      return `<option value="${escapeHtml(r.phone)}">${escapeHtml(label)}</option>`;
    })
    .join("");
  const customOpt =
    state.selectedPhone && !state.retailers.some((r) => r.phone === state.selectedPhone)
      ? `<option value="${escapeHtml(state.selectedPhone)}">New (${escapeHtml(state.selectedPhone)})</option>`
      : "";
  sel.innerHTML = customOpt + options;
  if (state.selectedPhone) {
    sel.value = state.selectedPhone;
  }
}

function renderRetailerList() {
  syncQuickRetailerSelect();
  const listEl = document.getElementById("retailerList");
  listEl.innerHTML = state.retailers
    .map((r) => {
      const active = r.phone === state.selectedPhone ? "active" : "";
      const handoverBadge =
        r.conversation_state === "human_handover"
          ? `<span class="pill handover">Waiting Agent</span>`
          : `<span class="pill">${escapeHtml(r.district || "New")}</span>`;
      const title = r.shop_name || `New (${r.phone})`;
      const sub = r.last_message || `${r.phone} · ${r.cluster_count} clusters`;
      return `
        <button type="button" class="retailer-item ${active}" data-phone="${escapeHtml(r.phone)}">
          <div class="retailer-item-top">
            <span>${escapeHtml(title)}</span>
            ${handoverBadge}
          </div>
          <div class="retailer-item-sub">${escapeHtml(sub)}</div>
        </button>
      `;
    })
    .join("");

  listEl.querySelectorAll(".retailer-item").forEach((btn) => {
    btn.addEventListener("click", () => selectRetailer(btn.dataset.phone));
  });
}

async function selectRetailer(phone) {
  state.selectedPhone = phone;
  renderRetailerList();
  await loadChatTranscript(phone);
}

async function loadChatTranscript(phone) {
  if (!phone) return;
  setBanner("chatStateBanner", "loading", "Loading chat messages...");
  try {
    const data = await apiJson(`/api/retailers/${encodeURIComponent(phone)}/messages`);
    setBanner("chatStateBanner", "", "");

    const ret = data.retailer;
    const conv = data.conversation;
    state.selectedRetailerId = ret ? ret.id : null;

    const shopName = ret && ret.shop_name ? ret.shop_name : `New Retailer (${phone})`;
    const meta = ret && ret.district
      ? `${ret.phone} · ${ret.district} (${ret.pin_code}) · ${(ret.language || "hi").toUpperCase()}`
      : `${phone} · Onboarding`;
    const convState = conv ? conv.state : "onboarding_lang";

    document.getElementById("waAvatar").textContent = shopName.slice(0, 1).toUpperCase();
    document.getElementById("waShopName").textContent = shopName;
    document.getElementById("waShopMeta").textContent = meta;
    document.getElementById("waConvState").textContent = convState;

    const msgBox = document.getElementById("waMessages");
    const msgs = data.messages || [];
    if (msgs.length === 0) {
      msgBox.innerHTML = `
        <div class="empty-state">
          <p>No messages yet.</p>
          <small>Send "Namaste" to begin onboarding, or query a product rate like "DAP ka rate".</small>
        </div>
      `;
    } else {
      msgBox.innerHTML = msgs
        .map((m) => {
          const cls = m.direction === "inbound"
            ? "inbound"
            : m.sender_type === "alert"
            ? "alert"
            : m.sender_type === "agent"
            ? "agent"
            : "outbound";
          const senderLabel =
            m.direction === "inbound"
              ? "Retailer"
              : m.sender_type === "alert"
              ? "Cluster Alert"
              : m.sender_type === "agent"
              ? "Human Agent"
              : "Gramik Bot";
          return `
            <div class="bubble ${cls}">
              <div>${escapeHtml(m.body)}</div>
              <div class="bubble-meta">
                <span>${escapeHtml(senderLabel)}</span>
                <span>${escapeHtml(formatShortTime(m.timestamp))}</span>
              </div>
            </div>
          `;
        })
        .join("");
      scrollChatToBottom();
    }
    renderDynamicQuickReplies(msgs);

    const ctxBar = document.getElementById("retailerContextBar");
    const clusterChips = (data.clusters || [])
      .slice(0, 3)
      .map((c) => `<span class="pill">${escapeHtml(c.label)}</span>`)
      .join("");
    const latestOrder = (data.orders || [])[0];
    const orderHtml = latestOrder
      ? `<span class="pill">Last Order: #${escapeHtml(latestOrder.order_id)} (${escapeHtml(formatInr(latestOrder.total))})</span>`
      : "";
    ctxBar.innerHTML = clusterChips || orderHtml
      ? `${clusterChips} ${orderHtml}`
      : `<span>Not linked to a cluster yet. Query a product rate or complete onboarding.</span>`;
  } catch (err) {
    setBanner("chatStateBanner", "error", err.message);
    showToast(err.message, "error");
  }
}

function scrollChatToBottom() {
  const msgBox = document.getElementById("waMessages");
  if (!msgBox) return;
  requestAnimationFrame(() => {
    msgBox.scrollTop = msgBox.scrollHeight;
  });
}

function showTypingIndicator() {
  const msgBox = document.getElementById("waMessages");
  if (!msgBox || document.getElementById("waTypingIndicator")) return;
  const el = document.createElement("div");
  el.id = "waTypingIndicator";
  el.className = "typing-bubble";
  el.innerHTML = `
    <span>Gramik Bot typing</span>
    <span class="typing-dots"><span></span><span></span><span></span></span>
  `;
  msgBox.appendChild(el);
  scrollChatToBottom();
}

function hideTypingIndicator() {
  const el = document.getElementById("waTypingIndicator");
  if (el) el.remove();
}

function extractNumberedQuickReplies(text) {
  if (!text) return [];
  const options = [];
  const seen = new Set();
  // Match numbered options like "1. Hindi 2. English" or multiline "1. DAP 50kg - Rs. 1,350/bag"
  const regex = /(?:^|\s)(\d{1,2})\.\s+([^\n]+?)(?=\s+\d{1,2}\.\s|$|\n)/g;
  let match;
  while ((match = regex.exec(text)) !== null) {
    const num = match[1];
    let label = match[2].trim().replace(/[.,]+$/, "");
    if (label.length > 26) {
      label = label.slice(0, 24).trim() + "…";
    }
    if (!seen.has(num) && label) {
      seen.add(num);
      options.push({ num, label: `${num}. ${label}` });
    }
  }
  return options;
}

function renderDynamicQuickReplies(msgs) {
  const container = document.getElementById("dynamicQuickReplies");
  if (!container) return;
  const lastOutbound = [...msgs].reverse().find((m) => m.direction === "outbound");
  const options = lastOutbound ? extractNumberedQuickReplies(lastOutbound.body) : [];
  if (options.length === 0) {
    container.classList.add("hidden");
    container.innerHTML = "";
    return;
  }
  container.classList.remove("hidden");
  container.innerHTML = options
    .map(
      (opt) =>
        `<button type="button" class="quick-reply-btn" data-num="${escapeHtml(opt.num)}">${escapeHtml(opt.label)}</button>`
    )
    .join("");
  container.querySelectorAll(".quick-reply-btn").forEach((btn) => {
    btn.addEventListener("click", () => sendWhatsAppMessage(btn.dataset.num));
  });
}

function buildMetaWebhookPayload(phone, body, shopName) {
  return {
    object: "whatsapp_business_account",
    entry: [
      {
        id: "gramik-whatsapp-sim",
        changes: [
          {
            field: "messages",
            value: {
              messaging_product: "whatsapp",
              metadata: {
                display_phone_number: "919800000000",
                phone_number_id: "gramik-sim-phone-id",
              },
              contacts: [
                {
                  profile: { name: shopName || phone },
                  wa_id: phone,
                },
              ],
              messages: [
                {
                  from: phone,
                  id: `wamid.${Date.now()}.${Math.random().toString(36).slice(2, 8)}`,
                  timestamp: String(Math.floor(Date.now() / 1000)),
                  type: "text",
                  text: { body },
                },
              ],
            },
          },
        ],
      },
    ],
  };
}

async function sendWhatsAppMessage(text) {
  const clean = text.trim();
  if (!clean) return;
  if (!state.selectedPhone) {
    setBanner("chatStateBanner", "error", "Select a retailer or click '+ New Phone' first.");
    return;
  }

  const btn = document.getElementById("waSendBtn");
  btn.disabled = true;
  document.getElementById("waInput").value = "";
  showTypingIndicator();
  setBanner("chatStateBanner", "loading", "Sending via Meta WhatsApp webhook...");
  try {
    const activeRetailer = state.retailers.find((r) => r.phone === state.selectedPhone);
    const metaPayload = buildMetaWebhookPayload(
      state.selectedPhone,
      clean,
      activeRetailer ? activeRetailer.shop_name : state.selectedPhone
    );
    await apiJson("/webhook/whatsapp", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(metaPayload),
    });
    hideTypingIndicator();
    setBanner("chatStateBanner", "success", "Delivered via Meta webhook.");
    setTimeout(() => setBanner("chatStateBanner", "", ""), 1500);
    await loadChatTranscript(state.selectedPhone);
    await loadRetailers();
  } catch (err) {
    hideTypingIndicator();
    setBanner("chatStateBanner", "error", err.message);
  } finally {
    btn.disabled = false;
  }
}

// --- Screen 2: Human Agent Console ---
async function loadAgentConsole() {
  setBanner("agentStateBanner", "loading", "Loading agent queue and clusters...");
  try {
    const params = new URLSearchParams();
    if (state.selectedAgentId) params.set("agent_id", state.selectedAgentId);
    const data = await apiJson(`/api/agent/console?${params.toString()}`);
    state.agentConsole = data;
    setBanner("agentStateBanner", "", "");

    // Populate agent dropdown
    const select = document.getElementById("agentSelect");
    const prevVal = state.selectedAgentId;
    select.innerHTML = `<option value="">All Agents</option>` +
      (data.agents || [])
        .map((a) => `<option value="${escapeHtml(a.id)}">${escapeHtml(a.name)} (${a.waiting_chats} waiting)</option>`)
        .join("");
    select.value = prevVal;

    // Update badge
    const totalWaiting = (data.agents || []).reduce((acc, a) => acc + Number(a.waiting_chats || 0), 0);
    document.getElementById("queueBadge").textContent = String(totalWaiting);

    // Stats row
    document.getElementById("agentStatsRow").innerHTML = (data.agents || [])
      .map(
        (a) => `
        <div class="stat-box">
          <div class="label">${escapeHtml(a.name)}</div>
          <div class="value">${a.waiting_chats} waiting · ${a.cluster_count} clusters</div>
        </div>
      `
      )
      .join("");

    renderAgentQueue(data.queue || []);
    renderAgentClusters(data.clusters || []);
  } catch (err) {
    setBanner("agentStateBanner", "error", err.message);
  }
}

function formatWaitDuration(waitingSince, fallbackSeconds) {
  let secs = Number(fallbackSeconds || 0);
  if (waitingSince) {
    const dt = new Date(waitingSince);
    if (!Number.isNaN(dt.getTime())) {
      secs = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 1000));
    }
  }
  if (secs < 60) return "Wait: <1m";
  const mins = Math.floor(secs / 60);
  if (mins < 60) return `Wait: ${mins}m`;
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  return `Wait: ${hrs}h ${rem}m`;
}

function renderAgentQueue(queue) {
  document.getElementById("queueCountText").textContent = `${queue.length} waiting`;
  const listEl = document.getElementById("agentQueueList");

  if (queue.length === 0) {
    listEl.innerHTML = `
      <div class="empty-state">
        <p>Queue is clear!</p>
        <small>No retailers are waiting for a human agent right now.</small>
      </div>
    `;
    document.getElementById("handoverEmpty").classList.remove("hidden");
    document.getElementById("handoverDetail").classList.add("hidden");
    document.getElementById("handoverPricesEmpty").classList.remove("hidden");
    document.getElementById("handoverLivePrices").classList.add("hidden");
    return;
  }

  if (!state.selectedHandoverRetailerId || !queue.some((q) => q.retailer_id === state.selectedHandoverRetailerId)) {
    state.selectedHandoverRetailerId = queue[0].retailer_id;
  }

  listEl.innerHTML = queue
    .map((q) => {
      const active = q.retailer_id === state.selectedHandoverRetailerId ? "active" : "";
      const lastMsg = (q.messages || []).slice(-1)[0];
      const unread = Number(q.unread_count || 0);
      const unreadHtml = unread > 0
        ? `<span class="unread-badge">${unread} unread</span>`
        : `<span class="wait-badge">Replied</span>`;
      const waitLabel = formatWaitDuration(q.waiting_since, q.wait_seconds);
      return `
        <button type="button" class="queue-item ${active}" data-ret-id="${escapeHtml(q.retailer_id)}">
          <div class="retailer-item-top">
            <span>${escapeHtml(q.shop_name || q.phone)}</span>
            <span class="pill handover">${escapeHtml(q.agent_name || "Unassigned")}</span>
          </div>
          <div class="retailer-item-sub">
            ${escapeHtml(q.district || "UP")} · ${escapeHtml(lastMsg ? lastMsg.body : "Waiting for reply")}
          </div>
          <div class="queue-badges">
            ${unreadHtml}
            <span class="wait-badge">${escapeHtml(waitLabel)}</span>
          </div>
        </button>
      `;
    })
    .join("");

  listEl.querySelectorAll(".queue-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedHandoverRetailerId = btn.dataset.retId;
      renderAgentQueue(queue);
    });
  });

  const activeChat = queue.find((q) => q.retailer_id === state.selectedHandoverRetailerId);
  if (activeChat) {
    renderHandoverDetail(activeChat);
  }
}

function renderHandoverDetail(chat) {
  document.getElementById("handoverEmpty").classList.add("hidden");
  document.getElementById("handoverDetail").classList.remove("hidden");
  document.getElementById("activeHandoverTitle").textContent = `2. ${chat.shop_name || chat.phone}`;
  document.getElementById("activeHandoverMeta").textContent =
    `${chat.phone} · ${chat.district || "UP"} · ${chat.agent_name || "Agent"}`;

  document.getElementById("pricesContextDistrict").textContent = chat.district || "Live";
  document.getElementById("handoverPricesEmpty").classList.add("hidden");
  const pricesEl = document.getElementById("handoverLivePrices");
  pricesEl.classList.remove("hidden");
  const prices = chat.live_prices || [];
  pricesEl.innerHTML = prices.length
    ? prices
        .map(
          (p) => `
          <div class="mini-price-row">
            <div class="cluster-top">
              <strong>${escapeHtml(p.sku_name)}: ${escapeHtml(formatInr(p.district_price))}/${escapeHtml(p.unit)}</strong>
              ${renderPriceDirectionBadge(p.trend)}
            </div>
            <div class="muted">${escapeHtml(p.label)}</div>
            <div class="muted">Min ${escapeHtml(formatInr(p.min_price))} · Avg ${escapeHtml(formatInr(p.avg_price))} · Max ${escapeHtml(formatInr(p.max_price))}</div>
            ${renderSparklineSvg(p.trend)}
          </div>
        `
        )
        .join("")
    : `<div class="empty-state"><small>No live prices linked for this retailer yet.</small></div>`;

  const msgEl = document.getElementById("handoverMessages");
  msgEl.innerHTML = (chat.messages || [])
    .map((m) => {
      const cls = m.direction === "inbound"
        ? "inbound"
        : m.sender_type === "alert"
        ? "alert"
        : m.sender_type === "agent"
        ? "agent"
        : "outbound";
      return `
        <div class="bubble ${cls}">
          <div>${escapeHtml(m.body)}</div>
          <div class="bubble-meta"><span>${escapeHtml(m.sender_type)}</span><span>${escapeHtml(formatShortTime(m.timestamp))}</span></div>
        </div>
      `;
    })
    .join("");
  requestAnimationFrame(() => {
    msgEl.scrollTop = msgEl.scrollHeight;
  });
}

function renderAgentClusters(clusters) {
  document.getElementById("agentClusterCount").textContent = `${clusters.length} clusters`;
  const grid = document.getElementById("agentClusterGrid");
  if (clusters.length === 0) {
    grid.innerHTML = `<div class="empty-state"><p>No clusters assigned.</p></div>`;
    return;
  }
  grid.innerHTML = clusters
    .map(
      (c) => `
      <div class="cluster-card">
        <div class="cluster-top">
          <span class="cluster-title">${escapeHtml(c.label)}</span>
          <span class="pill">${escapeHtml(c.agent_name)}</span>
        </div>
        <div class="cluster-prices">
          ${renderPriceDirectionBadge(c.trend)}
          <span>Min: <strong>${escapeHtml(formatInr(c.min_price))}</strong></span>
          <span>Avg: <strong>${escapeHtml(formatInr(c.avg_price))}</strong></span>
          <span>Max: <strong>${escapeHtml(formatInr(c.max_price))}</strong></span>
        </div>
        ${renderSparklineSvg(c.trend)}
      </div>
    `
    )
    .join("");
}

async function submitAgentReply(e) {
  e.preventDefault();
  const queue = (state.agentConsole && state.agentConsole.queue) || [];
  const chat = queue.find((q) => q.retailer_id === state.selectedHandoverRetailerId);
  if (!chat) return;

  const text = document.getElementById("agentReplyInput").value.trim();
  if (!text) {
    setBanner("agentReplyState", "error", "Please enter a reply before sending.");
    return;
  }
  const resolve = document.getElementById("resolveHandoverChk").checked;
  const agentId = chat.agent_id || state.selectedAgentId || "AGT-1";

  const btn = document.getElementById("agentReplyBtn");
  btn.disabled = true;
  setBanner("agentReplyState", "loading", "Sending reply to WhatsApp...");
  try {
    await apiJson("/api/agent/reply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        agent_id: agentId,
        retailer_id: chat.retailer_id,
        text,
        resolve_handover: resolve,
      }),
    });
    document.getElementById("agentReplyInput").value = "";
    document.getElementById("resolveHandoverChk").checked = false;
    setBanner("agentReplyState", "success", "Reply sent to retailer on WhatsApp!");
    showToast("Reply sent to retailer on WhatsApp.", "success");
    setTimeout(() => setBanner("agentReplyState", "", ""), 2200);
    await loadAgentConsole();
  } catch (err) {
    setBanner("agentReplyState", "error", err.message);
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
}

// --- Screen 3: Clusters & Price Feed ---
async function loadClustersAndFeed() {
  setBanner("clustersStateBanner", "loading", "Loading live clusters and price history...");
  try {
    const search = document.getElementById("clusterSearch").value.trim();
    const district = document.getElementById("clusterDistrictFilter").value;
    const agentId = document.getElementById("clusterAgentFilter").value;
    const params = new URLSearchParams();
    if (search) params.set("search", search);
    if (district) params.set("district", district);
    if (agentId) params.set("agent_id", agentId);

    const [health, clustersData, runsData, consoleData] = await Promise.all([
      apiJson("/health"),
      apiJson(`/api/clusters?${params.toString()}`),
      apiJson("/api/price-runs?limit=15"),
      apiJson("/api/agent/console"),
    ]);

    state.health = health;
    state.clusters = clustersData.clusters || [];
    state.priceRunsData = runsData;

    const agentFilter = document.getElementById("clusterAgentFilter");
    const prevAgent = agentFilter.value;
    agentFilter.innerHTML = `<option value="">All Agents</option>` +
      (consoleData.agents || [])
        .map((a) => `<option value="${escapeHtml(a.id)}">${escapeHtml(a.name)}</option>`)
        .join("");
    agentFilter.value = prevAgent;

    document.getElementById("feedMetaText").textContent =
      `Method: SKU + Price-Band (${health.cluster_band_pct}% band) · Alert threshold: ${health.alert_threshold_pct}% · Auto-run every ${health.price_run_interval_seconds}s`;

    document.getElementById("healthSummaryRow").innerHTML = `
      <div class="stat-box"><div class="label">SKUs</div><div class="value">${health.counts.products}</div></div>
      <div class="stat-box"><div class="label">Active Clusters</div><div class="value">${health.counts.clusters}</div></div>
      <div class="stat-box"><div class="label">Price Runs</div><div class="value">${health.counts.price_runs}</div></div>
      <div class="stat-box"><div class="label">Retailers</div><div class="value">${health.counts.retailers}</div></div>
    `;

    setBanner("clustersStateBanner", "", "");
    renderClusterGrid(state.clusters);
    renderLogs(runsData);
  } catch (err) {
    setBanner("clustersStateBanner", "error", err.message);
  }
}

function renderClusterGrid(clusters) {
  document.getElementById("clusterCountLabel").textContent = `${clusters.length} clusters`;
  const grid = document.getElementById("clusterGrid");
  if (clusters.length === 0) {
    grid.innerHTML = `
      <div class="empty-state">
        <p>No clusters match these filters.</p>
        <small>Clear filters or trigger a price update.</small>
        <div style="margin-top: 10px;">
          <button type="button" class="btn btn-sm btn-outline" id="btnClearClusterFilters">Clear filters</button>
        </div>
      </div>
    `;
    const clearBtn = document.getElementById("btnClearClusterFilters");
    if (clearBtn) {
      clearBtn.addEventListener("click", () => {
        document.getElementById("clusterSearch").value = "";
        document.getElementById("clusterDistrictFilter").value = "";
        document.getElementById("clusterAgentFilter").value = "";
        document.querySelectorAll("#clusterDistrictChips .chip").forEach((ch) => {
          ch.classList.toggle("active", ch.dataset.district === "");
        });
        loadClustersAndFeed();
      });
    }
    return;
  }

  grid.innerHTML = clusters
    .map((c) => {
      const membersHtml = (c.members || [])
        .map(
          (m) => `<span class="member-tag">${escapeHtml(m.district)}: ${escapeHtml(formatInr(m.price))}</span>`
        )
        .join("");
      return `
        <article class="cluster-card">
          <div class="cluster-top">
            <span class="cluster-title">${escapeHtml(c.label)}</span>
            <span class="pill">${escapeHtml(c.id)}</span>
          </div>
          <div class="cluster-prices">
            ${renderPriceDirectionBadge(c.trend)}
            <span>Avg: <strong>${escapeHtml(formatInr(c.avg_price))}</strong></span>
            <span>Agent: <strong>${escapeHtml(c.agent_name)}</strong></span>
            <span>Retailers: <strong>${c.retailer_count}</strong></span>
          </div>
          <div class="cluster-members">${membersHtml}</div>
          ${renderSparklineSvg(c.trend)}
        </article>
      `;
    })
    .join("");
}

function renderLogs(runsData) {
  const changeEl = document.getElementById("changeLogList");
  const changes = runsData.change_logs || [];
  const changeCountEl = document.getElementById("changeLogCount");
  if (changeCountEl) changeCountEl.textContent = `${changes.length} recent changes`;
  changeEl.innerHTML = changes.length
    ? changes
        .map(
          (ch) => `
          <div class="log-item">
            <span class="change-badge change-${escapeHtml(ch.change_type)}">${escapeHtml(ch.change_type)}</span>
            <strong>Run #${ch.run_id}</strong> · ${escapeHtml(ch.details)}
            <div class="muted">${escapeHtml(formatShortTime(ch.created_at))}</div>
          </div>
        `
        )
        .join("")
    : `<div class="empty-state"><small>No cluster changes logged yet.</small></div>`;

  const alertEl = document.getElementById("alertLogList");
  const alerts = runsData.alert_logs || [];
  const alertCountEl = document.getElementById("alertLogCount");
  if (alertCountEl) alertCountEl.textContent = `${alerts.length} alerts sent`;
  alertEl.innerHTML = alerts.length
    ? alerts
        .map(
          (al) => `
          <div class="log-item">
            <strong>${escapeHtml(al.shop_name)}</strong> (${escapeHtml(al.district)}) · ${escapeHtml(al.sku_name)}:
            ${escapeHtml(formatInr(al.old_price))} -> ${escapeHtml(formatInr(al.new_price))} (${al.pct_change > 0 ? "+" : ""}${al.pct_change}%)
            <div class="muted">Run #${al.run_id} · ${escapeHtml(formatShortTime(al.sent_at))}</div>
          </div>
        `
        )
        .join("")
    : `<div class="empty-state"><small>No price alerts triggered yet. Click "Run Price Feed Now" to simulate an hourly update.</small></div>`;

  const runsEl = document.getElementById("priceRunsList");
  const runs = runsData.runs || [];
  runsEl.innerHTML = runs.length
    ? runs
        .map(
          (r) => `
          <div class="log-item">
            <strong>Run #${r.id}</strong> (${escapeHtml(r.source)}) · ${r.rows_in} prices in, <strong>${r.rows_changed} changed</strong>
            <div class="muted">${escapeHtml(r.run_key)} · ${escapeHtml(formatShortTime(r.finished_at || r.started_at))}</div>
          </div>
        `
        )
        .join("")
    : `<div class="empty-state"><small>No price runs recorded.</small></div>`;
}

async function triggerPriceRun() {
  const btn = document.getElementById("btnTriggerRun");
  btn.disabled = true;
  setBanner("clustersStateBanner", "loading", "Running hourly price feed, re-clustering & sending alerts...");
  try {
    const res = await apiJson("/api/price-runs/trigger", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ shock_skus: 4 }),
    });
    const run = res.run || {};
    const cl = res.clustering || {};
    const alertCount = (res.alerts || []).length;
    await loadClustersAndFeed();
    const summaryMsg = `Run #${run.run_id}: ${run.rows_changed} prices changed, ${cl.changes_count || 0} cluster updates, ${alertCount} alerts sent.`;
    setBanner("clustersStateBanner", "success", summaryMsg);
    showToast(summaryMsg, "success");
  } catch (err) {
    setBanner("clustersStateBanner", "error", err.message);
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
}

// --- WebSocket Live Sync ---
function connectWebSocket() {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const wsUrl = `${proto}//${window.location.host}/ws`;
  const pill = document.getElementById("wsStatus");
  const txt = document.getElementById("wsStatusText");

  const ws = new WebSocket(wsUrl);
  state.ws = ws;

  ws.onopen = () => {
    pill.className = "ws-pill connected";
    txt.textContent = "Live WS";
  };

  ws.onmessage = async (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.event === "message_added") {
        if (state.selectedPhone && (msg.data.phone === state.selectedPhone || msg.data.retailer_id === state.selectedRetailerId)) {
          await loadChatTranscript(state.selectedPhone);
        }
        await loadRetailers();
        await loadAgentConsole();
      } else if (msg.event === "agent_queue_updated") {
        await loadAgentConsole();
        await loadRetailers();
      } else if (msg.event === "price_run_completed") {
        if (state.selectedPhone) {
          await loadChatTranscript(state.selectedPhone);
        }
        await loadAgentConsole();
        if (state.activeScreen === "clusters") {
          await loadClustersAndFeed();
        }
      }
    } catch {
      // Ignore malformed WS payloads
    }
  };

  ws.onclose = () => {
    pill.className = "ws-pill error";
    txt.textContent = "Reconnecting...";
    setTimeout(connectWebSocket, 2500);
  };
}

// --- Event Wiring ---
function initApp() {
  const tabs = [...document.querySelectorAll(".tab-btn")];
  tabs.forEach((btn, idx) => {
    btn.addEventListener("click", () => switchScreen(btn.dataset.screen));
    btn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        const nextIdx = e.key === "ArrowRight"
          ? (idx + 1) % tabs.length
          : (idx - 1 + tabs.length) % tabs.length;
        tabs[nextIdx].focus();
        switchScreen(tabs[nextIdx].dataset.screen);
      }
    });
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      document.getElementById("newPhoneForm").classList.add("hidden");
      const container = document.getElementById("toastContainer");
      if (container) container.innerHTML = "";
    }
  });

  let lastIsMobile = window.innerWidth < 760;
  const applyMobilePanelState = (isMobile) => {
    ["panelRetailerSelector", "panelAgentClusters", "panelChangeLog", "panelAlertRuns"].forEach((id) => {
      const el = document.getElementById(id);
      if (!el) return;
      if (isMobile) el.removeAttribute("open");
      else el.setAttribute("open", "");
    });
  };
  if (lastIsMobile) applyMobilePanelState(true);
  window.addEventListener("resize", () => {
    const isMobile = window.innerWidth < 760;
    if (isMobile !== lastIsMobile) {
      lastIsMobile = isMobile;
      applyMobilePanelState(isMobile);
    }
  });

  document.getElementById("retailerSearch").addEventListener("input", loadRetailers);
  document.getElementById("retailerDistrictFilter").addEventListener("change", loadRetailers);

  document.getElementById("btnNewRetailer").addEventListener("click", () => {
    document.getElementById("newPhoneForm").classList.toggle("hidden");
  });

  document.getElementById("btnQuickNewPhone").addEventListener("click", () => {
    document.getElementById("newPhoneForm").classList.remove("hidden");
    document.getElementById("customPhoneInput").focus();
  });

  document.getElementById("waRetailerQuickSelect").addEventListener("change", (e) => {
    if (e.target.value) {
      selectRetailer(e.target.value);
    }
  });

  document.getElementById("btnStartCustomPhone").addEventListener("click", async () => {
    const raw = document.getElementById("customPhoneInput").value.trim();
    const digits = raw.replace(/\D/g, "");
    if (digits.length < 10) {
      setBanner("retailerListState", "error", "Enter a valid 10 or 12-digit phone number.");
      return;
    }
    const phone = digits.length === 10 ? "91" + digits : digits;
    document.getElementById("newPhoneForm").classList.add("hidden");
    await selectRetailer(phone);
  });

  document.getElementById("waForm").addEventListener("submit", (e) => {
    e.preventDefault();
    sendWhatsAppMessage(document.getElementById("waInput").value);
  });

  document.querySelectorAll(".quick-chips .chip").forEach((chip) => {
    chip.addEventListener("click", () => sendWhatsAppMessage(chip.dataset.msg));
  });

  document.getElementById("agentSelect").addEventListener("change", (e) => {
    state.selectedAgentId = e.target.value;
    loadAgentConsole();
  });
  document.getElementById("btnRefreshAgent").addEventListener("click", loadAgentConsole);
  document.getElementById("agentReplyForm").addEventListener("submit", submitAgentReply);

  document.getElementById("btnInsertBestRate").addEventListener("click", () => {
    const queue = (state.agentConsole && state.agentConsole.queue) || [];
    const chat = queue.find((q) => q.retailer_id === state.selectedHandoverRetailerId);
    if (!chat || !chat.live_prices || chat.live_prices.length === 0) return;
    const top = chat.live_prices[0];
    const owner = (chat.owner_name || "Sir").split(" ")[0];
    document.getElementById("agentReplyInput").value =
      `Namaste ${owner} ji, ${top.sku_name} ka aaj ka best rate ${formatInr(top.district_price)} hai. Kitna chahiye?`;
  });

  document.getElementById("btnTriggerRun").addEventListener("click", triggerPriceRun);
  document.getElementById("btnRefreshClusters").addEventListener("click", loadClustersAndFeed);
  const districtSelect = document.getElementById("clusterDistrictFilter");
  const districtChips = [...document.querySelectorAll("#clusterDistrictChips .chip")];
  const syncDistrictChips = (val) => {
    districtChips.forEach((ch) => ch.classList.toggle("active", ch.dataset.district === val));
  };
  districtChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      districtSelect.value = chip.dataset.district;
      syncDistrictChips(chip.dataset.district);
      loadClustersAndFeed();
    });
  });

  document.getElementById("clusterSearch").addEventListener("input", loadClustersAndFeed);
  districtSelect.addEventListener("change", () => {
    syncDistrictChips(districtSelect.value);
    loadClustersAndFeed();
  });
  document.getElementById("clusterAgentFilter").addEventListener("change", loadClustersAndFeed);

  connectWebSocket();
  loadRetailers();
  loadAgentConsole();
  setInterval(() => {
    if (state.agentConsole && state.agentConsole.queue && state.agentConsole.queue.length > 0) {
      renderAgentQueue(state.agentConsole.queue);
    }
  }, 30000);
}

document.addEventListener("DOMContentLoaded", initApp);
