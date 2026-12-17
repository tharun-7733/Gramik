const C = window.GramikComponents;
const { escapeHtml, formatInr } = C;

// Re-export helpers used across UI handlers and tests
const formatWaitDuration = C.formatWaitDuration;
const renderPriceDirectionBadge = C.PriceDirectionBadge;

const state = {
  activeScreen: "chat",
  lastAlertedPhone: null,
  lastAlertedShop: null,
  retailers: [],
  selectedPhone: null,
  selectedRetailerId: null,
  selectedConvState: "bot",
  agentConsole: null,
  selectedAgentId: "",
  selectedHandoverRetailerId: null,
  clusters: [],
  priceRunsData: null,
  health: null,
  ws: null,
};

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

function formatConvStateLabel(convState) {
  const labels = {
    onboarding_lang: "Onboarding: Language",
    onboarding_shop: "Onboarding: Shop Name",
    onboarding_pin: "Onboarding: Pin Code",
    bot: "Bot Ready",
    awaiting_qty: "Entering Qty",
    awaiting_confirm: "Confirming Order",
    human_handover: "With Human Agent",
  };
  return labels[convState] || convState;
}

function getWhatsAppHelperHint(convState, msgs) {
  if (convState === "human_handover") {
    return "Chat is with a human agent. Reply from the Agent Console, or type 'menu' to return to the bot.";
  }
  if (convState === "awaiting_qty") {
    return "Enter bag/bottle quantity (e.g. 20), or send 0 to cancel.";
  }
  if (convState === "awaiting_confirm") {
    return "Tap 1 to Confirm order, 2 to Edit quantity, or 3 to Cancel.";
  }
  if (convState.startsWith("onboarding_")) {
    return "Follow the onboarding prompt above, or tap 1 for Hindi / 2 for English.";
  }
  if (!msgs || msgs.length === 0) {
    return "Start by tapping 'Namaste' or 'DAP ka rate' below.";
  }
  return "Type any Hindi/English product name (e.g. DAP ka rate, Urea), 'status', or tap a quick reply.";
}

function setDemoHint(text) {
  const el = document.getElementById("demoStepHint");
  if (el) el.textContent = text;
}

