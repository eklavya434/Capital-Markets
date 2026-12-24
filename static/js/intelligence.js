/**
 * AI Market Intelligence Dashboard Controller
 * Connects directly to /api/intel/* backed by SQLAlchemy + Gemini + yfinance.
 * Zero mock data.
 */

const state = {
    page: 1,
    perPage: 15,
    sortBy: "overall_score",
    sortDir: "desc",
    totalPages: 1,
};

function recBadgeClass(rec) {
    return "rec-badge rec-" + (rec || "watch").toLowerCase().replace(/\s+/g, "-");
}

function sentimentClass(label) {
    const l = (label || "").toLowerCase();
    if (l.includes("positive")) return "sent-pos";
    if (l.includes("negative")) return "sent-neg";
    return "sent-neu";
}

function escapeHtml(str) {
    return String(str || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

async function loadOverview() {
    const res = await fetch("/api/intel/overview");
    const data = await res.json();

    const mktEl = document.getElementById("marketStatusBadge");
    if (mktEl) {
        mktEl.innerHTML = `<span class="blink-dot" style="background:${data.market_open_ist ? '#10b981' : '#f59e0b'}"></span> ${data.market_open_ist ? "NSE LIVE (DELAYED)" : "NSE CLOSED (EOD)"}`;
        mktEl.style.color = data.market_open_ist ? "#10b981" : "#f59e0b";
    }

    const llmEl = document.getElementById("llmStatusBadge");
    if (llmEl) {
        llmEl.textContent = data.llm_configured ? `LLM: ${data.llm_provider.toUpperCase()} READY` : "LLM: FALLBACK MODE (NO KEY)";
    }

    const nifty = data.nifty || {};
    document.getElementById("kpiNiftyVal").textContent = nifty.price !== null && nifty.price !== undefined ? nifty.price.toLocaleString("en-IN", { maximumFractionDigits: 2 }) : "N/A";
    const chgEl = document.getElementById("kpiNiftyChg");
    if (nifty.daily_change_pct !== null && nifty.daily_change_pct !== undefined) {
        const sign = nifty.daily_change_pct >= 0 ? "+" : "";
        chgEl.textContent = `${sign}${nifty.daily_change_pct.toFixed(2)}% (${nifty.data_freshness})`;
        chgEl.style.color = nifty.daily_change_pct >= 0 ? "#10b981" : "#f43f5e";
    } else {
        chgEl.textContent = nifty.data_freshness || "unavailable";
    }

    document.getElementById("kpiSentiment").textContent = data.market_sentiment || "--";
    document.getElementById("kpiFreshness").textContent = data.last_updated ? `Updated ${data.last_updated.replace("T", " ").slice(0, 16)} UTC` : "Not refreshed yet";
    document.getElementById("kpiPosCount").textContent = data.positive_stocks;
    document.getElementById("kpiNegCount").textContent = data.negative_stocks;
    document.getElementById("kpiWatchCount").textContent = data.watch_stocks;
    document.getElementById("kpiArticleCount").textContent = data.article_count;
    if (data.unverified_articles !== undefined && data.unverified_articles > 0) {
        document.getElementById("kpiArticleCount").title = `${data.unverified_articles} unverified article(s) excluded`;
    }

    // Populate sector dropdowns once
    const sectorSel = document.getElementById("sectorFilter");
    const newsSectorSel = document.getElementById("newsSectorFilter");
    if (sectorSel && sectorSel.options.length <= 1 && Array.isArray(data.sectors)) {
        data.sectors.forEach((sec) => {
            const o1 = document.createElement("option");
            o1.value = sec; o1.textContent = sec;
            sectorSel.appendChild(o1);
            const o2 = document.createElement("option");
            o2.value = sec; o2.textContent = sec;
            newsSectorSel.appendChild(o2);
        });
    }

    // Briefing
    const rep = data.latest_report;
    if (rep) {
        document.getElementById("briefingTimestamp").textContent = rep.generated_at ? rep.generated_at.replace("T", " ").slice(0, 16) + " UTC" : "LATEST";
        document.getElementById("briefingSummary").textContent = rep.executive_summary || "";
        document.getElementById("briefingOpportunities").innerHTML = (rep.opportunities || []).map(x => `<li>${escapeHtml(x)}</li>`).join("") || "<li>No strong opportunities flagged yet.</li>";
        document.getElementById("briefingRisks").innerHTML = (rep.risks || []).map(x => `<li>${escapeHtml(x)}</li>`).join("") || "<li>No elevated risks flagged yet.</li>";
        document.getElementById("sectorSummaryBar").innerHTML = (rep.sector_summary || []).map(s =>
            `<span class="ticker-badge" style="font-size:0.7rem;">${escapeHtml(s.sector)}: <strong>${s.avg_score}</strong> (${escapeHtml(s.outlook)})</span>`
        ).join("");
    }
}

async function loadStocks() {
    const params = new URLSearchParams({
        search: document.getElementById("stockSearch").value.trim(),
        sector: document.getElementById("sectorFilter").value,
        recommendation: document.getElementById("recFilter").value,
        sentiment: document.getElementById("sentFilter").value,
        sort_by: state.sortBy,
        sort_dir: state.sortDir,
        page: state.page,
        per_page: state.perPage,
    });

    const res = await fetch(`/api/intel/stocks?${params.toString()}`);
    const data = await res.json();
    state.totalPages = data.total_pages || 1;

    const tbody = document.getElementById("stocksTableBody");
    if (!data.items || data.items.length === 0) {
        tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--text-muted);">No matching Nifty 50 stocks.</td></tr>';
    } else {
        tbody.innerHTML = data.items.map((r) => {
            const priceStr = r.price !== null && r.price !== undefined
                ? `₹${r.price.toFixed(2)} <span style="font-size:0.72rem;color:${(r.daily_change_pct || 0) >= 0 ? '#10b981' : '#f43f5e'}">${r.daily_change_pct !== null ? ((r.daily_change_pct >= 0 ? "+" : "") + r.daily_change_pct.toFixed(2) + "%") : ""}</span>`
                : `<span style="color:var(--text-muted);">N/A</span>`;
            const overrideTag = r.risk_override_applied ? ' <span style="color:#f43f5e;font-size:0.65rem;" title="Material negative risk override">[RISK]</span>' : "";
            return `
                <tr>
                    <td>
                        <a href="/intelligence/${encodeURIComponent(r.nse_symbol)}" class="intel-stock-link">${escapeHtml(r.nse_symbol)}</a>
                        <div style="font-size:0.7rem;color:var(--text-muted);font-family:var(--font-body);">${escapeHtml(r.company_name)} · ${escapeHtml(r.sector)}</div>
                    </td>
                    <td>${priceStr}</td>
                    <td><span class="${sentimentClass(r.news_sentiment)}">${escapeHtml(r.news_sentiment)}</span> <span style="font-size:0.7rem;color:var(--text-muted);">(${r.news_impact_score})</span></td>
                    <td>${escapeHtml(r.fundamental_outlook)} <span style="font-size:0.7rem;color:var(--text-muted);">(${r.fundamental_score})</span></td>
                    <td>${escapeHtml(r.technical_outlook)} <span style="font-size:0.7rem;color:var(--text-muted);">(${r.technical_score})</span></td>
                    <td><span class="${recBadgeClass(r.recommendation)}">${escapeHtml(r.recommendation)}</span>${overrideTag} <span style="font-size:0.7rem;color:var(--text-muted);">${r.overall_score}</span></td>
                </tr>
            `;
        }).join("");
    }

    document.getElementById("paginationInfo").textContent = `Page ${data.page} of ${state.totalPages} (${data.total} stocks)`;
    document.getElementById("prevPageBtn").disabled = data.page <= 1;
    document.getElementById("nextPageBtn").disabled = data.page >= state.totalPages;
}

async function loadNews() {
    const params = new URLSearchParams({
        sentiment: document.getElementById("newsSentFilter").value,
        impact: document.getElementById("newsImpactFilter").value,
        sector: document.getElementById("newsSectorFilter").value,
        symbol: document.getElementById("newsSymbolFilter").value.trim().toUpperCase(),
        days: document.getElementById("newsDaysFilter").value,
        limit: 40,
    });

    const res = await fetch(`/api/intel/news?${params.toString()}`);
    const data = await res.json();
    const grid = document.getElementById("newsFeedGrid");

    if (!data.items || data.items.length === 0) {
        grid.innerHTML = '<div style="color:var(--text-muted);font-family:var(--font-mono);font-size:0.8rem;">No matching verified news articles yet. Click "Refresh News" to collect live RSS feeds.</div>';
        return;
    }

    grid.innerHTML = data.items.map((n) => `
        <article class="news-card">
            <div class="news-card-meta">
                <a href="/intelligence/${encodeURIComponent(n.nse_symbol || '')}" style="color:var(--accent);text-decoration:none;font-weight:700;">${escapeHtml(n.nse_symbol)}</a>
                <span>·</span>
                <span>${escapeHtml(n.source)}</span>
                <span>·</span>
                <span>${n.published_at ? n.published_at.slice(0, 10) : "Unknown"}</span>
                <span>·</span>
                <span class="${sentimentClass(n.sentiment)}">${escapeHtml(n.sentiment)}</span>
                <span>·</span>
                <span>${escapeHtml(n.impact_magnitude)}</span>
                ${n.is_verified === false ? '<span style="color:#f59e0b;">[UNVERIFIED]</span>' : ''}
            </div>
            <div class="news-card-title">${escapeHtml(n.headline)}</div>
            <div class="news-card-summary">${escapeHtml(n.summary)}</div>
            <div style="display:flex;justify-content:space-between;align-items:center;margin-top:auto;">
                <span style="font-family:var(--font-mono);font-size:0.65rem;color:var(--text-muted);">${escapeHtml(n.event_category)} · ${escapeHtml(n.llm_model || "")}</span>
                <a href="${escapeHtml(n.source_url)}" target="_blank" rel="noopener" style="font-family:var(--font-mono);font-size:0.7rem;color:var(--accent);text-decoration:none;">Source ↗</a>
            </div>
        </article>
    `).join("");
}

async function triggerRefresh(mode) {
    const btn = document.getElementById(mode === "full" ? "refreshFullBtn" : "refreshIntelBtn");
    const statusEl = document.getElementById("refreshStatusMsg");
    if (btn) btn.disabled = true;
    statusEl.textContent = mode === "full"
        ? "Running full refresh (news + market data for all 50 stocks + recommendations + briefing)... this can take 30-90s."
        : "Collecting & analyzing latest Nifty 50 financial news...";
    try {
        const res = await fetch("/api/intel/refresh", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mode }),
        });
        const data = await res.json();
        if (!data.ok) {
            statusEl.textContent = `Refresh failed: ${data.error}`;
        } else {
            const nr = data.result.news || data.result;
            statusEl.textContent = `Refresh complete — fetched: ${nr.raw_articles_fetched ?? nr.sources_ok ?? "--"}, new articles: ${nr.new_canonical ?? 0}, analyses: ${nr.analyses_created ?? 0}.`;
            await Promise.all([loadOverview(), loadStocks(), loadNews()]);
        }
    } catch (err) {
        statusEl.textContent = `Refresh error: ${err.message}`;
    } finally {
        if (btn) btn.disabled = false;
    }
}

