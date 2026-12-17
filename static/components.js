/* Reusable, build-free UI components for Gramik WhatsApp Price Clusters */

window.GramikComponents = (() => {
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

  function formatWaitDuration(waitingSince, fallbackSeconds) {
    let secs = Number(fallbackSeconds || 0);
    if (waitingSince) {
      const dt = new Date(waitingSince);
      if (!Number.isNaN(dt.getTime())) {
        secs = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 1000));
      }
    }
    if (secs < 60) return "Wait <1m";
    const mins = Math.floor(secs / 60);
    if (mins < 60) return `Wait ${mins}m`;
    const hrs = Math.floor(mins / 60);
    return `Wait ${hrs}h ${mins % 60}m`;
  }

  function EmptyState(title, subtitle = "", actionHtml = "") {
    return `
      <div class="empty-state">
        <p>${escapeHtml(title)}</p>
        ${subtitle ? `<small>${escapeHtml(subtitle)}</small>` : ""}
        ${actionHtml ? `<div class="empty-actions">${actionHtml}</div>` : ""}
      </div>
    `;
  }

  function StatCard(label, value) {
    return `
      <div class="stat-box">
        <span class="stat-label">${escapeHtml(label)}</span>
        <strong class="stat-value">${escapeHtml(value)}</strong>
      </div>
    `;
  }

  function PriceDirectionBadge(trend) {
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

  function Sparkline(trend) {
    if (!trend || trend.length < 2) {
      return `<span class="muted">No 24h history</span>`;
    }
    const vals = trend.map((t) => Number(t.avg_price));
    const min = Math.min(...vals);
    const max = Math.max(...vals);
    const span = max - min || 1;
    const w = 104;
    const h = 26;
    const pts = vals
      .map((v, idx) => {
        const x = ((idx / (vals.length - 1)) * (w - 4) + 2).toFixed(1);
        const y = (h - 4 - ((v - min) / span) * (h - 8)).toFixed(1);
        return `${x},${y}`;
      })
      .join(" ");

    const first = vals[0];
    const last = vals[vals.length - 1];
    const stroke = last > first ? "#a61b1b" : last < first ? "#156233" : "#465349";
    const pct = first > 0 ? (((last - first) / first) * 100).toFixed(1) : "0.0";
    const sign = Number(pct) > 0 ? "+" : "";

    return `
      <div class="sparkline-wrap">
        <span class="sparkline-label">24h ${sign}${pct}%</span>
        <svg class="sparkline-svg" viewBox="0 0 ${w} ${h}" aria-label="24 hour price trend">
          <polyline fill="none" stroke="${stroke}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points="${pts}" />
        </svg>
      </div>
    `;
  }

  function ChatBubble(m) {
    const cls =
      m.direction === "inbound"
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
        <div class="bubble-text">${escapeHtml(String(m.body || "").trim())}</div>
        <div class="bubble-meta">
          <span>${escapeHtml(senderLabel)}</span>
          <span>${escapeHtml(formatShortTime(m.timestamp))}</span>
        </div>
      </div>
    `;
  }

  function RetailerRow(r, isActive) {
    const active = isActive ? "active" : "";
    const badge =
      r.conversation_state === "human_handover"
        ? `<span class="pill handover">Waiting</span>`
        : `<span class="pill">${escapeHtml(r.district || "New")}</span>`;
    const title = r.shop_name || `New (${r.phone})`;
    const sub = r.last_message || `${r.phone} · ${r.cluster_count} clusters`;
    return `
      <button type="button" class="retailer-item ${active}" data-phone="${escapeHtml(r.phone)}">
        <div class="item-top">
          <span class="item-title">${escapeHtml(title)}</span>
          ${badge}
        </div>
        <div class="item-sub">${escapeHtml(sub)}</div>
      </button>
    `;
  }

  function QueueRow(q, isActive) {
    const active = isActive ? "active" : "";
    const lastMsg = (q.messages || []).slice(-1)[0];
    const unread = Number(q.unread_count || 0);
    const unreadHtml =
      unread > 0
        ? `<span class="unread-badge">${unread} unread</span>`
        : `<span class="wait-badge">Replied</span>`;
    const waitLabel = formatWaitDuration(q.waiting_since, q.wait_seconds);

    return `
      <button type="button" class="queue-item ${active}" data-ret-id="${escapeHtml(q.retailer_id)}">
        <div class="item-top">
          <span class="item-title">${escapeHtml(q.shop_name || q.phone)}</span>
          <span class="pill handover">${escapeHtml(q.agent_name || "Unassigned")}</span>
        </div>
        <div class="item-sub">
          ${escapeHtml(q.district || "UP")} · ${escapeHtml(lastMsg ? lastMsg.body : "Waiting for reply")}
        </div>
        <div class="queue-badges">
          ${unreadHtml}
          <span class="wait-badge">${escapeHtml(waitLabel)}</span>
        </div>
      </button>
    `;
  }

  function LivePriceRow(p) {
    return `
      <div class="mini-price-row">
        <div class="cluster-top">
          <strong>${escapeHtml(p.sku_name)}: ${escapeHtml(formatInr(p.district_price))}/${escapeHtml(p.unit)}</strong>
          ${PriceDirectionBadge(p.trend)}
        </div>
        <div class="muted">${escapeHtml(p.label)}</div>
        <div class="mini-price-meta">
          <span>Min ${escapeHtml(formatInr(p.min_price))}</span>
          <span>Avg ${escapeHtml(formatInr(p.avg_price))}</span>
          <span>Max ${escapeHtml(formatInr(p.max_price))}</span>
        </div>
        ${Sparkline(p.trend)}
      </div>
    `;
  }

  function ClusterCard(c, { showMembers = true } = {}) {
    const membersHtml =
      showMembers && c.members && c.members.length
        ? `<div class="cluster-members">${c.members
            .map(
              (m) =>
                `<span class="member-tag">${escapeHtml(m.district)}: <strong>${escapeHtml(formatInr(m.price))}</strong></span>`
            )
            .join("")}</div>`
        : "";

    const metaRow = showMembers
      ? `<span>Avg <strong>${escapeHtml(formatInr(c.avg_price))}</strong></span>
         <span>${escapeHtml(c.agent_name)}</span>
         <span>${c.retailer_count} shops</span>`
      : `<span>Min <strong>${escapeHtml(formatInr(c.min_price))}</strong></span>
         <span>Avg <strong>${escapeHtml(formatInr(c.avg_price))}</strong></span>
         <span>Max <strong>${escapeHtml(formatInr(c.max_price))}</strong></span>`;

    return `
      <article class="cluster-card">
        <div class="cluster-top">
          <span class="cluster-title">${escapeHtml(c.label)}</span>
          <span class="pill">${escapeHtml(showMembers ? c.id : c.agent_name)}</span>
        </div>
        <div class="cluster-meta">${metaRow}</div>
        ${membersHtml}
        <div class="cluster-footer">
          ${PriceDirectionBadge(c.trend)}
          ${Sparkline(c.trend)}
        </div>
      </article>
    `;
  }

  function LogItem(badgeHtml, headline, detail, timestamp, clickPhone = "") {
    const cls = clickPhone ? "log-item clickable" : "log-item";
    const attr = clickPhone
      ? ` data-alert-phone="${escapeHtml(clickPhone)}" role="button" tabindex="0"`
      : "";
    const hint = clickPhone ? ` <span class="muted">· Open chat →</span>` : "";
    return `
      <div class="${cls}"${attr}>
        <div class="log-head">
          ${badgeHtml}
          <span class="muted">${escapeHtml(formatShortTime(timestamp))}</span>
        </div>
        <div class="log-body"><strong>${escapeHtml(headline)}</strong> ${escapeHtml(detail)}${hint}</div>
      </div>
    `;
  }

  return {
    escapeHtml,
    formatInr,
    formatShortTime,
    formatWaitDuration,
    EmptyState,
    StatCard,
    PriceDirectionBadge,
    Sparkline,
    ChatBubble,
    RetailerRow,
    QueueRow,
    LivePriceRow,
    ClusterCard,
    LogItem,
  };
})();