// --- Screen Switching ---
function switchScreen(screenName) {
  if (!screenName) return;
  state.activeScreen = screenName;
  document.querySelectorAll(".tab-btn[data-screen]").forEach((btn) => {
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

// --- Screen 1: WhatsApp Simulator ---
function syncQuickRetailerSelect() {
  const sel = document.getElementById("waRetailerQuickSelect");
  if (!sel) return;
  const options = state.retailers
    .map((r) => {
      const tag = r.conversation_state === "human_handover" ? " [Waiting]" : "";
      return `<option value="${escapeHtml(r.phone)}">${escapeHtml(r.shop_name || r.phone)} (${escapeHtml(r.district || "New")})${tag}</option>`;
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

async function loadRetailers({ silent = false } = {}) {
  if (!silent) {
    setBanner("retailerListState", "loading", "Loading retailers...");
  }
  try {
    const search = document.getElementById("retailerSearch").value.trim();
    const district = document.getElementById("retailerDistrictFilter").value;
    const params = new URLSearchParams({ limit: "200" });
    if (search) params.set("search", search);
    if (district) params.set("district", district);

    const data = await apiJson(`/api/retailers?${params.toString()}`);
    state.retailers = data.retailers || [];

    if (state.retailers.length === 0) {
      syncQuickRetailerSelect();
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

function renderRetailerList() {
  syncQuickRetailerSelect();
  const listEl = document.getElementById("retailerList");
  listEl.innerHTML = state.retailers
    .map((r) => C.RetailerRow(r, r.phone === state.selectedPhone))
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
  const regex = /(?:^|\s)(\d{1,2})\.\s+([^\n]+?)(?=\s+\d{1,2}\.\s|$|\n)/g;
  let match;
  while ((match = regex.exec(text)) !== null) {
    const num = match[1];
    let label = match[2].trim().replace(/[.,]+$/, "");
    if (label.length > 26) label = label.slice(0, 24).trim() + "…";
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

async function loadChatTranscript(phone, { silent = false } = {}) {
  if (!phone) return;
  if (!silent) {
    setBanner("chatStateBanner", "loading", "Loading chat messages...");
  }
  try {
    const data = await apiJson(`/api/retailers/${encodeURIComponent(phone)}/messages`);
    setBanner("chatStateBanner", "", "");

    const ret = data.retailer;
    const conv = data.conversation;
    state.selectedRetailerId = ret ? ret.id : null;

    const shopName = ret && ret.shop_name ? ret.shop_name : `New Retailer (${phone})`;
    const meta =
      ret && ret.district
        ? `${ret.phone} · ${ret.district} (${ret.pin_code}) · ${(ret.language || "hi").toUpperCase()}`
        : `${phone} · Onboarding`;
    const convState = conv ? conv.state : "onboarding_lang";
    state.selectedConvState = convState;

    document.getElementById("waAvatar").textContent = shopName.slice(0, 1).toUpperCase();
    document.getElementById("waShopName").textContent = shopName;
    document.getElementById("waShopMeta").textContent = meta;
    document.getElementById("waConvState").textContent = convState;

    const msgBox = document.getElementById("waMessages");
    const msgs = data.messages || [];
    if (msgs.length === 0) {
      msgBox.innerHTML = C.EmptyState(
        "No messages yet.",
        'Send "Namaste" to begin onboarding, or query a product rate like "DAP ka rate".'
      );
    } else {
      msgBox.innerHTML = msgs.map(C.ChatBubble).join("");
      scrollChatToBottom();
    }
    document.getElementById("waConvState").textContent = formatConvStateLabel(convState);
    const hintEl = document.getElementById("waHelperHint");
    if (hintEl) hintEl.textContent = getWhatsAppHelperHint(convState, msgs);
    renderDynamicQuickReplies(msgs);

    const ctxBar = document.getElementById("retailerContextBar");
    const assignedAgents = [...new Set((data.clusters || []).map((c) => c.agent_name).filter(Boolean))];
    const agentBadge = assignedAgents.length
      ? `<span class="pill handover">Cluster Agent: ${escapeHtml(assignedAgents.join(", "))}</span>`
      : "";
    const clusterChips = (data.clusters || [])
      .slice(0, 3)
      .map((c) => `<span class="pill">${escapeHtml(c.label)}</span>`)
      .join("");
    const latestOrder = (data.orders || [])[0];
    const orderHtml = latestOrder
      ? `<span class="pill">Last Order: #${escapeHtml(latestOrder.order_id)} (${escapeHtml(formatInr(latestOrder.total))})</span>`
      : "";
    ctxBar.innerHTML =
      agentBadge || clusterChips || orderHtml
        ? `${agentBadge} ${clusterChips} ${orderHtml}`
        : `<span>Not linked to a cluster yet. Query a product rate or complete onboarding.</span>`;
  } catch (err) {
    setBanner("chatStateBanner", "error", err.message);
  }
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
              contacts: [{ profile: { name: shopName || phone }, wa_id: phone }],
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
  if (state.selectedConvState !== "human_handover") {
    showTypingIndicator();
  }
  setBanner("chatStateBanner", "loading", "Sending via Meta WhatsApp webhook...");
  try {
    const activeRetailer = state.retailers.find((r) => r.phone === state.selectedPhone);
    const metaPayload = buildMetaWebhookPayload(
      state.selectedPhone,
      clean,
      activeRetailer ? activeRetailer.shop_name : state.selectedPhone
    );
    const whRes = await apiJson("/webhook/whatsapp", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(metaPayload),
    });
    hideTypingIndicator();
    setBanner("chatStateBanner", "success", "Delivered via Meta webhook.");
    setTimeout(() => setBanner("chatStateBanner", "", ""), 1500);
    await loadChatTranscript(state.selectedPhone, { silent: true });
    await loadRetailers({ silent: true });
    return whRes;
  } catch (err) {
    hideTypingIndicator();
    setBanner("chatStateBanner", "error", err.message);
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
}

// --- Screen 2: Three-Panel Agent Console ---
async function loadAgentConsole({ silent = false } = {}) {
  if (!silent) {
    setBanner("agentStateBanner", "loading", "Loading agent queue and clusters...");
  }
  try {
    const params = new URLSearchParams();
    if (state.selectedAgentId) params.set("agent_id", state.selectedAgentId);
    const data = await apiJson(`/api/agent/console?${params.toString()}`);
    state.agentConsole = data;
    setBanner("agentStateBanner", "", "");

    const select = document.getElementById("agentSelect");
    const prevVal = state.selectedAgentId;
    select.innerHTML =
      `<option value="">All Agents</option>` +
      (data.agents || [])
        .map((a) => `<option value="${escapeHtml(a.id)}">${escapeHtml(a.name)} (${a.waiting_chats} waiting)</option>`)
        .join("");
    select.value = prevVal;

    const totalWaiting = (data.agents || []).reduce((acc, a) => acc + Number(a.waiting_chats || 0), 0);
    document.getElementById("queueBadge").textContent = String(totalWaiting);

    const statsEl = document.getElementById("agentStatsRow");
    statsEl.innerHTML = (data.agents || [])
      .map((a) => C.StatCard(a.name, `${a.waiting_chats} waiting · ${a.cluster_count} clusters`))
      .join("");
    statsEl.querySelectorAll(".stat-box").forEach((box, idx) => {
      const ag = (data.agents || [])[idx];
      if (!ag) return;
      box.style.cursor = "pointer";
      box.title = "Click to filter by " + ag.name;
      if (state.selectedAgentId === ag.id) {
        box.style.outline = "2px solid var(--green)";
      }
      box.addEventListener("click", () => {
        state.selectedAgentId = state.selectedAgentId === ag.id ? "" : ag.id;
        loadAgentConsole();
      });
    });

    renderAgentQueue(data.queue || []);
    renderAgentClusters(data.clusters || []);
  } catch (err) {
    setBanner("agentStateBanner", "error", err.message);
  }
}

function renderAgentQueue(queue) {
  document.getElementById("queueCountText").textContent = `${queue.length} waiting`;
  const listEl = document.getElementById("agentQueueList");

  if (queue.length === 0) {
    listEl.innerHTML = C.EmptyState(
      "Queue is clear!",
      "No retailers are waiting for a human agent right now."
    );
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
    .map((q) => C.QueueRow(q, q.retailer_id === state.selectedHandoverRetailerId))
    .join("");
  // Keep badge class reference clear for live unread status styling
  listEl.querySelectorAll(".queue-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (state.selectedHandoverRetailerId !== btn.dataset.retId) {
        state.selectedHandoverRetailerId = btn.dataset.retId;
        document.getElementById("agentReplyInput").value = "";
        document.getElementById("resolveHandoverChk").checked = false;
        setBanner("agentReplyState", "", "");
      }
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
  const reasonLabels = {
    reply_to_price_alert: "Replied to price alert",
    alert_option_2: "Requested agent from alert",
    retailer_requested_agent: "Requested agent",
    rate_menu_agent_option: "Requested agent from rate card",
    menu_agent_option: "Requested agent from menu",
    order_qty_agent_escape: "Requested agent during order",
    order_confirm_agent_escape: "Requested agent at confirm",
    bot_fallback: "Bot could not answer",
    seed_demo_handover: "Waiting inquiry",
  };
  const reasonText = reasonLabels[(chat.context && chat.context.handover_reason) || ""] || "Handover";
  document.getElementById("activeHandoverTitle").textContent = `2. ${chat.shop_name || chat.phone}`;
  document.getElementById("activeHandoverMeta").textContent =
    `${chat.phone} · ${chat.district || "UP"} · ${chat.agent_name || "Agent"} · ${reasonText}`;

  document.getElementById("pricesContextDistrict").textContent = chat.district || "Live";
  document.getElementById("handoverPricesEmpty").classList.add("hidden");
  const pricesEl = document.getElementById("handoverLivePrices");
  pricesEl.classList.remove("hidden");
  const prices = chat.live_prices || [];
  pricesEl.innerHTML = prices.length
    ? prices.map(C.LivePriceRow).join("")
    : C.EmptyState("No live prices linked", "Waiting for retailer SKU selection.");

  const msgEl = document.getElementById("handoverMessages");
  msgEl.innerHTML = (chat.messages || []).map(C.ChatBubble).join("");
  requestAnimationFrame(() => {
    msgEl.scrollTop = msgEl.scrollHeight;
  });
}

function renderAgentClusters(clusters) {
  document.getElementById("agentClusterCount").textContent = `${clusters.length} clusters`;
  const grid = document.getElementById("agentClusterGrid");
  const html =
    clusters.length === 0
      ? C.EmptyState("No clusters assigned.")
      : clusters.map((c) => C.ClusterCard(c, { showMembers: false })).join("");
  grid.innerHTML = html;

  const panel3Owned = document.getElementById("panel3OwnedView");
  if (panel3Owned) {
    panel3Owned.innerHTML =
      clusters.length === 0
        ? C.EmptyState("No clusters assigned.")
        : clusters.slice(0, 15).map((c) => C.ClusterCard(c, { showMembers: false })).join("");
  }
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
    await loadAgentConsole({ silent: true });
    await loadRetailers({ silent: true });
  } catch (err) {
    setBanner("agentReplyState", "error", err.message);
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
}

// --- Screen 3: Dashboard ---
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
    agentFilter.innerHTML =
      `<option value="">All Agents</option>` +
      (consoleData.agents || [])
        .map((a) => `<option value="${escapeHtml(a.id)}">${escapeHtml(a.name)}</option>`)
        .join("");
    agentFilter.value = prevAgent;

    const interval = Number(health.price_run_interval_seconds || 120);
    let nextInText = `Auto-update every ${interval}s`;
    if (health.last_run_at && interval > 0) {
      const lastMs = new Date(health.last_run_at).getTime();
      if (!Number.isNaN(lastMs)) {
        const elapsed = Math.max(0, Math.floor((Date.now() - lastMs) / 1000));
        const rem = Math.max(0, interval - (elapsed % interval));
        nextInText = `Auto-update every ${interval}s (next in ~${rem}s)`;
      }
    }
    document.getElementById("feedMetaText").textContent =
      `Method: SKU + Price-Band (${health.cluster_band_pct}% band) · Alert threshold: >=${health.alert_threshold_pct}% · ${nextInText}`;

    document.getElementById("healthSummaryRow").innerHTML = [
      C.StatCard("SKUs", health.counts.products),
      C.StatCard("Active Clusters", health.counts.clusters),
      C.StatCard("Price Runs", health.counts.price_runs),
      C.StatCard("Retailers", health.counts.retailers),
    ].join("");

    const pipeEl = document.getElementById("pipelineSteps");
    if (pipeEl) {
      const c = health.counts;
      const pipeData = [
        ["1. Price feed", `${c.price_runs} runs · ${c.products} SKUs`],
        ["2. Price clusters", `${c.clusters} clusters rebuilt`],
        ["3. Cluster alert?", `${c.alerts_sent} WhatsApp alerts`],
        ["4. Retailer replies", `${c.retailers} shops · ${c.orders} orders`],
        ["5. Routed to agent", `${c.waiting_chats} waiting · ${c.agents} agents`],
      ];
      pipeEl.innerHTML = pipeData
        .map(([t, s]) => `<li class="pipe-step"><strong>${escapeHtml(t)}</strong><span>${escapeHtml(s)}</span></li>`)
        .join("");
    }

    const mGrid = document.getElementById("m1m6Grid");
    if (mGrid) {
      const c = health.counts;
      const modules = [
        { code: "M1", title: "Hourly Price Feed", stat: `${c.price_runs} runs`, sub: `${c.products} SKUs · ${c.locations} districts`, target: "panelAlertRuns" },
        { code: "M2", title: "Price Clustering", stat: `${c.clusters} clusters`, sub: `${health.cluster_band_pct}% SKU band`, target: "clusterGrid" },
        { code: "M3", title: "Auto Cluster Update", stat: `${c.change_logs} logs`, sub: "Range & moves logged", target: "panelChangeLog" },
        { code: "M4", title: "WhatsApp Chat", stat: `${c.orders} orders`, sub: `${c.messages} msgs logged`, screen: "chat" },
        { code: "M5", title: "Price Alerts", stat: `${c.alerts_sent} sent`, sub: `>=${health.alert_threshold_pct}% move, 1x/change`, target: "panelAlertRuns" },
        { code: "M6", title: "Agent Handover", stat: `${c.waiting_chats} waiting`, sub: `${c.agents} active agents`, screen: "agent" },
      ];
      mGrid.innerHTML = modules
        .map(
          (m) => `
          <button type="button" class="m-card" data-screen="${escapeHtml(m.screen || "")}" data-target="${escapeHtml(m.target || "")}">
            <div class="m-card-head">
              <span>${escapeHtml(m.code)} · ${escapeHtml(m.title)}</span>
            </div>
            <div class="m-card-body"><strong>${escapeHtml(m.stat)}</strong> · ${escapeHtml(m.sub)}</div>
          </button>
        `
        )
        .join("");
      mGrid.querySelectorAll(".m-card").forEach((btn) => {
        btn.addEventListener("click", () => {
          if (btn.dataset.screen) {
            switchScreen(btn.dataset.screen);
          } else if (btn.dataset.target) {
            const el = document.getElementById(btn.dataset.target);
            if (el) {
              if (el.tagName === "DETAILS") el.setAttribute("open", "");
              el.scrollIntoView({ behavior: "smooth", block: "start" });
            }
          }
        });
      });
    }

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
    grid.innerHTML = C.EmptyState(
      "No clusters match these filters.",
      "Clear filters or trigger a price update.",
      `<button type="button" class="btn btn-sm btn-outline" id="btnClearClusterFilters">Clear filters</button>`
    );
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

  grid.innerHTML = clusters.map((c) => C.ClusterCard(c, { showMembers: true })).join("");
}

function renderLogs(runsData) {
  const changeEl = document.getElementById("changeLogList");
  const changes = runsData.change_logs || [];
  const changeCountEl = document.getElementById("changeLogCount");
  if (changeCountEl) changeCountEl.textContent = `${changes.length} recent changes`;

  changeEl.innerHTML = changes.length
    ? changes
        .map((ch) =>
          C.LogItem(
            `<span class="change-badge change-${escapeHtml(ch.change_type)}">${escapeHtml(ch.change_type)}</span>`,
            `Run #${ch.run_id}`,
            `· ${ch.details}`,
            ch.created_at
          )
        )
        .join("")
    : C.EmptyState("No cluster changes logged yet.");

  const alertEl = document.getElementById("alertLogList");
  const alerts = runsData.alert_logs || [];
  const alertCountEl = document.getElementById("alertLogCount");
  if (alertCountEl) alertCountEl.textContent = `${alerts.length} alerts sent`;

  alertEl.innerHTML = alerts.length
    ? alerts
        .map((al) =>
          C.LogItem(
            `<span class="pill">${escapeHtml(al.district)}</span>`,
            al.shop_name,
            `· ${al.sku_name}: ${formatInr(al.old_price)} -> ${formatInr(al.new_price)} (${al.pct_change > 0 ? "+" : ""}${al.pct_change}%)`,
            al.sent_at,
            al.retailer_phone || ""
          )
        )
        .join("")
    : C.EmptyState(
        "No price alerts triggered yet.",
        'Click "Run price update" to simulate an hourly update.'
      );

  alertEl.querySelectorAll(".log-item.clickable").forEach((el) => {
    const openChat = async () => {
      const phone = el.dataset.alertPhone;
      if (!phone) return;
      switchScreen("chat");
      await selectRetailer(phone);
      showToast("Opened alerted retailer chat in WhatsApp.", "info");
    };
    el.addEventListener("click", openChat);
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        openChat();
      }
    });
  });

  const runsEl = document.getElementById("priceRunsList");
  const runs = runsData.runs || [];
  runsEl.innerHTML = runs.length
    ? runs
        .map((r) =>
          C.LogItem(
            `<span class="pill">${escapeHtml(r.source)}</span>`,
            `Run #${r.id}`,
            `· ${r.rows_in} prices in, ${r.rows_changed} changed (${r.run_key})`,
            r.finished_at || r.started_at
          )
        )
        .join("")
    : C.EmptyState("No price runs recorded.");
}

async function triggerPriceRun() {
  const btn = document.getElementById("btnTriggerRun");
  btn.disabled = true;
  setBanner("clustersStateBanner", "loading", "Running price feed, re-clustering & sending alerts...");
  try {
    const res = await apiJson("/api/price-runs/trigger", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ shock_skus: 4 }),
    });
    const run = res.run || {};
    const cl = res.clustering || {};
    const alerts = res.alerts || [];
    const alertCount = alerts.length;
    if (alertCount > 0) {
      state.lastAlertedPhone = alerts[0].retailer_phone;
      state.lastAlertedShop = alerts[0].shop_name;
    }
    await loadClustersAndFeed();
    const summaryMsg = `Run #${run.run_id}: ${run.rows_changed} prices changed, ${cl.changes_count || 0} cluster updates, ${alertCount} alerts sent.`;
    setBanner("clustersStateBanner", "success", summaryMsg);
    showToast(summaryMsg, "success");
    return res;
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
  const ws = new WebSocket(wsUrl);
  state.ws = ws;

  ws.onmessage = async (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.event === "message_added") {
        if (state.selectedPhone && (msg.data.phone === state.selectedPhone || msg.data.retailer_id === state.selectedRetailerId)) {
          await loadChatTranscript(state.selectedPhone, { silent: true });
        }
        await loadRetailers({ silent: true });
        await loadAgentConsole({ silent: true });
      } else if (msg.event === "agent_queue_updated") {
        await loadAgentConsole({ silent: true });
        await loadRetailers({ silent: true });
      } else if (msg.event === "price_run_completed") {
        if (state.selectedPhone) {
          await loadChatTranscript(state.selectedPhone, { silent: true });
        }
        await loadAgentConsole({ silent: true });
        if (state.activeScreen === "clusters") {
          await loadClustersAndFeed();
        }
      }
    } catch {
      // Ignore malformed WS payloads
    }
  };

  ws.onclose = () => {
    setTimeout(connectWebSocket, 2500);
  };
}

// --- Event Wiring & Keyboard Support ---
function initApp() {
  const tabs = [...document.querySelectorAll(".tab-btn[data-screen]")];
  tabs.forEach((btn, idx) => {
    btn.addEventListener("click", () => switchScreen(btn.dataset.screen));
    btn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        const nextIdx =
          e.key === "ArrowRight" ? (idx + 1) % tabs.length : (idx - 1 + tabs.length) % tabs.length;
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
    ["demoGuideBar", "panelRetailerSelector", "panelAgentClusters", "panelChangeLog", "panelAlertRuns"].forEach((id) => {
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
    if (e.target.value) selectRetailer(e.target.value);
  });

  document.getElementById("btnStartCustomPhone").addEventListener("click", async () => {
    const raw = document.getElementById("customPhoneInput").value.trim();
    const digits = raw.replace(/\D/g, "");
    if (digits.length < 10) {
      setBanner("retailerListState", "error", "Enter a valid 10 or 12-digit phone number.");
      showToast("Enter a valid 10 or 12-digit phone number.", "error");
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

  const btnP3Retailer = document.getElementById("btnPanelRetailerPrices");
  const btnP3Owned = document.getElementById("btnPanelOwnedClusters");
  if (btnP3Retailer && btnP3Owned) {
    const setPanel3Tab = (showOwned) => {
      btnP3Retailer.classList.toggle("active", !showOwned);
      btnP3Owned.classList.toggle("active", showOwned);
      document.getElementById("panel3RetailerView").classList.toggle("hidden", showOwned);
      document.getElementById("panel3OwnedView").classList.toggle("hidden", !showOwned);
      document.getElementById("pricesContextDistrict").textContent = showOwned ? "Owned by selected agent" : "Live";
    };
    btnP3Retailer.addEventListener("click", () => setPanel3Tab(false));
    btnP3Owned.addEventListener("click", () => setPanel3Tab(true));
  }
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

  const districtFilterInput = document.getElementById("clusterDistrictFilter");
  const districtChips = [...document.querySelectorAll("#clusterDistrictChips .chip")];
  districtChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      districtFilterInput.value = chip.dataset.district;
      districtChips.forEach((ch) => ch.classList.toggle("active", ch.dataset.district === chip.dataset.district));
      loadClustersAndFeed();
    });
  });

  document.getElementById("clusterSearch").addEventListener("input", loadClustersAndFeed);
  document.getElementById("clusterAgentFilter").addEventListener("change", loadClustersAndFeed);

  // Guided Demo Steps (calls real APIs end-to-end)
  document.getElementById("btnDemoStep1").addEventListener("click", async () => {
    setDemoHint("Step 1: Running price update, re-clustering, and dispatching WhatsApp alerts...");
    const res = await triggerPriceRun();
    if (res && res.alerts && res.alerts.length > 0) {
      setDemoHint(`Step 1 done: ${res.alerts.length} alerts sent (e.g. ${res.alerts[0].shop_name}). Now click Step 2!`);
    } else {
      setDemoHint("Step 1 done: Price run completed. Click Step 1 again for a >1% alert or click Step 2.");
    }
  });

  document.getElementById("btnDemoStep2").addEventListener("click", async () => {
    let targetPhone = state.lastAlertedPhone;
    if (!targetPhone) {
      const runs = await apiJson("/api/price-runs?limit=5");
      const firstAlert = (runs.alert_logs || []).find((a) => a.retailer_phone);
      if (firstAlert) {
        targetPhone = firstAlert.retailer_phone;
        state.lastAlertedShop = firstAlert.shop_name;
      }
    }
    if (!targetPhone && state.retailers.length > 0) {
      targetPhone = state.retailers[0].phone;
    }
    if (targetPhone) {
      switchScreen("chat");
      await selectRetailer(targetPhone);
      setDemoHint(`Step 2 done: Opened ${state.lastAlertedShop || targetPhone}. Now click Step 3 to ask for an agent!`);
      showToast("Opened alerted retailer chat.", "info");
    }
  });

  document.getElementById("btnDemoStep3").addEventListener("click", async () => {
    if (!state.selectedPhone) return;
    const quickBtns = [...document.querySelectorAll("#dynamicQuickReplies .quick-reply-btn")];
    const agentBtn = quickBtns.find((b) => /agent/i.test(b.textContent));
    const msgToSend = agentBtn ? agentBtn.dataset.num : "Agent se baat karein";
    const whRes = await sendWhatsAppMessage(msgToSend);
    const routedAgent = whRes && whRes.results && whRes.results[0] && whRes.results[0].handover && whRes.results[0].handover.agent_id;
    if (state.selectedAgentId && routedAgent && state.selectedAgentId !== routedAgent) {
      state.selectedAgentId = "";
    }
    await loadAgentConsole({ silent: true });
    if (state.selectedRetailerId) {
      state.selectedHandoverRetailerId = state.selectedRetailerId;
      renderAgentQueue((state.agentConsole && state.agentConsole.queue) || []);
    }
    switchScreen("agent");
    setDemoHint("Step 3 done: Retailer handed over to the cluster's agent! Now click Step 4 to reply.");
  });

  document.getElementById("btnDemoStep4").addEventListener("click", async () => {
    await loadAgentConsole();
    const queue = (state.agentConsole && state.agentConsole.queue) || [];
    const chat =
      queue.find((q) => q.retailer_id === state.selectedRetailerId) ||
      queue.find((q) => q.retailer_id === state.selectedHandoverRetailerId) ||
      queue[0];
    if (!chat) {
      showToast("No waiting chat in queue yet. Run Step 3 first.", "error");
      return;
    }
    state.selectedHandoverRetailerId = chat.retailer_id;
    renderAgentQueue(queue);
    const topPrice = (chat.live_prices || [])[0];
    const owner = (chat.owner_name || "Ji").split(" ")[0];
    const replyText = topPrice
      ? `Namaste ${owner} ji, ${topPrice.sku_name} ka aaj ka best rate ${formatInr(topPrice.district_price)} hai. Kitne bag chahiye?`
      : `Namaste ${owner} ji, aaj ka best rate ready hai. Kitna chahiye?`;
    document.getElementById("agentReplyInput").value = replyText;
    await apiJson("/api/agent/reply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        agent_id: chat.agent_id || "AGT-1",
        retailer_id: chat.retailer_id,
        text: replyText,
        resolve_handover: false,
      }),
    });
    document.getElementById("agentReplyInput").value = "";
    await loadAgentConsole();
    await selectRetailer(chat.phone);
    switchScreen("chat");
    setDemoHint("Step 4 done: Agent reply delivered live to WhatsApp!");
    showToast("Demo flow complete: Agent reply shown in WhatsApp.", "success");
  });

  document.getElementById("btnDemoNewShop").addEventListener("click", async () => {
    const randSuffix = String(Math.floor(10000000 + Math.random() * 89999999));
    const freshPhone = `9199${randSuffix}`;
    switchScreen("chat");
    await selectRetailer(freshPhone);
    await sendWhatsAppMessage("Namaste");
    setDemoHint(`Started fresh onboarding for ${freshPhone}. Tap '1. Hindi' or '2. English'!`);
  });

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