async function loadHealth() {
    try {
        const res = await fetch("/api/intel/health");
        const h = await res.json();
        const db = h.database || {};
        const el = document.getElementById("pipelineHealthBar");
        if (!el) return;
        const dbLabel = db.ok ? `${db.dialect || "db"} (${db.latency_ms}ms, ${db.persistent ? "persistent" : "local"})` : "ERROR";
        el.innerHTML = [
            `<span class="ticker-badge" style="font-size:0.66rem;">DB: <strong>${escapeHtml(dbLabel)}</strong></span>`,
            `<span class="ticker-badge" style="font-size:0.66rem;">Refresh Auth: <strong>${h.auth_configured ? "ENFORCED" : "DISABLED"}</strong></span>`,
            `<span class="ticker-badge" style="font-size:0.66rem;">Gemini LLM: <strong>${h.llm_configured ? "READY" : "FALLBACK"}</strong></span>`,
            `<span class="ticker-badge" style="font-size:0.66rem;">Stale Jobs Recovered: <strong>${h.stale_jobs_recovered || 0}</strong></span>`,
        ].join("");
    } catch (_) {}
}

async function loadBacktest() {
    try {
        const res = await fetch("/api/intel/backtest");
        const b = await res.json();
        const el = document.getElementById("backtestSummary");
        if (!el) return;
        if (!b.evaluated_count) {
            el.textContent = "No historical recommendations stored yet for backtesting. Run scheduled refreshes to build a point-in-time audit trail.";
            return;
        }
        const cells = Object.entries(b.horizons || {}).map(([hz, v]) =>
            `<div class="metric-tile"><div class="metric-tile-label">${hz} Avg Return (n=${v.count || 0})</div><div class="metric-tile-value">${v.avg_net_return_pct !== undefined && v.avg_net_return_pct !== null ? v.avg_net_return_pct + "%" : "N/A"}</div><div style="font-size:0.66rem;color:var(--text-muted);">Hit: ${v.hit_rate_pct ?? "N/A"}% · Alpha: ${v.avg_excess_vs_nifty_pct ?? "N/A"}%</div></div>`
        ).join("");
        el.innerHTML = `<div class="metric-grid">${cells}</div><div style="margin-top:0.6rem;font-size:0.7rem;color:var(--text-muted);">Transitions: ${b.transition_count} · Turnover: ${b.estimated_turnover} · Tx cost assumption: ${b.tx_cost_bps} bps/leg</div>`;
    } catch (_) {}
}

