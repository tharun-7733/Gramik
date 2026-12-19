/* Gramik interactive.js: optional enhancements. Load AFTER app.js.
   Reads the DOM only; never changes app state or IDs. */
(function () {
    "use strict";
    const $ = (s, r = document) => r.querySelector(s);

    // 1. Jump-to-latest button in the chat
    const msgs = $("#waMessages");
    const shell = $(".wa-shell");
    if (msgs && shell) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "jump-latest";
        btn.setAttribute("aria-label", "Jump to latest message");
        btn.textContent = "↓";
        shell.appendChild(btn);

        const nearBottom = () => msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 80;
        const toBottom = () => msgs.scrollTo({ top: msgs.scrollHeight, behavior: "smooth" });
        const positionJumpBtn = () => {
            const offset = Math.max(12, shell.clientHeight - (msgs.offsetTop + msgs.offsetHeight) + 12);
            btn.style.bottom = `${offset}px`;
        };
        const sync = () => {
            positionJumpBtn();
            btn.classList.toggle("show", !nearBottom());
        };
        if (window.ResizeObserver) {
            new ResizeObserver(positionJumpBtn).observe(shell);
        }

        btn.addEventListener("click", toBottom);
        msgs.addEventListener("scroll", sync, { passive: true });

        // Auto-scroll on new messages only if the reader was already at the bottom
        new MutationObserver(() => {
            if (nearBottom() || msgs.lastElementChild?.classList.contains("inbound")) toBottom();
            else sync();
        }).observe(msgs, { childList: true });
    }

    // 2. Pulse the queue badge and conversation chip when they change
    function pulseOnChange(el, cls) {
        if (!el) return;
        new MutationObserver(() => {
            el.classList.remove(cls);
            void el.offsetWidth;
            el.classList.add(cls);
        }).observe(el, { childList: true, characterData: true, subtree: true });
    }
    pulseOnChange($("#queueBadge"), "pulse");
    pulseOnChange($("#waConvState"), "changed");

    // 3. Flash KPI numbers when they update
    const stats = $("#agentStatsRow");
    const healthStats = $("#healthSummaryRow");
    [stats, healthStats].forEach((row) => {
        if (!row) return;
        new MutationObserver(() => {
            row.querySelectorAll(".stat-value").forEach((v) => {
                if (v.dataset.last !== v.textContent) {
                    if (v.dataset.last !== undefined) {
                        v.classList.remove("flash");
                        void v.offsetWidth;
                        v.classList.add("flash");
                    }
                    v.dataset.last = v.textContent;
                }
            });
        }).observe(row, { childList: true, subtree: true });
    });

    // 4. Toasts animate out before removal (works with the existing close button)
    const toasts = $("#toastContainer");
    if (toasts) {
        toasts.addEventListener(
            "click",
            (e) => {
                const close = e.target.closest(".toast-close");
                if (!close) return;
                const toast = close.closest(".toast");
                if (toast) toast.classList.add("leaving");
            },
            true
        );
    }

    // 5. Tab button references (ArrowRight/ArrowLeft handled in app.js)
    const tabs = Array.from(document.querySelectorAll(".tabs .tab-btn"));

    // 6. Scroll to top when switching screens on mobile
    tabs.forEach((t) =>
        t.addEventListener("click", () => {
            if (window.matchMedia("(max-width: 759px)").matches) window.scrollTo({ top: 0, behavior: "smooth" });
        })
    );

    // 7. Keep the input visible when the mobile keyboard opens
    const input = $("#waInput");
    if (input) {
        input.addEventListener("focus", () => {
            setTimeout(() => input.scrollIntoView({ block: "center", behavior: "smooth" }), 250);
        });
    }
})();