document.addEventListener("DOMContentLoaded", () => {
    loadOverview();
    loadHealth();
    loadBacktest();
    loadStocks();
    loadNews();

    let searchTimer = null;
    document.getElementById("stockSearch").addEventListener("input", () => {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => { state.page = 1; loadStocks(); }, 250);
    });
    ["sectorFilter", "recFilter", "sentFilter"].forEach((id) => {
        document.getElementById(id).addEventListener("change", () => { state.page = 1; loadStocks(); });
    });

    document.querySelectorAll(".sortable-th").forEach((th) => {
        th.addEventListener("click", () => {
            const key = th.dataset.sort;
            if (state.sortBy === key) {
                state.sortDir = state.sortDir === "desc" ? "asc" : "desc";
            } else {
                state.sortBy = key;
                state.sortDir = "desc";
            }
            loadStocks();
        });
    });

    document.getElementById("prevPageBtn").addEventListener("click", () => {
        if (state.page > 1) { state.page--; loadStocks(); }
    });
    document.getElementById("nextPageBtn").addEventListener("click", () => {
        if (state.page < state.totalPages) { state.page++; loadStocks(); }
    });

    let newsTimer = null;
    document.getElementById("newsSymbolFilter").addEventListener("input", () => {
        clearTimeout(newsTimer);
        newsTimer = setTimeout(loadNews, 250);
    });
    ["newsSentFilter", "newsImpactFilter", "newsSectorFilter", "newsDaysFilter"].forEach((id) => {
        document.getElementById(id).addEventListener("change", loadNews);
    });

    document.getElementById("refreshIntelBtn").addEventListener("click", () => triggerRefresh("news"));
    document.getElementById("refreshFullBtn").addEventListener("click", () => triggerRefresh("full"));
});
