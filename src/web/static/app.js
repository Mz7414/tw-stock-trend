async function loadScreener() { return; }
async function loadMonthlyPool() { return; }
/* TW-4D-Momentum-Tracker 前端控制邏輯 */

const state = {
  activeTab: "dashboard",
  dashboard: null,
  hunter: null,
  fedRate: null,
  fedMeetingIdx: 0,
  portfolio: null,
  screener: null,
  monthlyPool: null,
  editingTicker: null,
  pollTimer: null,
  activeTaskId: null,
  taiexChart: null,
  stockChart: null,
  sqmData: null,
  sqmPriceRevChart: null,
  backtest: null,
  btChart: null,
  btResizeObs: null,
  btScaleMode: "auto",   // auto | log | linear
  btChartStyle: "line",  // line | candle
  btTableFilter: "all",
};

const TAB_TITLES = {
  dashboard: ["大盤趨勢", "加權位階燈號、聯準會利率、類股資金流向與題材共振"],
  hunter: ["趨勢嗅探", "冷門甦醒族群共振 × 美股領先對標 × Gemini 聯網查證 × PTT 生命週期溫度計"],
  portfolio: ["持股監控", "趨勢嗅探兩日確認防洗盤出場與五大高檔紅燈"],
  sentiment: ["新聞與論壇", "鉅亨網新聞、MOPS 重大訊息與 PTT 股板熱議"],
  reports: ["歷史報告", "直接瀏覽所有趨勢嗅探與盤後監控 Markdown 報告"],
  guide: ["策略說明", "趨勢嗅探五關檢定、兩日確認出場、名詞解釋與圖表說明"],
  settings: ["設定", "自由切換 AI 後端與模型、紅燈手動旗標與題材族群表"],
};

// ==================== 工具函數 ====================

async function apiFetch(url, options = {}) {
  const resp = await fetch(url, {
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || `HTTP ${resp.status}`);
  }
  return data;
}

function nowTimeStr() {
  const d = new Date();
  return [d.getHours(), d.getMinutes(), d.getSeconds()]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
}

function flashTabRefreshed(tabId) {
  const panel = document.getElementById(`tab-${tabId || state.activeTab}`);
  if (!panel) return;
  panel.classList.remove("just-refreshed");
  void panel.offsetWidth;
  panel.classList.add("just-refreshed");
  setTimeout(() => panel.classList.remove("just-refreshed"), 950);
}

function selectScreenerSubTab(sub) {
  const btns = document.querySelectorAll("#screenerSubTabs .seg-btn");
  if (!btns.length) return;
  btns.forEach((b) => b.classList.toggle("active", b.dataset.sub === sub));
  ["trackA", "trackB", "earlyRadar", "watchlist", "forbidden", "monthlyPool"].forEach((k) => {
    const el = document.getElementById(`sc-${k}`);
    if (el) el.hidden = k !== sub;
  });
}

function toast(msg, isError = false) {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${isError ? "error" : ""}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtNum(v, digits = 2) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "N/A";
  return Number(v).toLocaleString("zh-TW", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function fmtSigned(v, suffix = "") {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "N/A";
  const n = Number(v);
  return `${n >= 0 ? "+" : ""}${n.toFixed(2)}${suffix}`;
}

function twColorClass(v) {
  if (v === null || v === undefined) return "";
  return Number(v) > 0 ? "up" : Number(v) < 0 ? "down" : "";
}

function fmtPttPush(push, prefix = "推:") {
  const n = Number(push ?? 0);
  if (Number.isNaN(n)) return `${prefix}${push ?? 0}`;
  if (n >= 100) return "爆";
  if (n <= -100) return "XX";
  if (n < 0) return `X${Math.max(1, Math.floor(Math.abs(n) / 10))}`;
  return `${prefix}${n}`;
}

function stockClickBtn(ticker, name = "") {
  const tk = esc(ticker || "");
  const nm = esc(name || "");
  return `<button type="button" class="stock-click-btn" onclick="openStockQuickModal('${tk}')" title="點擊開啟 ${tk} ${nm} K 線與全詳細資訊"><span class="sc-code">${tk}</span>${nm ? `<span class="sc-name">${nm}</span>` : ""}</button>`;
}

// ==================== 分頁切換 ====================

function switchTab(tab) {
  state.activeTab = tab;
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tab}`);
  });
  const [title, sub] = TAB_TITLES[tab] || ["TW-4D Tracker", ""];
  document.getElementById("pageTitle").textContent = title;
  document.getElementById("pageSubtitle").textContent = sub;

  if (tab === "dashboard") loadDashboard();
  else if (tab === "hunter") loadHunter(false);
  else if (tab === "portfolio") { loadPortfolio(); loadJournal(); }
  else if (false) { loadMonthlyPool(); loadScreener(); loadWatchlist(); }
  else if (tab === "sentiment") loadSentiment();
  else if (tab === "reports") loadReportsList();
  else if (false) {
    if (state.backtest) setTimeout(() => rerenderBacktestChart(), 60);
  }
  else if (tab === "guide") renderGlossary();
  else if (tab === "settings") { loadSettings(); loadThemes(); }
}

// ==================== 1. 盤勢戰情室 ====================

async function loadDashboard() {
  try {
    const data = await apiFetch("/api/dashboard");
    state.dashboard = data;

    const r = data.market_regime;
    document.getElementById("dashTaiexClose").textContent = fmtNum(r.close);
    const chgEl = document.getElementById("dashTaiexChange");
    chgEl.textContent = `${fmtSigned(r.change)} (${fmtSigned(r.change_pct, "%")})｜${r.trade_date}`;
    chgEl.className = `kpi-meta mono ${twColorClass(r.change)}`;

    document.getElementById("dashRegimeLabel").textContent = r.light_label;
    document.getElementById("dashRegimeAdvice").textContent = r.action_advice;
    const beacon = document.getElementById("regimeBeacon");
    beacon.className = `pulse-beacon ${
      r.light_code === "GREEN" ? "green" : r.light_code === "YELLOW" ? "yellow" : r.light_code === "RED" ? "red" : ""
    }`;

    document.getElementById("dashMa60").innerHTML = `${fmtNum(r.ma60)} <span class="${twColorClass(r.bias_ma60_pct)}">(${fmtSigned(r.bias_ma60_pct, "%")})</span>`;
    document.getElementById("dashMa120").innerHTML = `${fmtNum(r.ma120)} <span class="${twColorClass(r.bias_ma120_pct)}">(${fmtSigned(r.bias_ma120_pct, "%")})</span>`;
    document.getElementById("dashMa20").textContent = fmtNum(r.ma20);

    const ps = data.portfolio_summary;
    document.getElementById("dashPosTotal").textContent = `${ps.total_positions} 檔`;
    document.getElementById("dashPosAlerts").innerHTML = `觸發警示：<strong class="${ps.alert_count > 0 ? "up" : ""}">${ps.alert_count} 項</strong>`;
    document.getElementById("dashPosRed").textContent = `高檔紅燈持股：${ps.red_light_positions} 檔`;

    const badge = document.getElementById("navAlertBadge");
    if (ps.alert_count > 0) {
      badge.textContent = ps.alert_count;
      badge.hidden = false;
    } else {
      badge.hidden = true;
    }

    const db = data.db_status;
    document.getElementById("dashDbStocks").textContent = `${(db.counts.stocks || 0).toLocaleString()} 檔`;
    document.getElementById("dashDbTdcc").textContent = `${(db.counts.tdcc_holdings || 0).toLocaleString()} 筆`;
    document.getElementById("dashDbNews").textContent = `${((db.counts.news_articles || 0) + (db.counts.material_news || 0)).toLocaleString()} 筆`;

    document.getElementById("sbPriceDate").textContent = db.latest_price_date || "-";
    document.getElementById("sbTdccDate").textContent = db.latest_tdcc_date || "-";
    document.getElementById("sbRevYm").textContent = db.latest_rev_ym || "-";
    document.getElementById("sbAiChip").textContent = data.ai_status.label;

    // 同步頂部快捷 AI 選擇器預設值（首次）
    const pSel = document.getElementById("quickAiProvider");
    if (!pSel.dataset.inited) {
      pSel.value = data.ai_status.provider || "none";
      document.getElementById("quickAiModel").value = data.ai_status.model || "";
      pSel.dataset.inited = "1";
    }

    renderSectorBars("twseSectorBars", data.top_sectors?.TWSE || []);
    renderSectorBars("tpexSectorBars", data.top_sectors?.TPEX || []);
    renderResonantThemes("dashResonantList", data.resonant_themes || []);
    renderDashRedLeaders(r, data.red_light_leaders || []);
    renderTaiexChart(data.taiex_series || []);
    loadFedRate(false);
  } catch (err) {
    toast(`載入盤勢總覽失敗：${err.message}`, true);
  }
}

function renderDashRedLeaders(regime, list) {
  const panel = document.getElementById("dashRedLeadersPanel");
  const body = document.getElementById("dashRedLeadersBody");
  if (!panel || !body) return;
  const showPanel = (regime?.light_code === "RED" || regime?.light_code === "YELLOW") && list.length > 0;
  panel.hidden = !showPanel;
  if (!showPanel) return;
  body.innerHTML = `
    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr>
            <th>標的</th>
            <th>主線 / 產業</th>
            <th class="num">現價</th>
            <th class="num">RS60</th>
            <th class="num">距年線 / 起漲區</th>
            <th class="num">20日均額</th>
            <th class="num">20日法人(張)</th>
            <th>營收拐點</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          ${list
            .slice(0, 8)
            .map(
              (s) => `
            <tr>
              <td>${stockClickBtn(s.ticker, s.name)}</td>
              <td>${(s.themes || []).map((t) => `<span class="badge cyan">${esc(t)}</span>`).join(" ") || `<span class="badge">${esc(s.sector || "-")}</span>`}</td>
              <td class="num mono">${fmtNum(s.close)} <span class="${twColorClass(s.change_pct)}">(${fmtSigned(s.change_pct, "%")})</span></td>
              <td class="num mono up"><strong>${fmtSigned(s.rs60_pct, "%")}</strong></td>
              <td class="num mono">+${fmtNum(s.dist_anchor_pct, 1)}% <span class="badge ${s.is_golden_zone ? "up" : "warn"}" style="margin-left:4px;">${esc(s.chase_zone_label || "")}</span></td>
              <td class="num mono">${fmtNum(s.val20_yi, 1)}億</td>
              <td class="num mono up">+${Number(s.ft_20d_lots || 0).toLocaleString()}</td>
              <td>${esc(s.rev_tag || "-")}</td>
              <td>
                <div style="display:flex;gap:4px;">
                  <button class="uiverse-btn-mini" onclick="jumpBacktestFromHunter('${esc(s.ticker)}')">◷ 回測</button>
                  <button class="uiverse-btn-mini" onclick="quickAddWatchlist('${esc(s.ticker)}', ${s.close}, '紅燈抗跌備戰')">⭐</button>
                </div>
              </td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>`;
}

async function loadFedRate(force = false) {
  const body = document.getElementById("fedRateBody");
  if (!body) return;
  if (state.fedRate && !force) {
    renderFedRatePanel(state.fedRate);
    return;
  }
  if (force) {
    body.innerHTML = `<div class="empty-state">正在重新向 NY Fed、Fed 官網與 CME 期貨同步最新利率...</div>`;
  }
  try {
    const data = await apiFetch(`/api/fed-rate?force=${force ? "true" : "false"}`);
    state.fedRate = data;
    state.fedMeetingIdx = 0;
    renderFedRatePanel(data);
    if (force && data.ok) toast("✅ 已更新聯準會最新利率與期貨升／降息機率");
  } catch (err) {
    body.innerHTML = `<div class="empty-state">暫時無法取得聯準會利率資料：${esc(err.message)}</div>`;
  }
}

function selectFedMeeting(idx) {
  state.fedMeetingIdx = idx;
  if (state.fedRate) renderFedRatePanel(state.fedRate);
}

function renderFedRatePanel(data) {
  const body = document.getElementById("fedRateBody");
  const metaEl = document.getElementById("fedSourceMeta");
  if (!body) return;

  if (!data || !data.ok) {
    body.innerHTML = `<div class="empty-state">聯準會利率暫時無法載入（${esc(data?.error || "N/A")}），可點右上角「Investing.com 對照 ↗」檢視。</div>`;
    return;
  }

  if (metaEl) {
    const cacheTag = data.from_cache ? "（本地快取）" : "（即時同步）";
    metaEl.textContent = `${data.sources}｜更新：${data.fetched_at} ${cacheTag}`;
  }

  const cur = data.current || {};
  const last = data.last_decision || {};
  const lastBps = Number(last.delta_bps || 0);
  const lastBadgeClass = lastBps > 0 ? "up" : lastBps < 0 ? "down" : "cyan";

  const histRows = (data.recent_changes || [])
    .slice(0, 4)
    .map((h) => {
      const cls = Number(h.delta_bps || 0) > 0 ? "up" : Number(h.delta_bps || 0) < 0 ? "down" : "cyan";
      return `
        <div class="fed-history-row">
          <span class="mono muted">${esc(h.effective_date)}</span>
          <span class="mono">${esc(h.prev_range_label)} → <strong>${esc(h.range_label)}</strong></span>
          <span class="badge ${cls}">${esc(h.action_label)}</span>
        </div>`;
    })
    .join("");

  const upcoming = data.upcoming_meetings || [];
  const activeIdx = Math.min(state.fedMeetingIdx || 0, Math.max(0, upcoming.length - 1));
  const activeMtg = upcoming[activeIdx];

  const tabsHtml = upcoming
    .map((m, i) => {
      const sepTag = m.has_sep ? " ⭐點陣圖" : "";
      return `
        <button class="fed-mtg-tab ${i === activeIdx ? "active" : ""}" onclick="selectFedMeeting(${i})">
          <span class="mono">${esc(m.decision_date)}</span>（${m.days_until}天後${sepTag}）
        </button>`;
    })
    .join("");

  let probHtml = `<div class="empty-state">尚無下次 FOMC 會議期貨報價資料（N/A）。</div>`;
  if (activeMtg) {
    const probs = activeMtg.probabilities || [];
    if (probs.length) {
      probHtml = `
        <div class="muted" style="font-size:0.78rem;">
          決議日：<strong class="mono">${esc(activeMtg.decision_date)}</strong>（剩 ${activeMtg.days_until} 天${activeMtg.has_sep ? "｜含經濟預測與點陣圖" : ""}）｜
          期貨隱含會後利率：<strong class="mono">${activeMtg.implied_after_rate}%</strong>｜合約：<span class="mono">${esc(activeMtg.contract_used)}</span>
        </div>
        <div class="sector-bars" style="margin-top:4px;">
          ${probs
            .map((p) => {
              const kind = p.delta_bps > 0 ? "hike" : p.delta_bps < 0 ? "cut" : "hold";
              const bCls = p.delta_bps > 0 ? "up" : p.delta_bps < 0 ? "down" : "cyan";
              return `
                <div class="sector-row">
                  <div class="sector-row-top">
                    <span><strong class="mono">${esc(p.range_label)}</strong> <span class="badge ${bCls}" style="margin-left:6px;">相較現行：${esc(p.action_label)}</span></span>
                    <span class="mono"><strong>${Number(p.probability_pct).toFixed(1)}%</strong></span>
                  </div>
                  <div class="sector-bar-track">
                    <div class="fed-prob-bar-fill ${kind}" style="width:${Math.min(100, Number(p.probability_pct)).toFixed(1)}%"></div>
                  </div>
                </div>`;
            })
            .join("")}
        </div>
        <div class="muted" style="font-size:0.74rem;">計算說明：${esc(activeMtg.method_note)}（1 碼 = 25 bp；與 CME FedWatch / Investing.com 採相同 ZQ 期貨定價原理）</div>
      `;
    } else {
      probHtml = `<div class="empty-state">此場會議（${esc(activeMtg.decision_date)}）期貨報價暫缺：${esc(activeMtg.method_note)}</div>`;
    }
  }

  body.innerHTML = `
    <div class="fed-summary-card">
      <div class="kpi-head">
        <span class="kpi-label">現行聯邦基金目標利率區間</span>
        <span class="muted mono">生效日 ${esc(cur.effective_date || "-")}</span>
      </div>
      <div class="fed-rate-hero">
        <div class="fed-rate-big mono">${esc(cur.range_label || "N/A")}</div>
        <div class="muted mono">有效利率 EFFR：<strong>${cur.effr != null ? cur.effr.toFixed(2) + "%" : "N/A"}</strong></div>
      </div>

      <div class="fed-last-box">
        <div class="kpi-head">
          <span style="font-size:0.8rem;color:var(--text-muted);">相較前一次實際決議</span>
          <span class="badge ${lastBadgeClass}">${esc(last.action_label || "N/A")}</span>
        </div>
        <div style="font-size:0.81rem;">${esc(last.note || "")}</div>
      </div>

      <div>
        <div class="muted" style="font-size:0.76rem;margin-bottom:4px;">近期聯準會調息軌跡</div>
        <div class="fed-history-list">${histRows || `<div class="muted">無近期調整紀錄</div>`}</div>
      </div>
    </div>

    <div class="fed-forecast-box">
      <div class="kpi-head">
        <span class="kpi-label">下次 FOMC 會議市場預期機率（期貨定價）</span>
      </div>
      <div class="fed-meeting-tabs">${tabsHtml}</div>
      ${probHtml}
    </div>
  `;
}

function renderSectorBars(elId, rows) {
  const el = document.getElementById(elId);
  if (!rows.length) {
    el.innerHTML = `<div class="empty-state">尚無類股比重資料，請先點「同步全市場」。</div>`;
    return;
  }
  const maxVal = Math.max(...rows.map((r) => Number(r.turnover_ratio_pct || 0)), 1);
  el.innerHTML = rows
    .map((r) => {
      const pct = Number(r.turnover_ratio_pct || 0);
      const width = Math.min(100, (pct / Math.max(maxVal, 45)) * 100);
      const delta = r.trend_delta_pct !== null && r.trend_delta_pct !== undefined
        ? `<span class="mono ${twColorClass(r.trend_delta_pct)}">(${fmtSigned(r.trend_delta_pct, "%")})</span>`
        : `<span class="muted">累積中</span>`;
      const warn = r.overheat ? `<span class="badge up">🔥 過熱</span>` : "";
      return `
        <div class="sector-row">
          <div class="sector-row-top">
            <span><strong>#${r.rank}</strong> ${esc(r.sector_name)} ${warn}</span>
            <span class="mono">${pct.toFixed(2)}% ${delta}</span>
          </div>
          <div class="sector-bar-track">
            <div class="sector-bar-fill ${r.overheat ? "overheat" : ""}" style="width:${width.toFixed(1)}%"></div>
          </div>
        </div>`;
    })
    .join("");
}

function renderResonantThemes(elId, themes) {
  const el = document.getElementById(elId);
  if (!themes.length) {
    el.innerHTML = `<div class="empty-state">今日無題材族群觸發共振（>= 3 檔漲 >= 5% 且 >= 15%）。</div>`;
    return;
  }
  el.innerHTML = themes
    .map(
      (t) => `
      <div class="theme-item">
        <div class="kpi-head" style="margin-bottom:6px;">
          <strong>🔥 ${esc(t.theme_name)}</strong>
          <span class="badge up">${t.surged_count}/${t.total_members} 檔 (${t.surged_ratio_pct}%)</span>
        </div>
        <div class="muted">${esc((t.leaders || []).join("、"))}</div>
      </div>`
    )
    .join("");
}

function renderTaiexChart(series) {
  const container = document.getElementById("taiexChart");
  if (!series.length) {
    container.innerHTML = `<div class="empty-state">尚無加權指數歷史資料</div>`;
    return;
  }
  container.innerHTML = "";
  if (typeof LightweightCharts === "undefined") {
    renderSimpleCanvasChart(container, series, "TAIEX");
    return;
  }

  const chart = LightweightCharts.createChart(container, {
    width: container.clientWidth || 640,
    height: 290,
    layout: { background: { color: "transparent" }, textColor: "#94a3b8" },
    grid: {
      vertLines: { color: "rgba(148,163,184,0.07)" },
      horzLines: { color: "rgba(148,163,184,0.07)" },
    },
    rightPriceScale: { borderColor: "rgba(148,163,184,0.18)" },
    timeScale: { borderColor: "rgba(148,163,184,0.18)" },
  });

  // 台股紅漲綠跌
  const candleSeries = chart.addCandlestickSeries({
    upColor: "#ff4d6d",
    downColor: "#10b981",
    borderUpColor: "#ff4d6d",
    borderDownColor: "#10b981",
    wickUpColor: "#ff4d6d",
    wickDownColor: "#10b981",
  });
  candleSeries.setData(series.map((d) => ({ time: d.time, open: d.open, high: d.high, low: d.low, close: d.close })));

  const ma60 = chart.addLineSeries({ color: "#f59e0b", lineWidth: 2, priceLineVisible: false });
  ma60.setData(series.filter((d) => d.ma60 != null).map((d) => ({ time: d.time, value: d.ma60 })));

  const ma120 = chart.addLineSeries({ color: "#a855f7", lineWidth: 2, priceLineVisible: false });
  ma120.setData(series.filter((d) => d.ma120 != null).map((d) => ({ time: d.time, value: d.ma120 })));

  chart.timeScale().fitContent();
  state.taiexChart = chart;
}

function renderSimpleCanvasChart(container, series, label) {
  const canvas = document.createElement("canvas");
  canvas.width = container.clientWidth || 600;
  canvas.height = container.clientHeight || 280;
  container.appendChild(canvas);
  const ctx = canvas.getContext("2d");
  const closes = series.map((d) => d.close);
  const min = Math.min(...closes);
  const max = Math.max(...closes);
  const pad = 24;
  ctx.strokeStyle = "#38bdf8";
  ctx.lineWidth = 2;
  ctx.beginPath();
  closes.forEach((v, i) => {
    const x = pad + (i / Math.max(closes.length - 1, 1)) * (canvas.width - pad * 2);
    const y = canvas.height - pad - ((v - min) / Math.max(max - min, 1)) * (canvas.height - pad * 2);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
  ctx.fillStyle = "#94a3b8";
  ctx.font = "12px monospace";
  ctx.fillText(`${label} 離線簡易折線（收 ${closes[closes.length - 1]}）`, 12, 18);
}

// ==================== 2. 持股監控與紀錄 ====================

async function loadPortfolio() {
  try {
    const data = await apiFetch("/api/portfolio");
    state.portfolio = data;
    const tbody = document.getElementById("portfolioTbody");
    const list = data.monitored || [];

    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="11"><div class="empty-state">目前尚無追蹤中持股，點右上角「＋ 新增買進持股」即可開始三層出場監控。</div></td></tr>`;
      return;
    }

    const rawMap = Object.fromEntries((data.raw_positions || []).map((p) => [p.ticker, p]));

    tbody.innerHTML = list
      .map((r) => {
        const lvl = r.exit_levels || {};
        const rawPos = rawMap[r.ticker] || {};
        const dots = (r.red_lights || [])
          .map(
            (rl) =>
              `<span class="red-dot ${rl.status === true ? "on" : rl.status === false ? "ok" : ""}" title="${esc(rl.name)}：${esc(rl.detail)}"></span>`
          )
          .join("");
        const alertsHtml = (r.alerts || []).map((a) => `<div class="up" style="font-size:0.78rem;">${esc(a)}</div>`).join("");
        const remHtml = (r.reminders || []).map((m) => `<div class="warn" style="font-size:0.76rem;">${esc(m)}</div>`).join("");
        const tkUp = String(r.track || "A").toUpperCase();
        const trackBadge =
          tkUp === "H"
            ? `<span class="badge down">🎯 嗅探長波</span>`
            : tkUp === "TOP5"
              ? `<span class="badge warn">🏆 Top5換股</span>`
              : tkUp === "B"
                ? `<span class="badge">🟠 乙軌</span>`
                : `<span class="badge cyan">🔴 甲軌寬鬆</span>`;
        const trailTxt =
          tkUp === "H"
            ? `防守:<strong>${fmtNum(lvl.ratchet_stop_price)}</strong><br>週20MA:${fmtNum(lvl.ma100_weekly20)}<br>年線:${fmtNum(lvl.ma240)}`
            : tkUp === "TOP5"
              ? `前8緩衝帶<br><span class="muted">災難-20%: ${fmtNum(lvl.ratchet_stop_price)}</span>`
              : `棘輪:<strong class="warn">${fmtNum(lvl.ratchet_stop_price)}</strong><br>60MA:${fmtNum(lvl.ma60)}<br>保本:${fmtNum(lvl.breakeven_guard_price)}`;
        const detailId = `pos-detail-${r.ticker}`;

        const redItemsHtml = (r.red_lights || [])
          .map((rl) => {
            const icon = rl.status === true ? "🔴" : rl.status === null ? "⚪" : "🟢";
            return `
              <div class="red-detail-item ${rl.status === true ? "triggered" : ""}">
                <div><strong>${icon} ${rl.id}. ${esc(rl.name)}</strong></div>
                <div class="muted" style="margin-top:3px;">${esc(rl.detail)}</div>
              </div>`;
          })
          .join("");

        return `
          <tr>
            <td>
              ${stockClickBtn(r.ticker, r.name)}<br>
              <span class="muted">${esc(r.sector || "-")}</span>
            </td>
            <td>${trackBadge} <span class="badge">S${r.stage}</span></td>
            <td class="num">${fmtNum(r.avg_cost)}</td>
            <td class="num">${fmtNum(r.current_price)}</td>
            <td class="num ${twColorClass(r.unrealized_pct)}"><strong>${fmtSigned(r.unrealized_pct, "%")}</strong></td>
            <td class="num ${twColorClass(r.max_favorable_pct)}">${fmtSigned(r.max_favorable_pct, "%")}</td>
            <td class="mono" style="font-size:0.8rem;">${fmtNum(lvl.hard_stop_price)}<br><span class="muted">保命 ${fmtNum(lvl.cloud_emergency_price)}</span></td>
            <td class="mono" style="font-size:0.78rem;">${trailTxt}</td>
            <td style="cursor:pointer;" title="點擊展開五大紅燈明細" onclick="togglePortfolioDetail('${detailId}')">
              <div class="red-dots">${dots}</div>
              <div class="mono" style="font-size:0.75rem;">${r.red_light_count}/5 <span class="muted">▾</span></div>
            </td>
            <td style="max-width:260px;">
              <div style="font-size:0.79rem;">${esc(r.stage_signal)}</div>
              ${alertsHtml}
              ${remHtml}
            </td>
            <td>
              <div style="display:flex;gap:5px;flex-wrap:wrap;">
                <button class="uiverse-btn-mini" onclick="togglePortfolioDetail('${detailId}')">▾ 詳情</button>
                <button class="uiverse-btn-mini" onclick="openStockQuickModal('${esc(r.ticker)}')">📈 體檢</button>
                <button class="uiverse-btn-mini" onclick="openEditPositionModal('${esc(r.ticker)}')">編輯</button>
                <button class="uiverse-btn-mini" onclick="openCloseModal('${esc(r.ticker)}', ${r.current_price || r.avg_cost})">平倉</button>
              </div>
            </td>
          </tr>
          <tr class="portfolio-detail-row" id="${detailId}" hidden>
            <td colspan="11">
              <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px;font-size:0.82rem;">
                <div><strong>目前防守層級：</strong>${esc(r.active_layer || "-")}</div>
                <div><strong>處置狀態：</strong>${esc(r.disposal_status || "正常")}</div>
                <div><strong>進場理由：</strong>${esc(rawPos.entry_reason || "未填寫")}</div>
              </div>
              <div class="red-detail-grid">${redItemsHtml}</div>
            </td>
          </tr>`;
      })
      .join("");
  } catch (err) {
    toast(`載入持股失敗：${err.message}`, true);
  }
}

function togglePortfolioDetail(rowId) {
  const tr = document.getElementById(rowId);
  if (tr) tr.hidden = !tr.hidden;
}

async function openStockKline(ticker) {
  try {
    const data = await apiFetch(`/api/stock/${encodeURIComponent(ticker)}/kline`);
    const panel = document.getElementById("klinePanel");
    panel.hidden = false;
    document.getElementById("klineTitle").textContent = `${data.stock.ticker} ${data.stock.name || ""}（${data.stock.market || ""}｜${data.stock.industry || ""}）`;
    document.getElementById("klineSubtitle").textContent = "藍 5MA・黃 10MA・紫 20MA・橘 60MA｜虛線為持股防守價位";

    const container = document.getElementById("stockKlineChart");
    container.innerHTML = "";
    const candles = data.candles || [];

    if (!candles.length) {
      container.innerHTML = `<div class="empty-state">尚無此檔歷史 K 線快取，請先同步資料。</div>`;
    } else if (typeof LightweightCharts === "undefined") {
      renderSimpleCanvasChart(container, candles, ticker);
    } else {
      const chart = LightweightCharts.createChart(container, {
        width: container.clientWidth || 800,
        height: 360,
        layout: { background: { color: "transparent" }, textColor: "#94a3b8" },
        grid: { vertLines: { color: "rgba(148,163,184,0.07)" }, horzLines: { color: "rgba(148,163,184,0.07)" } },
      });
      const cs = chart.addCandlestickSeries({
        upColor: "#ff4d6d",
        downColor: "#10b981",
        borderUpColor: "#ff4d6d",
        borderDownColor: "#10b981",
        wickUpColor: "#ff4d6d",
        wickDownColor: "#10b981",
      });
      cs.setData(candles.map((c) => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close })));

      const addMA = (key, color) => {
        const s = chart.addLineSeries({ color, lineWidth: 1.5, priceLineVisible: false });
        s.setData(candles.filter((c) => c[key] != null).map((c) => ({ time: c.time, value: c[key] })));
      };
      addMA("ma5", "#38bdf8");
      addMA("ma10", "#facc15");
      addMA("ma20", "#c084fc");
      addMA("ma60", "#fb923c");

      const ref = data.ref_lines || {};
      const addPriceLine = (price, title, color) => {
        if (!price) return;
        cs.createPriceLine({
          price: Number(price),
          color,
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title,
        });
      };
      addPriceLine(ref.avg_cost, "平均成本", "#38bdf8");
      addPriceLine(ref.hard_stop, "硬停損", "#ff4d6d");
      addPriceLine(ref.breakeven, "保本+3%", "#22c55e");
      addPriceLine(ref.trailing_7pct, "高點-7%", "#f59e0b");

      chart.timeScale().fitContent();
      state.stockChart = chart;
    }

    const sent = data.sentiment || {};
    const revs = (data.recent_revenues || []).slice(-4).reverse();
    const tdcc = (data.recent_tdcc || []).slice(-1)[0];
    document.getElementById("klineDetails").innerHTML = `
      <div class="sub-box">
        <div class="sub-box-title">近期新聞與 PTT 依據（${esc(sent.summary_tag || "")}）</div>
        <div class="muted">鉅亨7日 ${sent.cnyes_count_7d || 0} 篇｜重訊 ${sent.mops_count_7d || 0} 筆｜PTT 3日 ${sent.ptt_count_3d || 0} 篇</div>
        ${(sent.headlines || []).map((h) => `<div style="font-size:0.8rem;">• ${esc(h)}</div>`).join("") || `<div class="muted">近 7 日無鉅亨／重訊</div>`}
        ${(sent.ptt_titles || []).map((h) => `<div style="font-size:0.8rem;color:#c7d2fe;">• ${esc(h)}</div>`).join("")}
      </div>
      <div class="sub-box">
        <div class="sub-box-title">近期月營收與最新集保</div>
        ${revs.map((rv) => `<div class="ma-row"><span>${esc(rv.year_month)}</span><span class="mono">YoY <strong class="${twColorClass(rv.yoy_pct)}">${fmtSigned(rv.yoy_pct, "%")}</strong> / MoM ${fmtSigned(rv.mom_pct, "%")}</span></div>`).join("") || `<div class="muted">無月營收快取</div>`}
        <div class="muted" style="margin-top:6px;">
          ${tdcc ? `最新集保（${esc(tdcc.data_date)}）：400張+ <strong>${tdcc.big400_pct}%</strong>｜10張以下 ${tdcc.retail10_pct}%` : "尚無集保快取"}
        </div>
      </div>
    `;
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (err) {
    toast(`載入個股 K 線失敗：${err.message}`, true);
  }
}

async function loadJournal() {
  try {
    const data = await apiFetch("/api/journal");
    const st = data.stats || {};
    document.getElementById("journalStatsGrid").innerHTML = `
      <div class="uiverse-glow-card"><div class="card-inner"><span class="kpi-label">總平倉筆數</span><div class="kpi-big mono">${st.total_trades || 0}</div></div></div>
      <div class="uiverse-glow-card"><div class="card-inner"><span class="kpi-label">勝率</span><div class="kpi-big mono">${st.win_rate_pct != null ? st.win_rate_pct + "%" : "N/A"}</div></div></div>
      <div class="uiverse-glow-card"><div class="card-inner"><span class="kpi-label">單筆平均報酬</span><div class="kpi-big mono ${twColorClass(st.avg_return_pct)}">${fmtSigned(st.avg_return_pct, "%")}</div></div></div>
      <div class="uiverse-glow-card"><div class="card-inner"><span class="kpi-label">單筆中位數</span><div class="kpi-big mono ${twColorClass(st.median_return_pct)}">${fmtSigned(st.median_return_pct, "%")}</div></div></div>
    `;
    const tbody = document.getElementById("journalTbody");
    if (!(data.rows || []).length) {
      tbody.innerHTML = `<tr><td colspan="9"><div class="empty-state">尚無已平倉歷史交易紀錄。</div></td></tr>`;
      return;
    }
    tbody.innerHTML = data.rows
      .map(
        (r) => `
      <tr>
        <td class="mono">${esc(r.trade_id)}</td>
        <td>${stockClickBtn(r.ticker, r.name)}</td>
        <td><span class="badge cyan">${esc(r.track)}軌</span></td>
        <td class="mono">${esc(r.entry_date)}<br>${esc(r.entry_price)}</td>
        <td class="mono">${esc(r.exit_date)}<br>${esc(r.exit_price)}</td>
        <td class="num ${twColorClass(r.return_pct)}"><strong>${fmtSigned(r.return_pct, "%")}</strong></td>
        <td class="num ${twColorClass(r.max_favorable_pct)}">${fmtSigned(r.max_favorable_pct, "%")}</td>
        <td>${esc(r.exit_trigger)}</td>
        <td>${esc(r.notes || "-")}</td>
      </tr>`
      )
      .join("");
  } catch (err) {
    toast(`載入交易紀錄失敗：${err.message}`, true);
  }
}

// ==================== 3. 雙軌選股與禁區 ====================

async function _legacyLoadScreener(force = false) {
  if (state.screener && !force) return;
  try {
    const data = await apiFetch("/api/screener");
    state.screener = data;
    document.getElementById("cntTrackA").textContent = (data.track_a || []).length;
    document.getElementById("cntTrackB").textContent = (data.track_b || []).length;
    document.getElementById("cntEarlyRadar").textContent = (data.early_radar || []).length;
    document.getElementById("cntForbidden").textContent = (data.forbidden || []).length;

    renderCandidateCards("trackAContent", data.track_a || [], "A");
    renderCandidateCards("trackBContent", data.track_b || [], "B");
    renderEarlyRadar("earlyRadarContent", data.early_radar || []);
    renderForbiddenTable("forbiddenContent", data.forbidden || []);
  } catch (err) {
    toast(`載入選股清單失敗：${err.message}`, true);
  }
}

function renderCandidateCards(elId, list, track) {
  const el = document.getElementById(elId);
  if (!list.length) {
    el.innerHTML = `<div class="empty-state">目前無標的同時通過 ${track === "A" ? "甲軌四維嚴格條件" : "乙軌題材共振與籌碼條件"}（點右上角「完整同步＋選股」以最新資料重篩）。</div>`;
    return;
  }
  el.innerHTML = `<div class="cand-grid">${list
    .map((c) => {
      const pf = c.preflight || {};
      const sent = c.sentiment || {};
      const badges = [];
      if (c.is_sector_leader) badges.push(`<span class="badge warn">🏆 族群領頭羊</span>`);
      if (c.rev_12m_high) badges.push(`<span class="badge up">⭐ 營收創12月高</span>`);
      if (track === "B") {
        badges.push(
          c.b_mode === "單兵領頭羊"
            ? `<span class="badge warn">⚡ 單兵領頭羊</span>`
            : `<span class="badge up">🔥 族群共振</span>`
        );
      }
      if (c.themes?.length) badges.push(`<span class="badge cyan">${esc(c.themes.join(" / "))}</span>`);
      const newsSnippets = (sent.headline_items || [])
        .slice(0, 2)
        .map((h) =>
          h.url
            ? `<div style="font-size:0.76rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">• <a href="${esc(h.url)}" target="_blank" rel="noopener noreferrer" style="color:#cbd5e1;text-decoration:none;">[${esc(h.date)}] ${esc(h.title)}</a></div>`
            : `<div style="font-size:0.76rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">• [${esc(h.date)}] ${esc(h.title)}</div>`
        )
        .join("");

      return `
        <div class="cand-card">
          <div class="cand-top">
            <div>
              <div style="font-size:1.08rem;font-weight:700;">
                ${stockClickBtn(c.ticker, c.name)}
                <span class="badge">${esc(c.sector || "-")}</span>
              </div>
              <div style="margin-top:5px;display:flex;gap:5px;flex-wrap:wrap;">${badges.join("")}</div>
            </div>
            <div style="text-align:right;">
              <div class="mono" style="font-size:1.12rem;font-weight:700;">${fmtNum(c.close)}</div>
              <div class="mono ${twColorClass(c.change_pct)}" style="font-size:0.82rem;">${fmtSigned(c.change_pct, "%")}</div>
            </div>
          </div>

          <div class="cand-metrics">
            <div><span class="muted">月營收 YoY</span><div class="mono ${twColorClass(c.rev_yoy)}"><strong>${fmtSigned(c.rev_yoy, "%")}</strong></div></div>
            <div><span class="muted">技術型態</span><div>${esc(c.pattern)}</div></div>
            <div><span class="muted">輿情催化</span><div>${esc(sent.summary_tag || "無")}</div></div>
          </div>

          <div class="muted" style="font-size:0.79rem;">
            籌碼：${esc(c.inst_summary)}｜集保：${esc(c.tdcc_note)}
          </div>
          ${newsSnippets ? `<div style="display:flex;flex-direction:column;gap:2px;">${newsSnippets}</div>` : ""}

          <div class="preflight-strip mono">
            <span>防呆不追高(+4%): <strong class="warn">${fmtNum(pf.max_open_price)}</strong></span>
            <span>初始停損: <strong class="up">${fmtNum(pf.initial_stop_price)}</strong></span>
            <span>保命(-10%): ${fmtNum(pf.cloud_stop_price)}</span>
            <span>處置: ${esc(pf.disposal_alert || "正常")}</span>
          </div>

          <div class="btn-row end">
            <button class="uiverse-btn-mini" onclick="openStockQuickModal('${esc(c.ticker)}')">📈 原地看 K 線</button>
            <button class="uiverse-btn-mini" onclick="quickAddWatchlist('${esc(c.ticker)}', ${c.close}, '${track}軌候選')">⭐ 加自選</button>
            <button class="uiverse-btn-cyber" style="padding:6px 12px;font-size:0.8rem;" onclick="quickAddFromCandidate('${esc(c.ticker)}', ${c.close}, '${track}')">
              <span class="btn-shine"></span>
              <span>＋ 轉入持股</span>
            </button>
          </div>
        </div>`;
    })
    .join("")}</div>`;
}

function renderEarlyRadar(elId, list) {
  const el = document.getElementById(elId);
  const regimeCode = state.dashboard?.market_regime?.light_code || "";
  const redNote =
    regimeCode === "RED"
      ? `<div class="notice-box" style="border-color:var(--tw-up);background:var(--tw-up-bg);margin-bottom:12px;">🔴 <strong>大盤目前為紅燈防禦期</strong>：早鳥起漲雷達僅供累積觀察名單，等待大盤轉強或確認突破再動作。</div>`
      : "";
  const banner = `<div class="notice-box" style="margin-bottom:12px;">🔭 <strong>Stage 0 預備觀察名單（與甲／乙軌完全分離）</strong>：尚未達正式放量突破買點，請將感興趣標的加入看盤軟體並設定「明日突破觀察價」提醒，切勿直接當成買進訊號搶買。</div>${redNote}`;

  if (!list.length) {
    el.innerHTML = `${banner}<div class="empty-state">目前無標的符合早鳥起漲觀察條件（營收 YoY >= 15% 且 MoM > 0%、站上 20/60MA、量縮逼近突破或初站季線）。</div>`;
    return;
  }

  el.innerHTML = `${banner}<div class="cand-grid">${list
    .map((e) => {
      const sent = e.sentiment || {};
      return `
        <div class="cand-card" style="border-color:rgba(245,158,11,0.28);">
          <div class="cand-top">
            <div>
              <div style="font-size:1.05rem;font-weight:700;">
                ${stockClickBtn(e.ticker, e.name)}
                <span class="badge">${esc(e.sector || "-")}</span>
              </div>
              <div style="margin-top:5px;display:flex;gap:5px;flex-wrap:wrap;">
                <span class="badge warn">🔭 Stage 0 預備觀察</span>
                <span class="badge cyan">${esc(e.pattern)}</span>
              </div>
            </div>
            <div style="text-align:right;">
              <div class="mono" style="font-size:1.08rem;font-weight:700;">${fmtNum(e.close)}</div>
              <div class="mono ${twColorClass(e.change_pct)}" style="font-size:0.82rem;">${fmtSigned(e.change_pct, "%")}</div>
            </div>
          </div>

          <div class="cand-metrics">
            <div><span class="muted">單月 YoY</span><div class="mono ${twColorClass(e.rev_yoy)}"><strong>${fmtSigned(e.rev_yoy, "%")}</strong></div></div>
            <div><span class="muted">單月 MoM</span><div class="mono ${twColorClass(e.rev_mom)}">${fmtSigned(e.rev_mom, "%")}</div></div>
            <div><span class="muted">明日突破觀察價</span><div class="mono warn"><strong>${fmtNum(e.watch_breakout_price)}</strong></div></div>
          </div>

          <div class="muted" style="font-size:0.79rem;">
            籌碼：${esc(e.inst_summary)}｜輿情：${esc(sent.summary_tag || "無")}
          </div>

          <div class="btn-row end">
            <button class="uiverse-btn-mini" onclick="openStockQuickModal('${esc(e.ticker)}')">📈 原地看 K 線與體檢</button>
            <button class="uiverse-btn-ghost" style="padding:5px 11px;font-size:0.78rem;" onclick="quickAddWatchlist('${esc(e.ticker)}', ${e.watch_breakout_price || e.close}, '早鳥：${esc(e.pattern)}')">⭐ 加入自選追蹤</button>
          </div>
        </div>`;
    })
    .join("")}</div>`;
}

function renderForbiddenTable(elId, rows) {
  const el = document.getElementById(elId);
  if (!rows.length) {
    el.innerHTML = `<div class="empty-state">精選高熱度池中今日無觸犯禁區之標的。</div>`;
    return;
  }
  el.innerHTML = `
    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr><th>標的</th><th>類股</th><th class="num">收盤</th><th class="num">日漲跌</th><th class="num">20日均額(億)</th><th>禁區排除原因</th></tr>
        </thead>
        <tbody>
          ${rows
            .map(
              (f) => `
            <tr>
              <td>${stockClickBtn(f.ticker, f.name)}</td>
              <td>${esc(f.sector || "-")}</td>
              <td class="num">${fmtNum(f.close)}</td>
              <td class="num ${twColorClass(f.change_pct)}">${fmtSigned(f.change_pct, "%")}</td>
              <td class="num">${fmtNum(f.avg_val_yi)}</td>
              <td class="up">${esc((f.forbidden_reasons || []).join("；"))}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>`;
}

async function _legacyLoadMonthlyPool() {
  try {
    const data = await apiFetch("/api/monthly-pool");
    state.monthlyPool = data;
    const t5 = data.top5_gold || {};
    const ranked = t5.ranked || [];
    const actions = t5.rebalance_actions || [];
    const cntEl = document.getElementById("cntTop5");
    if (cntEl) cntEl.textContent = Math.min(5, ranked.length);

    const bannerCls = t5.cash_defense ? "cash" : "green";
    const bannerHtml = `
      <div class="top5-banner ${bannerCls}">
        <div>
          <div style="font-size:1rem;font-weight:700;">${esc(t5.status_label || "Top 5 月換股黃金版")}</div>
          <div class="muted" style="font-size:0.8rem;margin-top:3px;">${esc(t5.rule_summary || "")}｜最新營收月份：${esc(data.latest_year_month || "N/A")}｜TAIEX 60日報酬：${fmtSigned(t5.taiex_ret60_pct, "%")}</div>
        </div>
        <div class="btn-row">
          <button class="uiverse-btn-mini" onclick="runTask('monthly')">🔄 同步最新月營收並重排</button>
        </div>
      </div>`;

    const actionLabelMap = {
      BUY: "🟢 新晉買進",
      HOLD: "🛡️ 緩衝區續抱",
      SELL: "🟠 跌出前8賣出",
      SELL_CASH: "🚨 破季線轉現金",
    };
    const rebHtml = actions.length
      ? `<h4 style="margin:4px 0 8px;">📌 本月 Top 5 持股換股行動對照</h4>
         <div class="rebalance-grid">${actions
           .map(
             (a) => `
           <div class="rebalance-item act-${esc(a.action)}">
             <div style="display:flex;justify-content:space-between;align-items:center;">
               <button class="ticker-link" onclick="openStockQuickModal('${esc(a.ticker)}')">${esc(a.ticker)}</button>
               <strong>${actionLabelMap[a.action] || esc(a.action)}</strong>
             </div>
             <div class="muted" style="margin-top:4px;font-size:0.78rem;">${esc(a.reason)}</div>
           </div>`
           )
           .join("")}</div>`
      : "";

    const top5Table = ranked.length
      ? `<h4 style="margin:6px 0 10px;">🏆 Top 5 黃金版綜合排名（#1–#5 買進區｜#6–#8 續抱緩衝帶）</h4>
         <div class="table-wrap" style="margin-bottom:20px;">
           <table class="data-table">
             <thead>
               <tr>
                 <th>排名</th>
                 <th>標的</th>
                 <th>區間角色</th>
                 <th class="num">黃金總分</th>
                 <th class="num">月營收 YoY</th>
                 <th>12月新高</th>
                 <th class="num">RS60 (封頂60%)</th>
                 <th class="num">20日法人(張)</th>
                 <th class="num">現價 / 60MA</th>
                 <th>操作</th>
               </tr>
             </thead>
             <tbody>
               ${ranked
                 .map((x) => {
                   const zoneCls = x.zone === "BUY_TOP5" ? "up" : x.zone === "BUFFER_6_8" ? "warn" : "";
                   const capNote = x.rs60_was_capped ? ` <span class="muted" title="RS60 超過 60% 已封頂防追高">(封頂60)</span>` : "";
                   return `
                     <tr>
                       <td class="mono"><strong>#${x.rank}</strong></td>
                       <td>
                         ${stockClickBtn(x.ticker, x.name)}
                         ${x.is_held_top5 ? `<span class="badge cyan">已持有</span>` : ""}
                         <div class="muted" style="font-size:0.74rem;">${esc(x.sector || "-")}｜均額 ${fmtNum(x.ma20_val_yi, 1)}億</div>
                       </td>
                       <td><span class="badge ${zoneCls}">${esc(x.zone_label)}</span></td>
                       <td class="num mono"><strong>${fmtNum(x.gold_score, 1)}</strong></td>
                       <td class="num mono ${twColorClass(x.yoy_pct)}"><strong>${fmtSigned(x.yoy_pct, "%")}</strong></td>
                       <td>${x.is_12m_high ? `<span class="badge up">⭐ 新高</span>` : "-"}</td>
                       <td class="num mono ${twColorClass(x.rs60_pct)}">${fmtSigned(x.rs60_pct, "%")}${capNote}</td>
                       <td class="num mono ${twColorClass(x.ft_20d_lots)}">${x.ft_20d_lots >= 0 ? "+" : ""}${Number(x.ft_20d_lots || 0).toLocaleString()}</td>
                       <td class="num mono">${fmtNum(x.close)} / ${fmtNum(x.ma60)}</td>
                       <td>
                         <div style="display:flex;gap:4px;flex-wrap:wrap;">
                           <button class="uiverse-btn-mini" onclick="jumpBacktestFromHunter('${esc(x.ticker)}')">◷ 回測</button>
                           <button class="uiverse-btn-mini" onclick="quickAddFromCandidate('${esc(x.ticker)}', ${x.close || 0}, 'TOP5')">＋ 轉TOP5</button>
                         </div>
                       </td>
                     </tr>`;
                 })
                 .join("")}
             </tbody>
           </table>
         </div>`
      : `<div class="empty-state" style="margin-bottom:16px;">本地快取中尚無同時通過 Top 5 條件（均額≥1億、YoY≥20%、站穩60MA、RS60>0、20日法人買超）之標的；可點擊上方「同步並產出 Top 5 月換股」補齊最新 60 日歷史。</div>`;

    const renderTbl = (title, items) => `
      <details style="margin-top:10px;">
        <summary style="cursor:pointer;font-weight:600;color:var(--text-muted);padding:6px 0;">${title}（${items.length} 檔）</summary>
        ${
          items.length
            ? `<div class="table-wrap" style="margin-top:8px;"><table class="data-table">
                <thead><tr><th>標的</th><th>產業</th><th>月份</th><th class="num">單月 YoY</th><th class="num">單月 MoM</th><th>12月新高</th><th class="num">現價 / 60MA</th></tr></thead>
                <tbody>${items
                  .map(
                    (x) => `
                  <tr>
                    <td>${stockClickBtn(x.ticker, x.name)}</td>
                    <td>${esc(x.sector || "-")}</td>
                    <td class="mono">${esc(x.year_month)}</td>
                    <td class="num ${twColorClass(x.yoy_pct)}"><strong>${fmtSigned(x.yoy_pct, "%")}</strong></td>
                    <td class="num ${twColorClass(x.mom_pct)}">${fmtSigned(x.mom_pct, "%")}</td>
                    <td>${x.is_12m_high ? `<span class="badge up">⭐ 新高</span>` : "-"}</td>
                    <td class="num">${fmtNum(x.close)} / ${fmtNum(x.ma60)}</td>
                  </tr>`
                  )
                  .join("")}</tbody></table></div>`
            : `<div class="empty-state">無符合標的</div>`
        }
      </details>`;

    document.getElementById("monthlyPoolContent").innerHTML =
      bannerHtml +
      rebHtml +
      top5Table +
      renderTbl("展開：所有高成長多頭月營收池（YoY >= 15%、多頭排列）", data.strong_bull || []) +
      renderTbl("展開：高成長潛伏觀察清單（基本面強、技術面整理中）", data.lurking_watch || []);
  } catch (err) {
    toast(`載入 Top 5 月換股池失敗：${err.message}`, true);
  }
}

// ==================== 4. 輿情與 PTT 中心 ====================

async function loadSentiment() {
  try {
    const q = document.getElementById("sentimentQuery").value.trim();
    const source = document.getElementById("sentimentSource").value;
    const data = await apiFetch(`/api/sentiment?q=${encodeURIComponent(q)}&source=${encodeURIComponent(source)}&days=7`);

    const makeChips = (items) =>
      items.length
        ? items
            .map(
              (x) =>
                `<button class="buzz-chip" onclick="filterSentimentBy('${esc(x.ticker)}')"><span class="mono">${esc(x.ticker)}</span> ${esc(x.name)} <strong class="up">${x.count}</strong></button>`
            )
            .join("")
        : `<span class="muted">尚無統計資料</span>`;

    document.getElementById("hotCnyesChips").innerHTML = makeChips(data.buzz?.top_cnyes_tickers || []);
    document.getElementById("hotPttChips").innerHTML = makeChips(data.buzz?.top_ptt_tickers || []);

    const arts = data.articles || [];
    document.getElementById("articleCountLabel").textContent = `共 ${arts.length} 則`;
    document.getElementById("newsFeedList").innerHTML = arts.length
      ? arts
          .map((a) => {
            const srcBadge =
              a.source === "cnyes"
                ? `<span class="badge cyan">鉅亨</span>`
                : a.source === "ptt_stock"
                ? `<span class="badge ${Number(a.push) >= 100 ? "up" : "warn"}">PTT ${fmtPttPush(a.push)}</span>`
                : `<span class="badge">巴哈</span>`;
            const tks = (a.tickers || [])
              .map((t) => `<button class="ticker-link" onclick="openStockQuickModal('${esc(t)}')">${esc(t)}</button>`)
              .join("");
            return `
              <div class="feed-item">
                <div class="feed-meta">${srcBadge}<span class="mono">${esc(a.published_at)}</span>${tks}</div>
                <a href="${esc(a.url || "#")}" target="_blank" rel="noopener noreferrer">${esc(a.title)}</a>
                ${a.summary ? `<div class="muted" style="margin-top:4px;font-size:0.78rem;">${esc(a.summary)}</div>` : ""}
              </div>`;
          })
          .join("")
      : `<div class="empty-state">查無符合條件的新聞或論壇討論，可點右上角「立即更新新聞與 PTT」。</div>`;

    const mops = data.material_news || [];
    document.getElementById("mopsCountLabel").textContent = `共 ${mops.length} 筆`;
    document.getElementById("mopsFeedList").innerHTML = mops.length
      ? mops
          .map(
            (m) => `
          <div class="feed-item">
            <div class="feed-meta">
              <span class="badge">${esc(m.market)}</span>
              <button class="ticker-link" onclick="openStockQuickModal('${esc(m.ticker)}')">${esc(m.ticker)}</button> ${esc(m.company_name)}
              <span class="mono">${esc(m.announce_date)}</span>
              <span class="muted">${esc(m.clause)}</span>
            </div>
            <div style="font-size:0.86rem;">${esc(m.subject)}</div>
          </div>`
          )
          .join("")
      : `<div class="empty-state">查無近期重大訊息。</div>`;
  } catch (err) {
    toast(`載入輿情資料失敗：${err.message}`, true);
  }
}

function filterSentimentBy(ticker) {
  document.getElementById("sentimentQuery").value = ticker;
  loadSentiment();
}

// ==================== 5. 歷史報告檢視 ====================

async function loadReportsList(autoOpenName = null) {
  try {
    const data = await apiFetch("/api/reports");
    const el = document.getElementById("reportsList");
    const list = data.reports || [];
    if (!list.length) {
      el.innerHTML = `<div class="empty-state">尚無歷史報告</div>`;
      return;
    }
    el.innerHTML = list
      .map(
        (f) => `
      <button class="report-file-btn" data-file="${esc(f.name)}" onclick="openReportFile('${esc(f.name)}')">
        <div class="mono" style="font-size:0.84rem;font-weight:600;">${esc(f.name)}</div>
        <div class="muted" style="font-size:0.74rem;">${esc(f.modified_at)}・${f.size_kb} KB</div>
      </button>`
      )
      .join("");
    openReportFile(autoOpenName || list[0].name);
  } catch (err) {
    toast(`載入報告清單失敗：${err.message}`, true);
  }
}

async function openReportFile(filename) {
  try {
    const data = await apiFetch(`/api/reports/${encodeURIComponent(filename)}`);
    document.getElementById("activeReportTitle").textContent = data.name;
    document.querySelectorAll(".report-file-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.file === filename);
    });
    document.getElementById("reportMarkdownBody").innerHTML = simpleMarkdownToHtml(data.content || "");
  } catch (err) {
    toast(`開啟報告失敗：${err.message}`, true);
  }
}

function simpleMarkdownToHtml(md) {
  const lines = md.replace(/\r\n/g, "\n").split("\n");
  let html = "";
  let inTable = false;
  let inList = false;

  const inline = (s) => {
    let out = esc(s);
    // 支援 Markdown 超連結 [文字](https://...)，安全限定 http/https
    out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1 ↗</a>');
    // 報告中 `4576` 四碼股票代號自動轉成可點擊按鈕（彈出個股體檢＋詢問是否加入持股／自選）
    out = out.replace(/`([1-9]\d{3})`/g, '<button class="ticker-link" title="點擊看 K 線、趨勢體檢與加入持股" onclick="openStockQuickModal(\'$1\')">$1</button>');
    out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    return out;
  };

  const closeBlocks = () => {
    if (inTable) { html += "</tbody></table>"; inTable = false; }
    if (inList) { html += "</ul>"; inList = false; }
  };

  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    const line = raw.trim();
    if (!line) {
      closeBlocks();
      continue;
    }
    if (line.startsWith("|") && line.endsWith("|")) {
      if (inList) { html += "</ul>"; inList = false; }
      const cells = line.slice(1, -1).split("|").map((c) => c.trim());
      if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue;
      if (!inTable) {
        inTable = true;
        html += `<table><thead><tr>${cells.map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead><tbody>`;
      } else {
        html += `<tr>${cells.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`;
      }
      continue;
    }
    if (inTable) { html += "</tbody></table>"; inTable = false; }

    if (line.startsWith("#### ")) { closeBlocks(); html += `<h4>${inline(line.slice(5))}</h4>`; }
    else if (line.startsWith("### ")) { closeBlocks(); html += `<h3>${inline(line.slice(4))}</h3>`; }
    else if (line.startsWith("## ")) { closeBlocks(); html += `<h2>${inline(line.slice(3))}</h2>`; }
    else if (line.startsWith("# ")) { closeBlocks(); html += `<h1>${inline(line.slice(2))}</h1>`; }
    else if (line.startsWith("> ")) { closeBlocks(); html += `<blockquote>${inline(line.slice(2))}</blockquote>`; }
    else if (line.startsWith("- ")) {
      if (!inList) { inList = true; html += "<ul>"; }
      html += `<li>${inline(line.slice(2))}</li>`;
    } else {
      closeBlocks();
      html += `<p>${inline(line)}</p>`;
    }
  }
  closeBlocks();
  return html;
}

// ==================== 6. 設定與 AI 連線測試 ====================

function syncGeminiAuthFieldsUI() {
  const mode = document.getElementById("setGeminiAuthMode")?.value || "adc";
  const adcBox = document.getElementById("geminiAdcFields");
  const keyBox = document.getElementById("geminiApiKeyField");
  if (adcBox) adcBox.hidden = mode !== "adc";
  if (keyBox) keyBox.hidden = mode !== "api_key";
}

async function loadSettings() {
  try {
    const s = await apiFetch("/api/settings");
    document.getElementById("setAiProvider").value = s.ai.active_provider;
    document.getElementById("setAiMaxTokens").value = s.ai.max_tokens || 4096;
    document.getElementById("setSkipAiNoCand").checked = s.ai.skip_ai_when_no_candidates !== false;
    document.getElementById("setGeminiAuthMode").value = s.ai.gemini.auth_mode || "adc";
    document.getElementById("setGeminiProjectId").value = s.ai.gemini.project_id || "";
    document.getElementById("setGeminiLocation").value = s.ai.gemini.location || "global";
    document.getElementById("setGeminiThinking").value = s.ai.gemini.thinking_level || "low";
    document.getElementById("setGeminiModel").value = s.ai.gemini.model || "";
    document.getElementById("setOllamaUrl").value = s.ai.ollama.base_url || "";
    document.getElementById("setOllamaModel").value = s.ai.ollama.model || "";
    document.getElementById("setLlamaUrl").value = s.ai.llama_cpp.base_url || "";
    document.getElementById("setLlamaModel").value = s.ai.llama_cpp.model || "";
    document.getElementById("setExportPrompt").checked = !!s.ai.export_prompt_file;
    syncGeminiAuthFieldsUI();

    const adc = s.adc_status || {};
    const adcBadge = document.getElementById("badgeGeminiAdc");
    if (adcBadge) {
      if (adc.exists) {
        const projNote = adc.detected_project_id ? `｜專案 ${adc.detected_project_id}` : "｜請填 GCP 專案 ID";
        adcBadge.textContent = `已偵測 ADC (${adc.type || "ok"})${projNote}`;
        adcBadge.classList.add("set");
      } else {
        adcBadge.textContent = "未偵測到本機 ADC";
        adcBadge.classList.remove("set");
      }
    }
    if (!s.ai.gemini.project_id && adc.detected_project_id) {
      document.getElementById("setGeminiProjectId").placeholder = `自動偵測：${adc.detected_project_id}`;
    }

    const setBadge = (id, has, okTxt, noTxt) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.textContent = has ? okTxt : noTxt;
      el.classList.toggle("set", !!has);
    };
    setBadge("badgeGeminiKey", s.has_gemini_key, "已設定（遮罩保護）", "未設定");
    setBadge("badgeFinmindKey", s.has_finmind_token, "已設定（遮罩保護）", "未設定");
    setBadge("badgeBahaCookie", s.has_baha_cookie, "已設定", "未設 Cookie");
    setBadge("badgeLineToken", s.has_line_token, "已設定（遮罩保護）", "未設定");
    setBadge("badgeLineUser", s.has_line_user_id, "已設定（遮罩保護）", "未設定");
    setBadge("badgeLineReady", s.has_line_token && s.has_line_user_id, "憑證齊備", "尚未設定");

    document.getElementById("setMinRevYoy").value = s.strategy.track_a_min_rev_yoy;
    document.getElementById("setMaxMargin").value = s.strategy.max_margin_usage_pct;
    document.getElementById("setMaxChase").value = s.strategy.max_open_chase_pct;
    document.getElementById("setQuoteSectors").value = (s.strategy.manual_quote_reversal_sectors || []).join(", ");
    document.getElementById("setQuoteTickers").value = (s.strategy.manual_quote_reversal_tickers || []).join(", ");
    document.getElementById("setBahaEnabled").checked = !!s.bahamut.enabled;

    const line = s.notifications?.line || {};
    const modes = line.notify_on_modes || ["daily", "weekly", "monthly"];
    document.getElementById("setLineEnabled").checked = !!line.enabled;
    document.getElementById("setLineModeDaily").checked = modes.includes("daily");
    document.getElementById("setLineModeWeekly").checked = modes.includes("weekly");
    document.getElementById("setLineModeMonthly").checked = modes.includes("monthly");
    document.getElementById("setLineIncludeAi").checked = line.include_ai_summary !== false;
    document.getElementById("setLineActionableOnly").checked = !!line.only_when_actionable;

    const sc = s.scheduler || {};
    document.getElementById("setSchedSwa").checked = sc.start_when_available !== false;
    document.getElementById("setSchedDailyEn").checked = sc.daily_enabled !== false;
    document.getElementById("setSchedDailyTime").value = sc.daily_time || "16:30";
    document.getElementById("setSchedWeeklyEn").checked = sc.weekly_enabled !== false;
    document.getElementById("setSchedWeeklyTime").value = sc.weekly_time || "10:00";
    document.getElementById("setSchedMonthlyEn").checked = sc.monthly_enabled !== false;
    document.getElementById("setSchedMonthlyDay").value = sc.monthly_day || 11;
    document.getElementById("setSchedMonthlyTime").value = sc.monthly_time || "16:40";

    loadSchedulerStatus();
  } catch (err) {
    toast(`載入設定失敗：${err.message}`, true);
  }
}

function _collectSettingsPayload() {
  const splitCsv = (id) =>
    document.getElementById(id).value
      .split(/[,，]/)
      .map((x) => x.trim())
      .filter(Boolean);

  const lineModes = [];
  if (document.getElementById("setLineModeDaily")?.checked) lineModes.push("daily");
  if (document.getElementById("setLineModeWeekly")?.checked) lineModes.push("weekly");
  if (document.getElementById("setLineModeMonthly")?.checked) lineModes.push("monthly");

  return {
    ai_active_provider: document.getElementById("setAiProvider").value,
    ai_max_tokens: Number(document.getElementById("setAiMaxTokens").value) || 4096,
    ai_skip_ai_when_no_candidates: document.getElementById("setSkipAiNoCand").checked,
    ai_gemini_auth_mode: document.getElementById("setGeminiAuthMode").value,
    ai_gemini_project_id: document.getElementById("setGeminiProjectId").value,
    ai_gemini_location: document.getElementById("setGeminiLocation").value || "global",
    ai_gemini_thinking_level: document.getElementById("setGeminiThinking").value || "low",
    ai_gemini_model: document.getElementById("setGeminiModel").value,
    ai_gemini_api_key: document.getElementById("setGeminiKey").value || null,
    ai_ollama_base_url: document.getElementById("setOllamaUrl").value,
    ai_ollama_model: document.getElementById("setOllamaModel").value,
    ai_llama_base_url: document.getElementById("setLlamaUrl").value,
    ai_llama_model: document.getElementById("setLlamaModel").value,
    ai_export_prompt_file: document.getElementById("setExportPrompt").checked,
    finmind_api_token: document.getElementById("setFinmindToken").value || null,
    track_a_min_rev_yoy: Number(document.getElementById("setMinRevYoy").value),
    max_margin_usage_pct: Number(document.getElementById("setMaxMargin").value),
    max_open_chase_pct: Number(document.getElementById("setMaxChase").value),
    manual_quote_reversal_sectors: splitCsv("setQuoteSectors"),
    manual_quote_reversal_tickers: splitCsv("setQuoteTickers"),
    bahamut_enabled: document.getElementById("setBahaEnabled").checked,
    bahamut_cookie: document.getElementById("setBahaCookie").value || null,
    line_enabled: document.getElementById("setLineEnabled").checked,
    line_channel_access_token: document.getElementById("setLineToken").value || null,
    line_user_id: document.getElementById("setLineUserId").value || null,
    line_notify_on_modes: lineModes,
    line_include_ai_summary: document.getElementById("setLineIncludeAi").checked,
    line_only_when_actionable: document.getElementById("setLineActionableOnly").checked,
    scheduler_start_when_available: document.getElementById("setSchedSwa").checked,
    scheduler_daily_enabled: document.getElementById("setSchedDailyEn").checked,
    scheduler_daily_time: document.getElementById("setSchedDailyTime").value || "16:30",
    scheduler_weekly_enabled: document.getElementById("setSchedWeeklyEn").checked,
    scheduler_weekly_time: document.getElementById("setSchedWeeklyTime").value || "10:00",
    scheduler_monthly_enabled: document.getElementById("setSchedMonthlyEn").checked,
    scheduler_monthly_day: Number(document.getElementById("setSchedMonthlyDay").value) || 11,
    scheduler_monthly_time: document.getElementById("setSchedMonthlyTime").value || "16:40",
  };
}

async function saveSettings(silent = false) {
  try {
    await apiFetch("/api/settings", { method: "POST", body: JSON.stringify(_collectSettingsPayload()) });
    document.getElementById("setGeminiKey").value = "";
    document.getElementById("setFinmindToken").value = "";
    document.getElementById("setBahaCookie").value = "";
    document.getElementById("setLineToken").value = "";
    document.getElementById("setLineUserId").value = "";
    // 同步把頂部快捷 AI 選擇器切到剛儲存的預設後端與模型
    const pSel = document.getElementById("quickAiProvider");
    if (pSel) {
      delete pSel.dataset.inited;
    }
    if (!silent) toast("✅ 設定已儲存");
    loadSettings();
    loadDashboard();
    return true;
  } catch (err) {
    toast(`儲存設定失敗：${err.message}`, true);
    return false;
  }
}

async function testLinePush() {
  const box = document.getElementById("lineTestResult");
  box.hidden = false;
  box.textContent = "正在發送 LINE 測試推播...";
  try {
    const res = await apiFetch("/api/notify/line/test", {
      method: "POST",
      body: JSON.stringify({
        channel_access_token: document.getElementById("setLineToken").value || null,
        user_id: document.getElementById("setLineUserId").value || null,
      }),
    });
    box.textContent = res.ok ? `✅ ${res.message}` : `⚠️ ${res.message}`;
    toast(res.message, !res.ok);
  } catch (err) {
    box.textContent = `❌ 測試失敗：${err.message}`;
  }
}

async function loadSchedulerStatus() {
  const box = document.getElementById("schedulerStatusBox");
  if (!box) return;
  try {
    const res = await apiFetch("/api/scheduler/status");
    renderSchedulerStatus(res);
  } catch (err) {
    box.innerHTML = `<div class="muted">無法查詢排程狀態：${esc(err.message)}</div>`;
  }
}

function renderSchedulerStatus(res) {
  const box = document.getElementById("schedulerStatusBox");
  if (!box) return;
  if (!res.supported) {
    box.innerHTML = `<div class="muted">僅支援 Windows 系統工作排程器</div>`;
    return;
  }
  const tasks = res.tasks || [];
  if (!tasks.length) {
    box.innerHTML = `<div class="muted">${esc(res.error || "尚未偵測到 TW4D 排程")}</div>`;
    return;
  }
  box.innerHTML = `
    <div class="sub-box-title">目前 Windows 排程註冊狀態</div>
    ${tasks
      .map((t) => {
        const badge = t.installed
          ? `<span class="badge down">已安裝 (${esc(t.state)})</span>`
          : `<span class="badge">未安裝</span>`;
        const swa = t.installed
          ? t.start_when_available
            ? `<span class="badge cyan">開機補跑 ON</span>`
            : `<span class="badge warn">開機補跑 OFF</span>`
          : "";
        const nextTxt = t.next_run ? `下次：${esc(t.next_run)}` : "尚未排定";
        return `
          <div class="fed-history-row">
            <span><strong class="mono">${esc(t.task_name)}</strong> ${badge} ${swa}</span>
            <span class="mono muted">${nextTxt}</span>
          </div>`;
      })
      .join("")}
  `;
}

async function installWinSchedules() {
  const saved = await saveSettings(true);
  if (!saved) return;
  try {
    const res = await apiFetch("/api/scheduler/install", { method: "POST" });
    if (res.status) renderSchedulerStatus(res.status);
    toast(res.ok ? `✅ ${res.message}` : `⚠️ ${res.message}`, !res.ok);
  } catch (err) {
    toast(`安裝排程失敗：${err.message}`, true);
  }
}

async function uninstallWinSchedules() {
  try {
    const res = await apiFetch("/api/scheduler/uninstall", { method: "POST" });
    if (res.status) renderSchedulerStatus(res.status);
    toast(res.ok ? `✅ ${res.message}` : `⚠️ ${res.message}`, !res.ok);
  } catch (err) {
    toast(`移除排程失敗：${err.message}`, true);
  }
}

async function detectOllamaModels() {
  try {
    const res = await apiFetch("/api/ai/ollama-models");
    document.getElementById("ollamaStatusHint").textContent = res.message;
    const dl = document.getElementById("ollamaModelsDatalist");
    dl.innerHTML = (res.models || []).map((m) => `<option value="${esc(m)}"></option>`).join("");
    if (res.models?.length) {
      toast(`偵測到本機 Ollama 模型：${res.models.slice(0, 4).join("、")}`);
    } else {
      toast(res.message, !res.reachable);
    }
  } catch (err) {
    toast(`偵測失敗：${err.message}`, true);
  }
}

async function testAIConnection() {
  const provider = document.getElementById("setAiProvider").value;
  let model = "";
  let baseUrl = "";
  const reqBody = { provider };
  if (provider === "gemini") {
    model = document.getElementById("setGeminiModel").value;
    reqBody.gemini_auth_mode = document.getElementById("setGeminiAuthMode").value;
    reqBody.gemini_project_id = document.getElementById("setGeminiProjectId").value;
    reqBody.gemini_location = document.getElementById("setGeminiLocation").value || "global";
    reqBody.gemini_thinking_level = document.getElementById("setGeminiThinking").value || "low";
  } else if (provider === "ollama") {
    model = document.getElementById("setOllamaModel").value;
    baseUrl = document.getElementById("setOllamaUrl").value;
  } else if (provider === "llama_cpp") {
    model = document.getElementById("setLlamaModel").value;
    baseUrl = document.getElementById("setLlamaUrl").value;
  }
  reqBody.model = model || null;
  reqBody.base_url = baseUrl || null;

  const box = document.getElementById("aiTestResult");
  box.hidden = false;
  box.textContent = `測試連線中（${provider} / ${model || "預設"}）...`;
  try {
    const res = await apiFetch("/api/ai/test", {
      method: "POST",
      body: JSON.stringify(reqBody),
    });
    box.textContent = res.ok
      ? `✅ 連線成功｜${res.message}${res.reply ? `｜回應：${res.reply}` : ""}`
      : `⚠️ ${res.message}`;
  } catch (err) {
    box.textContent = `❌ 測試失敗：${err.message}`;
  }
}

async function loadThemes() {
  try {
    const data = await apiFetch("/api/themes");
    const lines = Object.entries(data.themes || {}).map(([k, arr]) => `${k}: ${arr.join(", ")}`);
    document.getElementById("themesEditor").value = lines.join("\n");
  } catch (err) {
    toast(`載入題材表失敗：${err.message}`, true);
  }
}

async function saveThemes() {
  try {
    const text = document.getElementById("themesEditor").value;
    const themes = {};
    for (const rawLine of text.split("\n")) {
      const line = rawLine.trim();
      if (!line || line.startsWith("#") || !line.includes(":")) continue;
      const idx = line.indexOf(":");
      const name = line.slice(0, idx).trim();
      const codes = line.slice(idx + 1).split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
      if (name && codes.length) themes[name] = codes;
    }
    await apiFetch("/api/themes", { method: "POST", body: JSON.stringify({ themes }) });
    toast(`✅ 已儲存 ${Object.keys(themes).length} 組題材族群`);
  } catch (err) {
    toast(`儲存題材表失敗：${err.message}`, true);
  }
}

// ==================== 背景任務與日誌串流 ====================

async function runTask(mode) {
  const aiProvider = document.getElementById("quickAiProvider").value;
  const aiModel = document.getElementById("quickAiModel").value.trim() || null;
  const forceRefresh = !!document.getElementById("quickForceRefresh")?.checked;

  try {
    const task = await apiFetch("/api/tasks/run", {
      method: "POST",
      body: JSON.stringify({
        mode,
        ai_provider: aiProvider,
        ai_model: aiModel,
        pool_size: 30,
        force_refresh: forceRefresh,
      }),
    });
    state.activeTaskId = task.task_id;
    showTaskBanner(task);
    startPollingTask(task.task_id);
  } catch (err) {
    toast(err.message, true);
  }
}

function showTaskBanner(task) {
  const banner = document.getElementById("taskBanner");
  banner.hidden = false;
  const loader = document.getElementById("taskLoader");
  loader.className = `uiverse-loader ${task.status === "done" ? "done" : task.status === "error" ? "error" : ""}`;

  let elapsedTxt = "";
  if (typeof task.elapsed_sec === "number") {
    elapsedTxt = task.status === "running"
      ? `（已執行 ${task.elapsed_sec} 秒）`
      : `（耗時 ${task.elapsed_sec} 秒）`;
  }

  const statusText =
    task.status === "running"
      ? `執行中 [${task.mode}]${elapsedTxt}：${task.logs?.[task.logs.length - 1] || ""}`
      : task.status === "done"
      ? `✅ 完成 [${task.mode}]${elapsedTxt}：${task.summary}`
      : `❌ 失敗 [${task.mode}]${elapsedTxt}：${task.error}`;
  document.getElementById("taskStatusText").textContent = statusText;
  const logsEl = document.getElementById("taskLogs");
  logsEl.textContent = (task.logs || []).join("\n");
  logsEl.scrollTop = logsEl.scrollHeight;

  const openBtn = document.getElementById("taskOpenReportBtn");
  if (task.report_file) {
    openBtn.hidden = false;
    openBtn.onclick = () => {
      switchTab("reports");
      setTimeout(() => loadReportsList(task.report_file), 150);
    };
  } else {
    openBtn.hidden = true;
  }
}

async function refreshAfterTaskDone(task) {
  const mode = String(task?.mode || "");
  const reportFile = task?.report_file || null;
  const curTab = state.activeTab;

  // 清空所有可能過期的前端快取
  state.screener = null;
  state.monthlyPool = null;
  state.hunter = null;
  state.portfolio = null;

  // 依任務類型決定是否自動切往剛產出的目標視圖（同時讓使用者留在相關頁時原地刷新）
  let targetTab = curTab;
  if (mode === "monthly") {
    if (curTab !== "screener" && curTab !== "reports") {
      targetTab = "hunter";
    }
  } else if (mode === "weekly") {
    if (reportFile && curTab !== "settings" && curTab !== "backtest") {
      targetTab = "reports";
    }
  } else if (mode === "hunter") {
    if (curTab !== "hunter" && curTab !== "reports") {
      targetTab = "hunter";
    }
  } else if (mode === "daily") {
    if (curTab === "settings" || curTab === "guide") {
      targetTab = "hunter";
    }
  } else if (mode === "monitor") {
    if (curTab !== "portfolio" && curTab !== "dashboard") {
      targetTab = "portfolio";
    }
  } else if (mode === "news") {
    if (curTab !== "sentiment" && curTab !== "hunter" && curTab !== "dashboard") {
      targetTab = "sentiment";
    }
  }

  // 若需要切換分頁，直接切面板（由下方統一併發抓最新資料，避免重複呼叫 API）
  if (targetTab !== curTab) {
    state.activeTab = targetTab;
    document.querySelectorAll(".nav-item").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === targetTab);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${targetTab}`);
    });
    const [title, sub] = TAB_TITLES[targetTab] || ["TW-4D Tracker", ""];
    document.getElementById("pageTitle").textContent = title;
    document.getElementById("pageSubtitle").textContent = sub;
  }

  if (mode === "monthly" && state.activeTab === "screener") {
    selectScreenerSubTab("monthlyPool");
  }

  // 依據任務與當前分頁，併發重載所有受影響的資料面板
  const jobs = [loadDashboard()];
  const tab = state.activeTab;

  if (mode === "hunter" || tab === "hunter" || mode === "sync" || mode === "weekly" || mode === "news" || mode === "daily") {
    jobs.push(loadHunter(false));
  }
  if (mode === "monthly" || mode === "daily" || mode === "sync" || tab === "screener") {
    jobs.push(loadMonthlyPool(), loadScreener(true), loadWatchlist());
  }
  if (mode === "monitor" || mode === "daily" || mode === "weekly" || mode === "sync" || tab === "portfolio") {
    jobs.push(loadPortfolio(), loadJournal());
  }
  if (mode === "news" || mode === "daily" || mode === "weekly" || mode === "sync" || tab === "sentiment") {
    jobs.push(loadSentiment());
  }
  if (reportFile || tab === "reports" || ["daily", "weekly", "monthly", "hunter"].includes(mode)) {
    jobs.push(loadReportsList(tab === "reports" ? reportFile : null));
  }

  // 若個股詳情彈窗正好開著，一併自動更新彈窗最新數據
  const sqmModal = document.getElementById("stockQuickModal");
  if (sqmModal && !sqmModal.hidden && state.sqmData?.stock?.ticker) {
    jobs.push(openStockQuickModal(state.sqmData.stock.ticker, false));
  }

  await Promise.allSettled(jobs);
  flashTabRefreshed(state.activeTab);
}

function startPollingTask(taskId) {
  if (state.pollTimer) clearInterval(state.pollTimer);
  let consecutiveFails = 0;
  let finishing = false;
  state.pollTimer = setInterval(async () => {
    if (finishing) return;
    try {
      const task = await apiFetch(`/api/tasks/${taskId}`);
      consecutiveFails = 0;
      showTaskBanner(task);
      if (task.status !== "running") {
        finishing = true;
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        if (task.status === "done") {
          const statusEl = document.getElementById("taskStatusText");
          if (statusEl) {
            statusEl.textContent = `🔄 完成 [${task.mode}]，正在自動更新頁面呈現最新資訊...`;
          }
          await refreshAfterTaskDone(task);
          const refreshedAt = nowTimeStr();
          const elapsedTxt = typeof task.elapsed_sec === "number" ? `（耗時 ${task.elapsed_sec} 秒）` : "";
          if (statusEl) {
            statusEl.textContent = `✅ 完成 [${task.mode}]${elapsedTxt}｜已於 ${refreshedAt} 自動更新最新資訊：${task.summary}`;
          }
          toast(`✅ ${task.mode} 完成，已自動更新頁面呈現最新資訊！`);
        } else {
          toast(`任務失敗：${task.error}`, true);
        }
      }
    } catch {
      consecutiveFails += 1;
      if (consecutiveFails >= 6) {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        const loader = document.getElementById("taskLoader");
        loader.className = "uiverse-loader error";
        document.getElementById("taskStatusText").textContent =
          "⚠️ 與本機伺服器暫時失去連線（請檢查終端機視窗是否關閉或被暫停，再重新整理）";
        toast("與本機伺服器失去連線，請確認 run_ui.py 視窗狀態", true);
      }
    }
  }, 1200);
}

function toggleTaskLogs() {
  const el = document.getElementById("taskLogs");
  el.hidden = !el.hidden;
}

function hideTaskBanner() {
  document.getElementById("taskBanner").hidden = true;
}

// ==================== 持股新增／編輯／平倉彈窗 ====================

function closeModal(id) {
  document.getElementById(id).hidden = true;
}

function openAddPositionModal(prefill = null) {
  state.editingTicker = null;
  document.getElementById("posModalTitle").textContent = "新增買進持股";
  document.getElementById("pmSubmitLabel").textContent = "確認新增";
  const tk = document.getElementById("pmTicker");
  tk.disabled = false;
  tk.value = prefill?.ticker || "";
  document.getElementById("pmCost").value = prefill?.cost || "";
  document.getElementById("pmTrack").value = prefill?.track || "A";
  document.getElementById("pmStage").value = "1";
  document.getElementById("pmDisposal").value = "0";
  document.getElementById("pmEntryDate").value = new Date().toISOString().slice(0, 10);
  document.getElementById("pmBreakoutLow").value = "";
  document.getElementById("pmExpiry").value = "";
  document.getElementById("pmExDiv").value = "";
  document.getElementById("pmReason").value = "";
  document.getElementById("positionModal").hidden = false;
}

function quickAddFromCandidate(ticker, closePrice, track) {
  openAddPositionModal({ ticker, cost: closePrice, track });
}

function openEditPositionModal(ticker) {
  const pos = (state.portfolio?.raw_positions || []).find((p) => p.ticker === ticker);
  if (!pos) return;
  state.editingTicker = ticker;
  document.getElementById("posModalTitle").textContent = `編輯持股：${pos.ticker} ${pos.name || ""}`;
  document.getElementById("pmSubmitLabel").textContent = "儲存更新";
  const tk = document.getElementById("pmTicker");
  tk.value = pos.ticker;
  tk.disabled = true;
  document.getElementById("pmCost").value = pos.avg_cost;
  document.getElementById("pmTrack").value = pos.track;
  document.getElementById("pmStage").value = String(pos.stage);
  document.getElementById("pmDisposal").value = String(pos.disposal_level || 0);
  document.getElementById("pmEntryDate").value = pos.entry_date || "";
  document.getElementById("pmBreakoutLow").value = pos.breakout_low ?? "";
  document.getElementById("pmExpiry").value = pos.cloud_order_expiry || "";
  document.getElementById("pmExDiv").value = pos.ex_dividend_date || "";
  document.getElementById("pmReason").value = pos.entry_reason || "";
  document.getElementById("positionModal").hidden = false;
}

async function submitPositionModal() {
  const ticker = document.getElementById("pmTicker").value.trim();
  const avg_cost = Number(document.getElementById("pmCost").value);
  if (!ticker || !avg_cost || avg_cost <= 0) {
    toast("請填寫正確的股票代號與平均成本價", true);
    return;
  }
  const bLowVal = document.getElementById("pmBreakoutLow").value;
  const payload = {
    ticker,
    avg_cost,
    track: document.getElementById("pmTrack").value,
    stage: Number(document.getElementById("pmStage").value),
    disposal_level: Number(document.getElementById("pmDisposal").value),
    entry_date: document.getElementById("pmEntryDate").value || null,
    breakout_low: bLowVal ? Number(bLowVal) : null,
    cloud_order_expiry: document.getElementById("pmExpiry").value || "",
    ex_dividend_date: document.getElementById("pmExDiv").value || "",
    entry_reason: document.getElementById("pmReason").value || "",
  };
  try {
    if (state.editingTicker) {
      await apiFetch(`/api/portfolio/${encodeURIComponent(state.editingTicker)}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      toast(`✅ 已更新持股 ${ticker}`);
    } else {
      await apiFetch("/api/portfolio/add", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      toast(`✅ 已新增持股 ${ticker}`);
    }
    closeModal("positionModal");
    loadPortfolio();
    loadDashboard();
  } catch (err) {
    toast(err.message, true);
  }
}

function openCloseModal(ticker, suggestPrice) {
  document.getElementById("closeModalTitle").textContent = `平倉／分批鎖利：${ticker}`;
  document.getElementById("cmTicker").value = ticker;
  document.getElementById("cmExitPrice").value = suggestPrice || "";
  document.getElementById("cmExitDate").value = new Date().toISOString().slice(0, 10);
  document.getElementById("cmPartial").checked = false;
  document.getElementById("cmNotes").value = "";
  document.getElementById("closeModal").hidden = false;
}

async function submitCloseModal() {
  const ticker = document.getElementById("cmTicker").value;
  const exit_price = Number(document.getElementById("cmExitPrice").value);
  if (!exit_price || exit_price <= 0) {
    toast("請輸入大於 0 的出場價", true);
    return;
  }
  try {
    const res = await apiFetch(`/api/portfolio/${encodeURIComponent(ticker)}/close`, {
      method: "POST",
      body: JSON.stringify({
        exit_price,
        exit_date: document.getElementById("cmExitDate").value || null,
        exit_trigger: document.getElementById("cmTrigger").value,
        partial: document.getElementById("cmPartial").checked,
        notes: document.getElementById("cmNotes").value,
      }),
    });
    const rec = res.journal_record;
    toast(`✅ 已歸檔 ${rec.trade_id}｜報酬 ${fmtSigned(rec.return_pct, "%")}`);
    closeModal("closeModal");
    loadPortfolio();
    loadJournal();
    loadDashboard();
  } catch (err) {
    toast(err.message, true);
  }
}

// ==================== 初始化事件綁定 ====================

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("#navMenu .nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll("#portfolioSubTabs .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#portfolioSubTabs .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const sub = btn.dataset.sub;
      document.getElementById("sub-holdings").hidden = sub !== "holdings";
      document.getElementById("sub-journal").hidden = sub !== "journal";
    });
  });

  document.querySelectorAll("#hunterSubTabs .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#hunterSubTabs .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const sub = btn.dataset.sub;
      ["themes", "usPeers", "awakening", "redLeaders", "aiMemo"].forEach((k) => {
        const el = document.getElementById(`ht-${k}`);
        if (el) el.hidden = k !== sub;
      });
    });
  });

  document.querySelectorAll("#guideSubTabs .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#guideSubTabs .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const sub = btn.dataset.sub;
      ["overview", "timing", "glossary", "charts"].forEach((k) => {
        const el = document.getElementById(`gd-${k}`);
        if (el) el.hidden = k !== sub;
      });
      if (sub === "glossary") renderGlossary();
    });
  });

  document.querySelectorAll("#screenerSubTabs .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#screenerSubTabs .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const sub = btn.dataset.sub;
      ["trackA", "trackB", "earlyRadar", "watchlist", "forbidden", "monthlyPool"].forEach((k) => {
        document.getElementById(`sc-${k}`).hidden = k !== sub;
      });
    });
  });

  document.querySelectorAll("#sqmSubTabs .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#sqmSubTabs .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const sub = btn.dataset.sub;
      ["overview", "priceRev", "chips", "news"].forEach((k) => {
        const el = document.getElementById(`sqm-sub-${k}`);
        if (el) el.hidden = k !== sub;
      });
      if (sub === "priceRev" && state.sqmData) {
        setTimeout(() => renderSqmPriceRevChart(state.sqmData), 30);
      }
    });
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      ["stockQuickModal", "positionModal", "closeModal"].forEach((id) => {
        const el = document.getElementById(id);
        if (el && !el.hidden) closeModal(id);
      });
    }
  });

  document.getElementById("quickCheckupInput")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") runQuickCheckup();
  });

  document.getElementById("sentimentQuery").addEventListener("keydown", (e) => {
    if (e.key === "Enter") loadSentiment();
  });
  document.getElementById("setGeminiAuthMode")?.addEventListener("change", syncGeminiAuthFieldsUI);

  loadDashboard();
  // 若重整頁面時後端仍有執行中的任務，自動恢復顯示進度條
  apiFetch("/api/tasks")
    .then((res) => {
      const running = (res.tasks || []).find((t) => t.status === "running");
      if (running) {
        state.activeTaskId = running.task_id;
        startPollingTask(running.task_id);
      }
    })
    .catch(() => {});
});

// ==================== 7. 個人自選追蹤清單（Watchlist） ====================

async function loadWatchlist() {
  try {
    const data = await apiFetch("/api/watchlist");
    const items = data.items || [];
    const cntEl = document.getElementById("cntWatchlist");
    if (cntEl) cntEl.textContent = items.length;
    const el = document.getElementById("watchlistContent");
    if (!el) return;

    if (!items.length) {
      el.innerHTML = `<div class="empty-state">尚未加入任何自選觀察股。可在「早鳥起漲雷達」、報告內點擊個股代號或上方輸入代號新增！</div>`;
      return;
    }

    el.innerHTML = `
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>標的</th>
              <th class="num">最新收盤</th>
              <th class="num">日漲跌</th>
              <th class="num">突破觀察價</th>
              <th class="num">距觀察價</th>
              <th class="num">量比(vs20日)</th>
              <th>突破狀態</th>
              <th>備註</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            ${items
              .map(
                (w) => `
              <tr>
                <td>
                  ${stockClickBtn(w.ticker, w.name || "")}<br>
                  <span class="muted">${esc(w.sector || "-")}</span>
                </td>
                <td class="num">${fmtNum(w.close)}</td>
                <td class="num ${twColorClass(w.change_pct)}">${fmtSigned(w.change_pct, "%")}</td>
                <td class="num warn"><strong>${fmtNum(w.effective_watch_price)}</strong></td>
                <td class="num ${twColorClass(w.gap_to_watch_pct)}">${fmtSigned(w.gap_to_watch_pct, "%")}</td>
                <td class="num">${w.vol_ratio != null ? w.vol_ratio.toFixed(2) + "x" : "N/A"}</td>
                <td><span class="badge ${w.is_broken_out ? "up" : "cyan"}">${esc(w.status)}</span></td>
                <td class="muted">${esc(w.note || "-")}</td>
                <td>
                  <div style="display:flex;gap:5px;flex-wrap:wrap;">
                    <button class="uiverse-btn-mini" onclick="openStockQuickModal('${esc(w.ticker)}')">📈 體檢</button>
                    <button class="uiverse-btn-mini" onclick="quickAddFromCandidate('${esc(w.ticker)}', ${w.close || w.effective_watch_price || 0}, 'A')">＋ 轉持股</button>
                    <button class="uiverse-btn-mini" onclick="removeWatchlist('${esc(w.ticker)}')">移除</button>
                  </div>
                </td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>`;
  } catch (err) {
    toast(`載入自選清單失敗：${err.message}`, true);
  }
}

async function quickAddWatchlist(ticker, watchPrice = null, note = "") {
  try {
    await apiFetch("/api/watchlist/add", {
      method: "POST",
      body: JSON.stringify({ ticker, watch_price: watchPrice || null, note }),
    });
    toast(`⭐ 已加入自選追蹤：${ticker}`);
    loadWatchlist();
  } catch (err) {
    toast(`加入自選失敗：${err.message}`, true);
  }
}

async function addWatchlistManual() {
  const ticker = document.getElementById("wlAddTicker").value.trim();
  const priceStr = document.getElementById("wlAddPrice").value.trim();
  const note = document.getElementById("wlAddNote").value.trim();
  if (!ticker) {
    toast("請輸入股票代號", true);
    return;
  }
  await quickAddWatchlist(ticker, priceStr ? Number(priceStr) : null, note);
  document.getElementById("wlAddTicker").value = "";
  document.getElementById("wlAddPrice").value = "";
  document.getElementById("wlAddNote").value = "";
}

async function removeWatchlist(ticker) {
  try {
    await apiFetch(`/api/watchlist/${encodeURIComponent(ticker)}`, { method: "DELETE" });
    toast(`已從自選移除：${ticker}`);
    loadWatchlist();
  } catch (err) {
    toast(`移除失敗：${err.message}`, true);
  }
}

// ==================== 8. 全站個股快顯彈窗（K線＋四維體檢＋加持股/自選） ====================

function runQuickCheckup() {
  const ticker = document.getElementById("quickCheckupInput")?.value.trim();
  if (!ticker) {
    toast("請先輸入台股代號（例如 2382、3017）", true);
    return;
  }
  openStockQuickModal(ticker, true);
}

async function openStockQuickModal(ticker, forceFetch = false) {
  const modal = document.getElementById("stockQuickModal");
  modal.hidden = false;
  // 重置子頁籤回第一頁
  document.querySelectorAll("#sqmSubTabs .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.sub === "overview");
  });
  ["overview", "priceRev", "chips", "news"].forEach((k) => {
    const el = document.getElementById(`sqm-sub-${k}`);
    if (el) el.hidden = k !== "overview";
  });
  state.sqmData = null;
  if (state.sqmPriceRevChart) {
    try { state.sqmPriceRevChart.remove(); } catch (_) {}
    state.sqmPriceRevChart = null;
  }

  document.getElementById("sqmTitle").textContent = `${ticker} — 全資訊 K 線詳情載入中...`;
  document.getElementById("sqmThemeBadges").innerHTML = "";
  document.getElementById("sqmSubtitle").textContent = forceFetch ? "若本地缺歷史將自動向 FinMind 增量補齊..." : "讀取本地快取中...";
  document.getElementById("sqmKpiStrip").innerHTML = "";
  document.getElementById("sqmVerdictBanner").textContent = "載入中...";
  document.getElementById("sqmPosBanner").hidden = true;
  document.getElementById("sqmRedLightsBox").hidden = true;
  document.getElementById("sqmChart").innerHTML = "";
  document.getElementById("sqmHoverReadout").textContent = "移動滑鼠至 K 線檢視每日開高低收、成交量與各均線；滾輪縮放、拖曳平移";
  document.getElementById("sqmChecksList").innerHTML = "";
  document.getElementById("sqmNewsRevs").innerHTML = "";
  document.getElementById("sqmMopsList").innerHTML = "";
  document.getElementById("sqmRevTable").innerHTML = "";
  document.getElementById("sqmInstTable").innerHTML = "";
  document.getElementById("sqmTdccTable").innerHTML = "";
  document.getElementById("sqmPreflight").hidden = true;

  try {
    const data = await apiFetch(`/api/stock/${encodeURIComponent(ticker)}/checkup?fetch=${forceFetch ? "true" : "false"}`);
    state.sqmData = data;
    const st = data.stock || {};
    const ck = data.checkup || {};
    const hm = data.hunter_metrics || {};
    const pmMon = data.position_monitor || null;
    const sent = data.sentiment || {};

    document.getElementById("sqmTitle").textContent = `${st.ticker || ticker} ${st.name || ""}（${st.market || "-"}｜${st.industry || "未分類"}）`;
    document.getElementById("sqmThemeBadges").innerHTML = (hm.themes || [])
      .map((t) => `<span class="badge cyan">${esc(t)}</span>`)
      .join("");
    document.getElementById("sqmSubtitle").textContent =
      `最新收盤 ${fmtNum(ck.latest_close)} (${fmtSigned(hm.latest_change_pct, "%")})｜紅漲綠跌・K 線含 5/10/20/60/120/240MA 與成交量${data.fetched_now ? "｜✨ 剛補齊最新歷史" : ""}`;

    // 頂部 6 格核心 KPI
    const kpiCell = (lbl, valHtml) => `<div class="sqm-kpi-cell"><div class="lbl">${lbl}</div><div class="val mono">${valHtml}</div></div>`;
    document.getElementById("sqmKpiStrip").innerHTML =
      kpiCell("最新收盤 / 日漲跌", `${fmtNum(ck.latest_close)} <span class="${twColorClass(hm.latest_change_pct)}" style="font-size:0.8rem;">${fmtSigned(hm.latest_change_pct, "%")}</span>`) +
      kpiCell("RS60 相對大盤", `<span class="${twColorClass(hm.rs60_pct)}">${fmtSigned(hm.rs60_pct, "%")}</span>`) +
      kpiCell("5日/60日量比", hm.vol_ratio_5_60 != null ? `<span class="${hm.vol_ratio_5_60 >= 1.8 ? "up" : ""}">${hm.vol_ratio_5_60}x</span> <span class="muted" style="font-size:0.74rem;">(${fmtNum(hm.val5_yi, 1)}億)</span>` : "N/A") +
      kpiCell(`距 ${hm.anchor_label || "年線"}`, hm.dist_anchor_pct != null ? `<span class="${twColorClass(hm.dist_anchor_pct)}">${fmtSigned(hm.dist_anchor_pct, "%")}</span>` : "N/A") +
      kpiCell("20日法人(張)", hm.ft_20d_lots != null ? `<span class="${twColorClass(hm.ft_20d_lots)}">${hm.ft_20d_lots >= 0 ? "+" : ""}${Number(hm.ft_20d_lots).toLocaleString()}</span>` : "N/A") +
      kpiCell("融資使用率", hm.margin_usage_pct != null ? `${fmtNum(hm.margin_usage_pct, 1)}%` : "無信用/0%");

    const verdictEl = document.getElementById("sqmVerdictBanner");
    const forbidHtml = (ck.forbidden_reasons || []).length
      ? `<div class="up" style="margin-top:4px;">禁區原因：${esc(ck.forbidden_reasons.join("；"))}</div>`
      : "";
    verdictEl.innerHTML = `<strong>${esc(ck.verdict)}</strong>${forbidHtml}`;

    // 若為現有持股，顯示即時防守層級與紅燈警示
    const posEl = document.getElementById("sqmPosBanner");
    const rlBox = document.getElementById("sqmRedLightsBox");
    if (pmMon) {
      posEl.hidden = false;
      posEl.innerHTML =
        `🛡️ <strong>現有持股監控（${esc(pmMon.track)}軌・Stage ${pmMon.stage}）</strong>｜` +
        `成本 <strong class="mono">${fmtNum(pmMon.avg_cost)}</strong>｜` +
        `未實現 <strong class="mono ${twColorClass(pmMon.unrealized_pct)}">${fmtSigned(pmMon.unrealized_pct, "%")}</strong>（最高 ${fmtSigned(pmMon.max_favorable_pct, "%")}）｜` +
        `目前生效防守價 <strong class="mono warn">${fmtNum(pmMon.ratchet_stop_price)}</strong>（${esc(pmMon.ratchet_rule_label || "")}）｜` +
        `五大紅燈 <strong>${pmMon.red_light_count}/5</strong>`;
      if ((pmMon.red_lights || []).length) {
        rlBox.hidden = false;
        rlBox.innerHTML =
          `<div class="sub-box-title">持股高檔派發五大紅燈明細（${pmMon.red_light_count}/5）</div>` +
          `<div class="red-detail-grid">${pmMon.red_lights
            .map((rl) => {
              const ic = rl.status === true ? "🔴" : rl.status === null ? "⚪" : "🟢";
              return `<div class="red-detail-item ${rl.status === true ? "triggered" : ""}"><div><strong>${ic} ${rl.id}. ${esc(rl.name)}</strong></div><div class="muted" style="margin-top:3px;">${esc(rl.detail)}</div></div>`;
            })
            .join("")}</div>`;
      }
    }

    if (data.fetched_now) {
      // 單股補抓完完整歷史後，順手在背景更新底層當前頁面，關閉彈窗後立即看到新數據
      if (state.activeTab === "hunter") loadHunter(false);
      else if (state.activeTab === "screener") { loadMonthlyPool(); loadScreener(true); }
      else if (state.activeTab === "portfolio") loadPortfolio();
    }

    const fetchBtn = document.getElementById("sqmFetchBtn");
    if (data.needs_history_fetch) {
      fetchBtn.hidden = false;
      fetchBtn.onclick = () => openStockQuickModal(ticker, true);
    } else {
      fetchBtn.hidden = true;
    }

    // 互動 K 線圖（含成交量 + 6條均線 + 持股防守虛線 + 懸停讀數）
    const container = document.getElementById("sqmChart");
    container.innerHTML = "";
    const candles = data.candles || [];
    if (!candles.length) {
      container.innerHTML = `<div class="empty-state">本地尚無此檔歷史 K 線，請點右上角「🔄 補抓完整歷史」。</div>`;
    } else if (typeof LightweightCharts === "undefined") {
      renderSimpleCanvasChart(container, candles, ticker);
    } else {
      const chart = LightweightCharts.createChart(container, {
        width: container.clientWidth || 1040,
        height: 330,
        layout: { background: { color: "transparent" }, textColor: "#94a3b8" },
        grid: { vertLines: { color: "rgba(148,163,184,0.07)" }, horzLines: { color: "rgba(148,163,184,0.07)" } },
        rightPriceScale: { scaleMargins: { top: 0.08, bottom: 0.22 } },
      });

      const volSeries = chart.addHistogramSeries({
        priceFormat: { type: "volume" },
        priceScaleId: "",
      });
      volSeries.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
      volSeries.setData(
        candles.map((c) => ({
          time: c.time,
          value: c.volume || 0,
          color: (c.close >= c.open) ? "rgba(255, 77, 109, 0.36)" : "rgba(16, 185, 129, 0.36)",
        }))
      );

      const cs = chart.addCandlestickSeries({
        upColor: "#ff4d6d",
        downColor: "#10b981",
        borderUpColor: "#ff4d6d",
        borderDownColor: "#10b981",
        wickUpColor: "#ff4d6d",
        wickDownColor: "#10b981",
      });
      cs.setData(candles.map((c) => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close })));

      const addMA = (key, color, width = 1.4) => {
        const pts = candles.filter((c) => c[key] != null).map((c) => ({ time: c.time, value: c[key] }));
        if (!pts.length) return;
        const s = chart.addLineSeries({ color, lineWidth: width, priceLineVisible: false, lastValueVisible: false });
        s.setData(pts);
      };
      addMA("ma240", "rgba(251,146,60,0.8)", 1.6);
      addMA("ma120", "rgba(148,163,184,0.65)", 1.2);
      addMA("ma60", "#a78bfa", 1.5);
      addMA("ma20", "#c084fc", 1.4);
      addMA("ma10", "#facc15", 1.3);
      addMA("ma5", "#38bdf8", 1.2);

      const ref = data.ref_lines || {};
      const addPL = (price, title, color) => {
        if (!price) return;
        cs.createPriceLine({ price: Number(price), color, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title });
      };
      addPL(ref.avg_cost, "成本", "#38bdf8");
      addPL(ref.ratchet_stop, "棘輪防守", "#f59e0b");
      addPL(ref.hard_stop, "硬停損", "#ff4d6d");
      addPL(ref.breakeven, "保本+1.2%", "#22c55e");

      const byTime = {};
      candles.forEach((c) => { byTime[c.time] = c; });
      const ro = document.getElementById("sqmHoverReadout");
      chart.subscribeCrosshairMove((param) => {
        if (!param || !param.time || !byTime[param.time]) return;
        const c = byTime[param.time];
        ro.innerHTML =
          `<strong>${c.time}</strong> 開:${fmtNum(c.open)} 高:${fmtNum(c.high)} 低:${fmtNum(c.low)} 收:<strong class="${twColorClass(c.change_pct)}">${fmtNum(c.close)} (${fmtSigned(c.change_pct, "%")})</strong> ` +
          `量:${Number(c.volume || 0).toLocaleString()}張｜20MA:${c.ma20 ?? "-"} 60MA:${c.ma60 ?? "-"} 240MA:${c.ma240 ?? "-"}`;
      });

      chart.timeScale().fitContent();
    }

    // 分頁 1：四維體檢與防呆價位
    document.getElementById("sqmChecksList").innerHTML = (ck.checks || [])
      .map((c) => {
        const icon = c.status === "pass" ? "✅" : c.status === "fail" ? "❌" : c.status === "info" ? "📰" : "⚪";
        return `<div class="check-row"><span>${icon}</span><div><strong>${esc(c.name)}</strong><div class="muted">${esc(c.detail)}</div></div></div>`;
      })
      .join("");

    const pf = ck.preflight || {};
    const pfEl = document.getElementById("sqmPreflight");
    if (pf.max_open_price) {
      pfEl.hidden = false;
      pfEl.innerHTML = `
        <span>不追高(+4%): <strong class="warn">${fmtNum(pf.max_open_price)}</strong></span>
        <span>初始停損: <strong class="up">${fmtNum(pf.initial_stop_price)}</strong></span>
        <span>雲端保命(-10%): ${fmtNum(pf.cloud_stop_price)}</span>
        <span>處置: ${esc(pf.disposal_alert || "正常")}</span>`;
    }

    // 分頁 2：近 8 期月營收、近 10 日法人、近 4 週集保
    const revs = (data.recent_revenues || []).slice().reverse();
    document.getElementById("sqmRevTable").innerHTML = revs.length
      ? `<table class="data-table"><thead><tr><th>月份</th><th class="num">營收(億)</th><th class="num">YoY</th><th class="num">MoM</th><th class="num">累計YoY</th></tr></thead><tbody>${revs
          .map(
            (rv) => `<tr>
              <td class="mono">${esc(rv.year_month)}</td>
              <td class="num mono">${rv.revenue_thousand != null ? fmtNum(rv.revenue_thousand / 100000.0, 2) : "N/A"}</td>
              <td class="num mono ${twColorClass(rv.yoy_pct)}"><strong>${fmtSigned(rv.yoy_pct, "%")}</strong></td>
              <td class="num mono ${twColorClass(rv.mom_pct)}">${fmtSigned(rv.mom_pct, "%")}</td>
              <td class="num mono ${twColorClass(rv.cum_yoy_pct)}">${fmtSigned(rv.cum_yoy_pct, "%")}</td>
            </tr>`
          )
          .join("")}</tbody></table>`
      : `<div class="empty-state">尚無月營收快取</div>`;

    const insts = (data.recent_insts || []).slice().reverse();
    document.getElementById("sqmInstTable").innerHTML = insts.length
      ? `<table class="data-table"><thead><tr><th>日期</th><th class="num">外資</th><th class="num">投信</th><th class="num">自營</th><th class="num">合計(張)</th></tr></thead><tbody>${insts
          .map(
            (x) => `<tr>
              <td class="mono">${esc(x.trade_date)}</td>
              <td class="num mono ${twColorClass(x.foreign_lots)}">${x.foreign_lots >= 0 ? "+" : ""}${Number(x.foreign_lots).toLocaleString()}</td>
              <td class="num mono ${twColorClass(x.trust_lots)}">${x.trust_lots >= 0 ? "+" : ""}${Number(x.trust_lots).toLocaleString()}</td>
              <td class="num mono ${twColorClass(x.dealer_lots)}">${x.dealer_lots >= 0 ? "+" : ""}${Number(x.dealer_lots).toLocaleString()}</td>
              <td class="num mono ${twColorClass(x.total_lots)}"><strong>${x.total_lots >= 0 ? "+" : ""}${Number(x.total_lots).toLocaleString()}</strong></td>
            </tr>`
          )
          .join("")}</tbody></table>`
      : `<div class="empty-state">尚無三大法人紀錄（可點右上角「🔄 補抓完整歷史」）</div>`;

    const tdccs = (data.recent_tdcc || []).slice().reverse();
    document.getElementById("sqmTdccTable").innerHTML = tdccs.length
      ? `<table class="data-table"><thead><tr><th>集保日期</th><th class="num">400張以上大戶(%)</th><th class="num">10張以下散戶(%)</th><th class="num">20張以下散戶(%)</th></tr></thead><tbody>${tdccs
          .map(
            (t) => `<tr>
              <td class="mono">${esc(t.data_date)}</td>
              <td class="num mono"><strong>${t.big400_pct != null ? t.big400_pct + "%" : "N/A"}</strong></td>
              <td class="num mono">${t.retail10_pct != null ? t.retail10_pct + "%" : "N/A"}</td>
              <td class="num mono">${t.retail20_pct != null ? t.retail20_pct + "%" : "N/A"}</td>
            </tr>`
          )
          .join("")}</tbody></table>`
      : `<div class="muted" style="font-size:0.8rem;">尚無集保股權分散快取（執行「週體檢」或「同步全市場」後自動寫入）</div>`;

    // 分頁 3：新聞、PTT 與 MOPS 重訊
    const newsHtml = (sent.headline_items || [])
      .map((h) =>
        h.url
          ? `<div style="padding:3px 0;">• <a href="${esc(h.url)}" target="_blank" rel="noopener noreferrer">[${esc(h.date)}] ${esc(h.title)} ↗</a></div>`
          : `<div style="padding:3px 0;">• [${esc(h.date)}] ${esc(h.title)}</div>`
      )
      .join("");
    const pttHtml = (sent.ptt_items || [])
      .map((p) =>
        p.url
          ? `<div style="padding:3px 0;color:#c7d2fe;">• <a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">[PTT ${esc(p.date)} ${fmtPttPush(p.push)}] ${esc(p.title)} ↗</a></div>`
          : `<div style="padding:3px 0;color:#c7d2fe;">• [PTT ${esc(p.date)} ${fmtPttPush(p.push)}] ${esc(p.title)}</div>`
      )
      .join("");
    document.getElementById("sqmNewsRevs").innerHTML =
      (newsHtml || `<div class="muted">近 7 日無鉅亨新聞</div>`) +
      (pttHtml || `<div class="muted" style="margin-top:6px;">近 7 日無 PTT 股板討論</div>`);

    const mops = data.recent_mops || [];
    document.getElementById("sqmMopsList").innerHTML = mops.length
      ? mops
          .map(
            (m) => `<div style="padding:5px 0;border-bottom:1px dashed rgba(148,163,184,0.12);font-size:0.8rem;">
              <div class="muted mono">${esc(m.announce_date)} ${esc(m.announce_time || "")}｜${esc(m.clause || "")}</div>
              <div>${esc(m.subject)}</div>
            </div>`
          )
          .join("")
      : `<div class="muted" style="font-size:0.8rem;">近 30 日無 MOPS 重大訊息</div>`;

    const wpInput = document.getElementById("sqmWatchPrice");
    wpInput.value = data.watchlist_item?.watch_price || ck.watch_breakout_price || ck.latest_close || "";

    const btBtn = document.getElementById("sqmBacktestBtn");
    if (btBtn) {
      btBtn.onclick = () => {
        closeModal("stockQuickModal");
        jumpBacktestFromHunter(st.ticker || ticker);
      };
    }

    const watchBtn = document.getElementById("sqmWatchBtn");
    if (data.in_watchlist) {
      watchBtn.textContent = "★ 已在自選（點擊移除）";
      watchBtn.onclick = async () => {
        await removeWatchlist(st.ticker || ticker);
        openStockQuickModal(st.ticker || ticker, false);
      };
    } else {
      watchBtn.textContent = "⭐ 加入自選追蹤";
      watchBtn.onclick = async () => {
        const wp = Number(wpInput.value) || null;
        await quickAddWatchlist(st.ticker || ticker, wp, ck.verdict.slice(0, 24));
        openStockQuickModal(st.ticker || ticker, false);
      };
    }

    const addPosBtn = document.getElementById("sqmAddPosBtn");
    if (data.in_portfolio) {
      addPosBtn.innerHTML = `<span class="btn-shine"></span><span>✓ 已在持股清單（去編輯）</span>`;
      addPosBtn.onclick = () => {
        closeModal("stockQuickModal");
        switchTab("portfolio");
        setTimeout(() => openEditPositionModal(st.ticker || ticker), 220);
      };
    } else {
      addPosBtn.innerHTML = `<span class="btn-shine"></span><span>＋ 加入持股監控</span>`;
      addPosBtn.onclick = () => {
        closeModal("stockQuickModal");
        openAddPositionModal({
          ticker: st.ticker || ticker,
          cost: ck.latest_close || "",
          track: ck.suggested_track || "A",
        });
        if (ck.latest_low) {
          document.getElementById("pmBreakoutLow").value = ck.latest_low;
        }
      };
    }
  } catch (err) {
    document.getElementById("sqmVerdictBanner").innerHTML = `<span class="up">載入失敗：${esc(err.message)}</span>`;
  }
}

function renderSqmPriceRevChart(data) {
  const container = document.getElementById("sqmPriceRevChart");
  const ro = document.getElementById("sqmPriceRevReadout");
  if (!container) return;

  if (state.sqmPriceRevChart) {
    try { state.sqmPriceRevChart.remove(); } catch (_) {}
    state.sqmPriceRevChart = null;
  }
  container.innerHTML = "";

  const rows = data.price_rev_series || [];
  const hasRev = rows.some((r) => r.revenue_yi != null);
  const hasPrice = rows.some((r) => r.month_close != null);
  if (!rows.length || (!hasRev && !hasPrice)) {
    container.innerHTML = `<div class="empty-state">本地尚無足夠的月營收與歷史股價資料，可點右上角「🔄 補抓完整歷史」。</div>`;
    return;
  }

  const canvas = document.createElement("canvas");
  container.appendChild(canvas);

  const renderReadout = (r) => {
    if (!ro || !r) return;
    const revTxt =
      r.revenue_yi != null
        ? r.yoy_pct != null
          ? `月營收 <strong>${fmtNum(r.revenue_yi, 2)} 億</strong> (<span class="${twColorClass(r.yoy_pct)}">YoY ${fmtSigned(r.yoy_pct, "%")}</span> / MoM ${fmtSigned(r.mom_pct, "%")})`
          : `月營收 <strong>${fmtNum(r.revenue_yi, 2)} 億</strong> (<span class="muted">YoY 無前年對照</span> / MoM ${fmtSigned(r.mom_pct, "%")})`
        : `<span class="muted">月營收 尚未公布</span>`;
    const pTxt =
      r.month_close != null
        ? `月底股價 <strong style="color:#38bdf8;">${fmtNum(r.month_close, 2)} 元</strong> <span class="muted">(${esc(r.price_date || "")})</span>`
        : `<span class="muted">月底股價 N/A</span>`;
    ro.innerHTML = `<strong>${esc(r.year_month)}</strong> ｜ ${revTxt} ｜ ${pTxt}`;
  };

  const defaultRow = [...rows].reverse().find((r) => r.revenue_yi != null) || rows[rows.length - 1];
  renderReadout(defaultRow);

  // 輔助：計算乾淨刻度
  const computeNiceScale = (minVal, maxVal, tickCount = 5, forceZeroMin = false) => {
    let lo = forceZeroMin ? 0 : minVal;
    let hi = maxVal;
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) return { min: 0, max: 10, step: 2, ticks: [0, 2, 4, 6, 8, 10] };
    if (Math.abs(hi - lo) < 1e-6) {
      hi = lo === 0 ? 10 : lo * 1.2;
      if (!forceZeroMin) lo = Math.max(0, lo * 0.8);
    }
    const rawStep = (hi - lo) / Math.max(1, tickCount - 1);
    const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
    const norm = rawStep / mag;
    let niceNorm = 10;
    if (norm <= 1.0) niceNorm = 1;
    else if (norm <= 1.5) niceNorm = 1.5;
    else if (norm <= 2.0) niceNorm = 2;
    else if (norm <= 2.5) niceNorm = 2.5;
    else if (norm <= 5.0) niceNorm = 5;
    const step = niceNorm * mag;
    const niceMin = forceZeroMin ? 0 : Math.floor(lo / step) * step;
    const niceMax = Math.ceil(hi / step) * step;
    const ticks = [];
    for (let v = niceMin; v <= niceMax + step * 0.001; v += step) {
      ticks.push(Number(v.toFixed(6)));
    }
    return { min: niceMin, max: niceMax, step, ticks };
  };

  const drawTopRoundedBar = (ctx, x, y, w, h, radius) => {
    if (h <= 0 || w <= 0) return;
    const r = Math.min(radius, w / 2, h);
    ctx.beginPath();
    ctx.moveTo(x, y + h);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.lineTo(x + w - r, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h);
    ctx.closePath();
  };

  const drawRoundedRect = (ctx, x, y, w, h, r) => {
    const rr = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.lineTo(x + w - rr, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rr);
    ctx.lineTo(x + w, y + h - rr);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
    ctx.lineTo(x + rr, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - rr);
    ctx.lineTo(x, y + rr);
    ctx.quadraticCurveTo(x, y, x + rr, y);
    ctx.closePath();
  };

  // 計算雙軸數值範圍
  const revVals = rows.map((r) => r.revenue_yi).filter((v) => v != null && Number.isFinite(v));
  const priceVals = rows.map((r) => r.month_close).filter((v) => v != null && Number.isFinite(v));

  const revMaxRaw = revVals.length ? Math.max(...revVals) * 1.18 : 10;
  const revScale = computeNiceScale(0, revMaxRaw, 5, true);

  let priceScale = { min: 0, max: 100, step: 25, ticks: [0, 25, 50, 75, 100] };
  if (priceVals.length) {
    const pMinRaw = Math.min(...priceVals);
    const pMaxRaw = Math.max(...priceVals);
    const pSpan = Math.max(pMaxRaw - pMinRaw, pMaxRaw * 0.08, 1);
    priceScale = computeNiceScale(Math.max(0, pMinRaw - pSpan * 0.14), pMaxRaw + pSpan * 0.12, 5, false);
  }

  let hoveredIdx = -1;
  let lastLayout = null;

  const draw = () => {
    const width = Math.max(360, container.clientWidth || 1020);
    const height = Math.max(260, container.clientHeight || 320);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);

    if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
    }

    const ctx = canvas.getContext("2d");
    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, width, height);

    const pad = { top: 24, right: 68, bottom: 36, left: 66 };
    const plotW = Math.max(100, width - pad.left - pad.right);
    const plotH = Math.max(100, height - pad.top - pad.bottom);
    const n = rows.length;
    const slotW = plotW / n;
    const barW = Math.max(8, Math.min(34, slotW * 0.54));

    const xCenter = (i) => pad.left + (i + 0.5) * slotW;
    const yRev = (v) => pad.top + plotH * (1 - (v - revScale.min) / Math.max(1e-6, revScale.max - revScale.min));
    const yPrice = (v) => pad.top + plotH * (1 - (v - priceScale.min) / Math.max(1e-6, priceScale.max - priceScale.min));

    lastLayout = { pad, plotW, plotH, slotW, n, width, height };

    // 1. 柔和底圖背景 + 水平虛線網格
    const bgGrad = ctx.createLinearGradient(0, pad.top, 0, pad.top + plotH);
    bgGrad.addColorStop(0, "rgba(30, 41, 59, 0.24)");
    bgGrad.addColorStop(1, "rgba(15, 23, 42, 0.04)");
    ctx.fillStyle = bgGrad;
    drawRoundedRect(ctx, pad.left, pad.top, plotW, plotH, 8);
    ctx.fill();

    ctx.font = '11px "JetBrains Mono", ui-monospace, monospace';
    ctx.textBaseline = "middle";

    // 左軸網格與刻度（營收・億）
    const revDecimals = revScale.step < 1 ? 2 : 1;
    revScale.ticks.forEach((tv, idx) => {
      const y = yRev(tv);
      if (y < pad.top - 2 || y > pad.top + plotH + 2) return;
      ctx.save();
      ctx.strokeStyle = idx === 0 ? "rgba(148, 163, 184, 0.26)" : "rgba(148, 163, 184, 0.09)";
      ctx.lineWidth = 1;
      if (idx > 0) ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(pad.left + plotW, y);
      ctx.stroke();
      ctx.restore();

      if (hasRev) {
        ctx.fillStyle = "#94a3b8";
        ctx.textAlign = "right";
        ctx.fillText(`${tv.toFixed(revDecimals)}億`, pad.left - 10, y);
      }
    });

    // 右軸刻度（股價・元）
    if (hasPrice) {
      const pDecimals = priceScale.step < 1 ? 2 : priceScale.max < 50 ? 1 : 0;
      priceScale.ticks.forEach((pv) => {
        const y = yPrice(pv);
        if (y < pad.top - 2 || y > pad.top + plotH + 2) return;
        ctx.fillStyle = "rgba(125, 211, 252, 0.85)";
        ctx.textAlign = "left";
        ctx.fillText(pv.toFixed(pDecimals), pad.left + plotW + 10, y);
      });
    }

    // 2. 滑鼠懸停欄位的背景高光與虛線導引
    if (hoveredIdx >= 0 && hoveredIdx < n) {
      const hx = xCenter(hoveredIdx);
      ctx.fillStyle = "rgba(56, 189, 248, 0.065)";
      ctx.fillRect(pad.left + hoveredIdx * slotW, pad.top, slotW, plotH);

      ctx.save();
      ctx.strokeStyle = "rgba(148, 163, 184, 0.36)";
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(hx, pad.top);
      ctx.lineTo(hx, pad.top + plotH);
      ctx.stroke();
      ctx.restore();
    }

    // 3. 繪製有間距、頂部圓角＋立體漸層的月營收長條圖
    const baseY = pad.top + plotH;
    rows.forEach((r, i) => {
      if (r.revenue_yi == null) return;
      const cx = xCenter(i);
      const bx = cx - barW / 2;
      const topY = yRev(r.revenue_yi);
      const bh = Math.max(2, baseY - topY);
      const isHover = i === hoveredIdx;
      const dimOthers = hoveredIdx >= 0 && !isHover;

      let topCol, midCol, botCol, capCol, glowCol;
      if (r.yoy_pct == null) {
        // 無前年對照：質感霧藍灰漸層
        topCol = isHover ? "rgba(148, 163, 184, 0.72)" : "rgba(148, 163, 184, 0.46)";
        midCol = isHover ? "rgba(100, 116, 139, 0.44)" : "rgba(100, 116, 139, 0.26)";
        botCol = "rgba(71, 85, 105, 0.07)";
        capCol = isHover ? "#cbd5e1" : "rgba(148, 163, 184, 0.65)";
        glowCol = "rgba(148, 163, 184, 0.35)";
      } else if (r.yoy_pct >= 0) {
        // 年增：珊瑚玫瑰紅漸層
        topCol = isHover ? "rgba(255, 77, 109, 0.96)" : "rgba(255, 77, 109, 0.80)";
        midCol = isHover ? "rgba(244, 63, 94, 0.62)" : "rgba(244, 63, 94, 0.44)";
        botCol = "rgba(190, 18, 60, 0.12)";
        capCol = isHover ? "#fda4af" : "rgba(255, 117, 143, 0.85)";
        glowCol = "rgba(255, 77, 109, 0.48)";
      } else {
        // 年減：翡翠綠漸層
        topCol = isHover ? "rgba(16, 185, 129, 0.94)" : "rgba(16, 185, 129, 0.76)";
        midCol = isHover ? "rgba(16, 185, 129, 0.56)" : "rgba(16, 185, 129, 0.40)";
        botCol = "rgba(4, 120, 87, 0.10)";
        capCol = isHover ? "#6ee7b7" : "rgba(52, 211, 153, 0.82)";
        glowCol = "rgba(16, 185, 129, 0.42)";
      }

      ctx.save();
      if (dimOthers) ctx.globalAlpha = 0.68;
      if (isHover) {
        ctx.shadowColor = glowCol;
        ctx.shadowBlur = 14;
      }

      const grad = ctx.createLinearGradient(0, topY, 0, baseY);
      grad.addColorStop(0, topCol);
      grad.addColorStop(0.58, midCol);
      grad.addColorStop(1, botCol);

      drawTopRoundedBar(ctx, bx, topY, barW, bh, Math.min(6, barW * 0.28));
      ctx.fillStyle = grad;
      ctx.fill();

      // 頂部微亮邊緣增加層次感
      ctx.shadowBlur = 0;
      ctx.strokeStyle = capCol;
      ctx.lineWidth = isHover ? 1.5 : 1;
      ctx.stroke();
      ctx.restore();
    });

    // 4. 繪製發光股價折線圖（右軸）與圓形節點
    const pPts = [];
    rows.forEach((r, i) => {
      if (r.month_close != null) {
        pPts.push({ i, x: xCenter(i), y: yPrice(r.month_close), val: r.month_close });
      }
    });

    if (pPts.length) {
      // 最新收盤參考虛線＋右軸標籤
      const lastPt = pPts[pPts.length - 1];
      ctx.save();
      ctx.strokeStyle = "rgba(56, 189, 248, 0.30)";
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(pad.left, lastPt.y);
      ctx.lineTo(pad.left + plotW, lastPt.y);
      ctx.stroke();
      ctx.restore();

      // 折線本體（帶柔光）
      ctx.save();
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 2.5;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.shadowColor = "rgba(56, 189, 248, 0.5)";
      ctx.shadowBlur = 8;
      ctx.beginPath();
      pPts.forEach((pt, k) => {
        if (k === 0) ctx.moveTo(pt.x, pt.y);
        else ctx.lineTo(pt.x, pt.y);
      });
      ctx.stroke();
      ctx.restore();

      // 節點圓點
      pPts.forEach((pt) => {
        const isHover = pt.i === hoveredIdx;
        if (isHover) {
          ctx.save();
          ctx.fillStyle = "rgba(56, 189, 248, 0.24)";
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, 10, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }
        ctx.save();
        ctx.fillStyle = "#0b1222";
        ctx.strokeStyle = isHover ? "#e0f2fe" : "#38bdf8";
        ctx.lineWidth = isHover ? 2.6 : 2;
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, isHover ? 5 : 3.4, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.restore();
      });

      // 右軸最新價格膠囊標籤（沒懸停或懸停別處時顯示最新價；懸停有效價位時顯示該月價位）
      const activePricePt = pPts.find((pt) => pt.i === hoveredIdx) || lastPt;
      const pTagY = Math.max(pad.top + 9, Math.min(pad.top + plotH - 9, activePricePt.y));
      const pTagText = fmtNum(activePricePt.val, 2);
      const tagW = 58;
      const tagH = 20;
      ctx.save();
      drawRoundedRect(ctx, pad.left + plotW + 5, pTagY - tagH / 2, tagW, tagH, 5);
      ctx.fillStyle = activePricePt.i === hoveredIdx ? "#0ea5e9" : "rgba(14, 165, 233, 0.85)";
      ctx.fill();
      ctx.fillStyle = "#08101e";
      ctx.font = 'bold 11px "JetBrains Mono", ui-monospace, monospace';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(pTagText, pad.left + plotW + 5 + tagW / 2, pTagY);
      ctx.restore();
    }

    // 左軸懸停營收膠囊標籤
    if (hoveredIdx >= 0 && rows[hoveredIdx]?.revenue_yi != null) {
      const rv = rows[hoveredIdx];
      const ry = Math.max(pad.top + 9, Math.min(pad.top + plotH - 9, yRev(rv.revenue_yi)));
      const rTagText = `${rv.revenue_yi.toFixed(1)}億`;
      const tagW = 56;
      const tagH = 20;
      const badgeColor =
        rv.yoy_pct == null ? "#64748b" : rv.yoy_pct >= 0 ? "#f43f5e" : "#10b981";
      ctx.save();
      drawRoundedRect(ctx, pad.left - tagW - 5, ry - tagH / 2, tagW, tagH, 5);
      ctx.fillStyle = badgeColor;
      ctx.fill();
      ctx.fillStyle = "#ffffff";
      ctx.font = 'bold 11px "JetBrains Mono", ui-monospace, monospace';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(rTagText, pad.left - tagW / 2 - 5, ry);
      ctx.restore();
    }

    // 5. 俐落 X 軸月份刻度（25/06、26/01... 避免雜亂日期格式）
    const labelStep = n <= 12 ? 1 : n <= 20 ? 2 : 3;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    rows.forEach((r, i) => {
      const ym = String(r.year_month || "");
      const [yyyy, mm] = ym.split("-");
      const isJan = mm === "01";
      const isFirst = i === 0;
      const isLast = i === n - 1;
      const isHover = i === hoveredIdx;
      const show = isHover || isJan || isFirst || isLast || i % labelStep === 0;
      // 避免最後一個跟倒數第二個重疊，或懸停膠囊與左右相鄰月份重疊
      if (!isHover && !isLast && n - 1 - i === 1 && n > 12) return;
      if (!isHover && hoveredIdx >= 0 && Math.abs(i - hoveredIdx) === 1 && slotW < 62) return;
      if (!show) return;

      const x = xCenter(i);
      const label = isJan || isFirst ? `${(yyyy || "").slice(2)}/${mm || ""}` : `${Number(mm)}月`;
      if (isHover) {
        const pillW = 54;
        const pillH = 19;
        drawRoundedRect(ctx, x - pillW / 2, baseY + 6, pillW, pillH, 5);
        ctx.fillStyle = "#1e293b";
        ctx.fill();
        ctx.strokeStyle = "rgba(56, 189, 248, 0.55)";
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.fillStyle = "#f8fafc";
        ctx.font = 'bold 11px "JetBrains Mono", ui-monospace, monospace';
        ctx.fillText(`${(yyyy || "").slice(2)}/${mm || ""}`, x, baseY + 10);
      } else {
        ctx.fillStyle = isJan ? "#cbd5e1" : "#64748b";
        ctx.font = isJan
          ? 'bold 11px "JetBrains Mono", ui-monospace, monospace'
          : '11px "JetBrains Mono", ui-monospace, monospace';
        ctx.fillText(label, x, baseY + 10);
      }
    });

    // 6. 懸停浮動玻璃資訊卡（自動閃避邊界）
    if (hoveredIdx >= 0 && hoveredIdx < n) {
      const r = rows[hoveredIdx];
      const hx = xCenter(hoveredIdx);
      const boxW = 192;
      const boxH = 92;
      let bx = hx + 14;
      if (bx + boxW > pad.left + plotW - 4) bx = hx - boxW - 14;
      bx = Math.max(pad.left + 6, Math.min(pad.left + plotW - boxW - 6, bx));
      const by = pad.top + 8;

      ctx.save();
      ctx.shadowColor = "rgba(2, 6, 23, 0.55)";
      ctx.shadowBlur = 16;
      drawRoundedRect(ctx, bx, by, boxW, boxH, 10);
      ctx.fillStyle = "rgba(10, 17, 32, 0.92)";
      ctx.fill();
      ctx.shadowBlur = 0;
      ctx.strokeStyle = "rgba(148, 163, 184, 0.28)";
      ctx.lineWidth = 1;
      ctx.stroke();

      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillStyle = "#f8fafc";
      ctx.font = 'bold 12px "JetBrains Mono", ui-monospace, monospace';
      ctx.fillText(r.year_month || "", bx + 12, by + 17);

      ctx.font = '11px "JetBrains Mono", ui-monospace, monospace';
      const revLine = r.revenue_yi != null ? `${fmtNum(r.revenue_yi, 2)} 億` : "尚未公布";
      ctx.fillStyle = "#94a3b8";
      ctx.fillText("月營收", bx + 12, by + 38);
      ctx.textAlign = "right";
      ctx.fillStyle = "#f8fafc";
      ctx.fillText(revLine, bx + boxW - 12, by + 38);

      ctx.textAlign = "left";
      ctx.fillStyle = "#94a3b8";
      ctx.fillText("YoY / MoM", bx + 12, by + 56);
      ctx.textAlign = "right";
      const yoyColor = r.yoy_pct == null ? "#94a3b8" : r.yoy_pct >= 0 ? "#fb7185" : "#34d399";
      ctx.fillStyle = yoyColor;
      const yoyStr = r.yoy_pct != null ? fmtSigned(r.yoy_pct, "%") : "N/A";
      const momStr = r.mom_pct != null ? fmtSigned(r.mom_pct, "%") : "N/A";
      ctx.fillText(`${yoyStr} / ${momStr}`, bx + boxW - 12, by + 56);

      ctx.textAlign = "left";
      ctx.fillStyle = "#94a3b8";
      ctx.fillText("月底股價", bx + 12, by + 75);
      ctx.textAlign = "right";
      ctx.fillStyle = "#38bdf8";
      ctx.fillText(r.month_close != null ? `${fmtNum(r.month_close, 2)} 元` : "N/A", bx + boxW - 12, by + 75);
      ctx.restore();
    }

    ctx.restore();
  };

  const onMove = (ev) => {
    if (!lastLayout) return;
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const { pad, plotW, slotW, n } = lastLayout;
    if (mx < pad.left || mx > pad.left + plotW) {
      if (hoveredIdx !== -1) {
        hoveredIdx = -1;
        renderReadout(defaultRow);
        draw();
      }
      return;
    }
    const idx = Math.max(0, Math.min(n - 1, Math.floor((mx - pad.left) / slotW)));
    if (idx !== hoveredIdx) {
      hoveredIdx = idx;
      renderReadout(rows[idx]);
      draw();
    }
  };

  const onLeave = () => {
    if (hoveredIdx !== -1) {
      hoveredIdx = -1;
      renderReadout(defaultRow);
      draw();
    }
  };

  canvas.addEventListener("mousemove", onMove);
  canvas.addEventListener("mouseleave", onLeave);

  let roObs = null;
  if (typeof ResizeObserver !== "undefined") {
    roObs = new ResizeObserver(() => draw());
    roObs.observe(container);
  }

  draw();

  state.sqmPriceRevChart = {
    remove: () => {
      canvas.removeEventListener("mousemove", onMove);
      canvas.removeEventListener("mouseleave", onLeave);
      if (roObs) {
        try { roObs.disconnect(); } catch (_) {}
      }
    },
  };
}

// ==================== 6. 單支股票歷史訊號回測 ====================

function quickRunBacktest(ticker, startDate, endDate = "") {
  document.getElementById("btTicker").value = ticker;
  document.getElementById("btStartDate").value = startDate || "2023-01-01";
  document.getElementById("btEndDate").value = endDate || "";
  runSingleBacktest();
}

async function runSingleBacktest() {
  const ticker = (document.getElementById("btTicker").value || "").trim();
  const startDate = (document.getElementById("btStartDate").value || "2023-01-01").trim();
  const endDate = (document.getElementById("btEndDate").value || "").trim() || null;
  const cooldown = Number(document.getElementById("btCooldown").value || 15);
  const forceRefresh = Boolean(document.getElementById("btForceRefresh").checked);

  const loadEl = document.getElementById("btLoadingBar");
  const errEl = document.getElementById("btErrorBox");
  const btn = document.getElementById("btRunBtn");

  if (!ticker) {
    toast("請先輸入股票代碼（例如 6446、2408）", true);
    return;
  }

  errEl.hidden = true;
  loadEl.hidden = false;
  btn.disabled = true;

  try {
    const data = await apiFetch("/api/backtest/run", {
      method: "POST",
      body: JSON.stringify({
        ticker,
        start_date: startDate,
        end_date: endDate,
        cooldown_days: cooldown,
        force_refresh: forceRefresh,
      }),
    });
    state.backtest = data;
    state.btScaleMode = "auto";
    state.btTableFilter = "all";
    renderBacktestResult(data);
    toast(`✅ 完成 ${data.meta.ticker} ${data.meta.name} 歷史回測（${data.meta.eval_days} 交易日）`);
  } catch (err) {
    errEl.textContent = `回測失敗：${err.message}`;
    errEl.hidden = false;
    toast(`回測失敗：${err.message}`, true);
  } finally {
    loadEl.hidden = true;
    btn.disabled = false;
  }
}

function _btFmtPct(v, showPlus = true) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "N/A";
  const n = Number(v);
  return `${showPlus && n > 0 ? "+" : ""}${n.toFixed(1)}%`;
}

function _btLightBadge(light) {
  if (light === "GREEN") return `<span class="badge down">🟢 綠燈</span>`;
  if (light === "YELLOW") return `<span class="badge warn">🟡 黃燈</span>`;
  if (light === "RED") return `<span class="badge up">🔴 紅燈</span>`;
  return `<span class="badge">⚪ N/A</span>`;
}

function _btTypeBadge(st) {
  if (st === "early_radar") return `<span class="badge cyan">🔵 早鳥</span>`;
  if (st === "track_a") return `<span class="badge up">🔴 甲軌</span>`;
  if (st === "track_b") return `<span class="badge warn">🟠 乙軌</span>`;
  return `<span class="badge">${esc(st)}</span>`;
}

function renderBacktestResult(data) {
  const area = document.getElementById("btResultArea");
  area.hidden = false;

  const m = data.meta;
  document.getElementById("btResultTitle").textContent = `${m.ticker} ${m.name}（${m.market}${m.industry ? "・" + m.industry : ""}）`;
  document.getElementById("btResultSub").textContent =
    `有效重播區間：${m.actual_start} ～ ${m.actual_end}（${m.eval_days} 交易日｜禁區排除 ${m.forbidden_days} 日｜波段冷卻 ${m.cooldown_days} 日）`;

  const corpEl = document.getElementById("btCorpNotes");
  if (m.corporate_action_notes && m.corporate_action_notes.length) {
    corpEl.innerHTML = m.corporate_action_notes
      .map((n) => `<span class="badge warn">⚠ 未還原跳階：${esc(n)}</span>`)
      .join("");
  } else {
    corpEl.innerHTML = `<span class="badge down">✓ 區間價格連續無重大減資/除息跳階</span>`;
  }

  document.getElementById("btMissingBox").innerHTML = (m.missing_dimensions || [])
    .map((x) => `<span>• ${esc(x)}</span>`)
    .join("");

  // KPI 1: Buy & Hold
  const bhEl = document.getElementById("btKpiBh");
  bhEl.textContent = _btFmtPct(m.buy_and_hold_pct);
  bhEl.className = `kpi-value mono ${twColorClass(m.buy_and_hold_pct)}`;
  document.getElementById("btKpiRange").textContent =
    `低 ${fmtNum(m.min_price.close, 1)} (${m.min_price.date.slice(2, 7)}) → 高 ${fmtNum(m.max_price.close, 1)} (${m.max_price.date.slice(2, 7)})`;

  // KPI 2~4: By signal type
  const fillStatKpi = (st, cntId, medId, metaId) => {
    const s = (data.stats_by_type || {})[st] || {};
    document.getElementById(cntId).textContent = `${s.key_count || 0} 波 / ${s.total_days || 0} 日`;
    const medEl = document.getElementById(medId);
    medEl.textContent = s.median_max_60d != null ? `60日高 ${_btFmtPct(s.median_max_60d)}` : "0 次觸發";
    medEl.className = `kpi-value mono ${twColorClass(s.median_max_60d)}`;
    document.getElementById(metaId).innerHTML = s.key_count
      ? `曾漲≥15%：<strong>${s.hit_15_pct ?? "N/A"}%</strong>｜60日收中位：<span class="mono ${twColorClass(s.median_ret_60d)}">${_btFmtPct(s.median_ret_60d)}</span>｜跌破-15%：${s.drop_15_pct ?? "N/A"}%`
      : `本區間未觸發（策略保持空手觀望）`;
  };
  fillStatKpi("early_radar", "btKpiEarlyCnt", "btKpiEarlyMed", "btKpiEarlyMeta");
  fillStatKpi("track_a", "btKpiACnt", "btKpiAMed", "btKpiAMeta");
  fillStatKpi("track_b", "btKpiBCnt", "btKpiBMed", "btKpiBMeta");

  // 大盤燈號對照表
  const reg = data.regime_breakdown || {};
  const regRows = [
    ["GREEN", "🟢 綠燈（多頭常態 ≥ 60MA）"],
    ["YELLOW", "🟡 黃燈（破季線警戒）"],
    ["RED", "🔴 紅燈（空頭防禦 < 120MA）"],
  ]
    .map(([k, label]) => {
      const r = reg[k] || {};
      return `
        <tr>
          <td>${label}</td>
          <td class="num mono">${r.trading_days || 0} 日</td>
          <td class="num mono"><strong>${r.key_signals || 0}</strong> 次</td>
          <td class="num mono ${twColorClass(r.median_max_60d)}">${_btFmtPct(r.median_max_60d)}</td>
          <td class="num mono ${twColorClass(r.median_ret_60d)}">${_btFmtPct(r.median_ret_60d)}</td>
          <td class="num mono">${r.drop_15_pct != null ? r.drop_15_pct + "%" : "-"}</td>
        </tr>`;
    })
    .join("");
  document.getElementById("btRegimeTable").innerHTML = `
    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr>
            <th>大盤環境</th>
            <th class="num">交易日</th>
            <th class="num">代表訊號</th>
            <th class="num">60日高(中位)</th>
            <th class="num">60日收(中位)</th>
            <th class="num">重挫≥15%率</th>
          </tr>
        </thead>
        <tbody>${regRows}</tbody>
      </table>
    </div>`;

  // 阻擋原因分佈條
  const blocks = data.block_summary || [];
  document.getElementById("btBlockBars").innerHTML = blocks.length
    ? blocks
        .map(
          (b) => `
          <div class="sector-row">
            <div class="sector-row-top">
              <span>${esc(b.reason)}</span>
              <span class="mono">${b.days} 日（${b.pct}%）</span>
            </div>
            <div class="sector-bar-track">
              <div class="sector-bar-fill" style="width:${Math.min(100, b.pct)}%"></div>
            </div>
          </div>`
        )
        .join("")
    : `<div class="empty-state">無阻擋紀錄</div>`;

  // 甲軌寬鬆大波段實戰模擬表
  const wsim = data.track_a_wide_sim || {};
  const wSumEl = document.getElementById("btWideSimSummary");
  const wTblEl = document.getElementById("btWideSimTable");
  if (wSumEl && wTblEl) {
    if (wsim.trade_count > 0) {
      wSumEl.innerHTML =
        `交易 <strong>${wsim.trade_count}</strong> 筆 ｜ 勝率 <strong>${wsim.win_rate_pct}%</strong> ｜ 盈虧比 PF <strong>${wsim.profit_factor ?? "N/A"}</strong> ｜ ` +
        `累計淨報酬 <strong class="${twColorClass(wsim.cum_return_pct)}">${_btFmtPct(wsim.cum_return_pct)}</strong>`;
      wTblEl.innerHTML = `
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>#</th>
                <th>進場日 → 出場日（天數）</th>
                <th class="num">進場價 → 出場價</th>
                <th class="num">扣費淨報酬</th>
                <th class="num">持有最高浮盈</th>
                <th>棘輪出場觸發原因</th>
              </tr>
            </thead>
            <tbody>
              ${(wsim.trades || [])
                .map(
                  (t, idx) => `
                <tr class="bt-clickable-row" onclick="focusBacktestDate('${esc(t.entry_date)}')" title="點擊聚焦進場日 ${esc(t.entry_date)}">
                  <td class="mono">${idx + 1}</td>
                  <td class="mono"><strong>${esc(t.entry_date)}</strong> → ${esc(t.exit_date)} <span class="muted">(${t.hold_days}d)</span></td>
                  <td class="num mono">${fmtNum(t.entry_price)} → ${fmtNum(t.exit_price)}</td>
                  <td class="num mono ${twColorClass(t.net_return_pct)}"><strong>${_btFmtPct(t.net_return_pct)}</strong></td>
                  <td class="num mono ${twColorClass(t.max_fav_pct)}">${_btFmtPct(t.max_fav_pct)}</td>
                  <td>${esc(t.exit_reason)}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`;
    } else {
      wSumEl.textContent = "本區間 0 筆觸發（空手避開）";
      wTblEl.innerHTML = `<div class="empty-state">本區間未出現符合「甲軌寬鬆大波段黃金版（綠燈＋均額≥1億＋YoY≥15%＋RS60≥15%＋回測10MA收紅）」的進場交易。</div>`;
    }
  }

  // 更新按鈕狀態、畫圖、渲染明細表
  updateBacktestToolbarLabels();
  renderBacktestChart(data);
  setBacktestTableFilter("all");
}

function updateBacktestToolbarLabels() {
  const recLog = Boolean(state.backtest?.meta?.recommend_log_scale);
  const scaleText =
    state.btScaleMode === "auto"
      ? `座標：自動(${recLog ? "對數" : "線性"})`
      : state.btScaleMode === "log"
        ? "座標：對數"
        : "座標：線性";
  const scaleBtn = document.getElementById("btToggleScaleBtn");
  if (scaleBtn) scaleBtn.textContent = scaleText;

  const styleBtn = document.getElementById("btToggleStyleBtn");
  if (styleBtn) styleBtn.textContent = state.btChartStyle === "candle" ? "圖型：K 線" : "圖型：收盤線";
}

function toggleBacktestScale() {
  const order = ["auto", "log", "linear"];
  state.btScaleMode = order[(order.indexOf(state.btScaleMode) + 1) % order.length];
  updateBacktestToolbarLabels();
  rerenderBacktestChart();
}

function toggleBacktestChartStyle() {
  state.btChartStyle = state.btChartStyle === "line" ? "candle" : "line";
  updateBacktestToolbarLabels();
  rerenderBacktestChart();
}

function fitBacktestChart() {
  if (state.btChart) state.btChart.timeScale().fitContent();
}

function rerenderBacktestChart() {
  if (state.backtest) renderBacktestChart(state.backtest);
}

function renderBacktestChart(data) {
  const container = document.getElementById("btChartContainer");
  if (!container) return;

  if (state.btResizeObs) {
    state.btResizeObs.disconnect();
    state.btResizeObs = null;
  }
  if (state.btChart) {
    try { state.btChart.remove(); } catch (_) {}
    state.btChart = null;
  }
  container.innerHTML = "";

  const series = data.series || [];
  if (!series.length) {
    container.innerHTML = `<div class="empty-state">無可繪製之歷史價量資料</div>`;
    return;
  }

  if (typeof LightweightCharts === "undefined") {
    renderSimpleCanvasChart(
      container,
      series.map((d) => ({ time: d.d, close: d.c })),
      `${data.meta.ticker} ${data.meta.name}`
    );
    return;
  }

  const useLog =
    state.btScaleMode === "log" ||
    (state.btScaleMode === "auto" && Boolean(data.meta.recommend_log_scale));

  const chart = LightweightCharts.createChart(container, {
    width: container.clientWidth || 900,
    height: 430,
    layout: { background: { color: "transparent" }, textColor: "#94a3b8" },
    grid: {
      vertLines: { color: "rgba(148,163,184,0.07)" },
      horzLines: { color: "rgba(148,163,184,0.07)" },
    },
    rightPriceScale: {
      borderColor: "rgba(148,163,184,0.18)",
      mode: useLog
        ? LightweightCharts.PriceScaleMode.Logarithmic
        : LightweightCharts.PriceScaleMode.Normal,
      scaleMargins: { top: 0.08, bottom: 0.22 },
    },
    timeScale: {
      borderColor: "rgba(148,163,184,0.18)",
      timeVisible: false,
    },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
  });

  // 成交量柱狀圖（底部 18%）
  const volSeries = chart.addHistogramSeries({
    priceFormat: { type: "volume" },
    priceScaleId: "",
  });
  volSeries.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  volSeries.setData(
    series.map((d) => ({
      time: d.d,
      value: d.v,
      color: d.chg >= 0 ? "rgba(255, 77, 109, 0.36)" : "rgba(16, 185, 129, 0.36)",
    }))
  );

  // 均線（MA120 / MA60 / MA20）
  const addMa = (key, color, width) => {
    const s = chart.addLineSeries({
      color,
      lineWidth: width,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    s.setData(series.filter((d) => d[key] != null).map((d) => ({ time: d.d, value: d[key] })));
  };
  addMa("ma240", "rgba(251,146,60,0.75)", 1.5);
  addMa("ma120", "rgba(100,116,139,0.65)", 1);
  addMa("ma60", "rgba(167,139,250,0.8)", 1.5);
  addMa("ma20", "rgba(250,204,21,0.85)", 1.5);

  // 主價格線（收盤線或 K 線）
  let mainSeries;
  if (state.btChartStyle === "candle") {
    mainSeries = chart.addCandlestickSeries({
      upColor: "#ff4d6d",
      downColor: "#10b981",
      borderUpColor: "#ff4d6d",
      borderDownColor: "#10b981",
      wickUpColor: "#ff4d6d",
      wickDownColor: "#10b981",
    });
    mainSeries.setData(series.map((d) => ({ time: d.d, open: d.o, high: d.h, low: d.l, close: d.c })));
  } else {
    mainSeries = chart.addLineSeries({
      color: "#e2e8f0",
      lineWidth: 2.5,
      priceLineVisible: true,
    });
    mainSeries.setData(series.map((d) => ({ time: d.d, value: d.c })));
  }

  // 訊號標記（趨勢嗅探 / 早鳥 / 甲軌 / 乙軌）
  const showAwake = document.getElementById("btShowAwake")?.checked !== false;
  const showEarly = document.getElementById("btShowEarly")?.checked !== false;
  const showA = document.getElementById("btShowA")?.checked !== false;
  const showB = document.getElementById("btShowB")?.checked !== false;

  const sigByDate = {};
  (data.key_signals || []).forEach((s) => {
    if (!sigByDate[s.trade_date]) sigByDate[s.trade_date] = [];
    sigByDate[s.trade_date].push(s);
  });

  const markers = [];
  if (showAwake) {
    (data.awakening_signals || []).forEach((a) => {
      markers.push({
        time: a.trade_date,
        position: "belowBar",
        color: "#22c55e",
        shape: "arrowUp",
        text: `★甦醒(${a.vol_ratio}x)`,
      });
    });
  }
  (data.key_signals || []).forEach((s) => {
    if (s.signal_type === "early_radar" && !showEarly) return;
    if (s.signal_type === "track_a" && !showA) return;
    if (s.signal_type === "track_b" && !showB) return;

    const warn = s.high_level_warning || s.high_margin_warning ? "⚠" : "";
    if (s.signal_type === "early_radar") {
      markers.push({
        time: s.trade_date,
        position: "belowBar",
        color: "#38bdf8",
        shape: "circle",
        text: `早鳥${warn}`,
      });
    } else if (s.signal_type === "track_a") {
      markers.push({
        time: s.trade_date,
        position: "belowBar",
        color: "#f43f5e",
        shape: "arrowUp",
        text: `甲軌${warn}`,
      });
    } else if (s.signal_type === "track_b") {
      markers.push({
        time: s.trade_date,
        position: "aboveBar",
        color: "#f59e0b",
        shape: "square",
        text: `乙軌${warn}`,
      });
    }
  });
  markers.sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
  mainSeries.setMarkers(markers);

  // 懸停數值列
  const byDate = {};
  series.forEach((d) => { byDate[d.d] = d; });
  const readout = document.getElementById("btHoverReadout");
  chart.subscribeCrosshairMove((param) => {
    if (!param || !param.time || !byDate[param.time]) return;
    const d = byDate[param.time];
    const lightTxt = d.light === "GREEN" ? "🟢綠燈" : d.light === "YELLOW" ? "🟡黃燈" : d.light === "RED" ? "🔴紅燈" : "⚪";
    const sigs = sigByDate[d.d] || [];
    const sigStr = sigs.length
      ? " ｜ 訊號：" + sigs.map((x) => `${x.signal_type === "early_radar" ? "🔵早鳥" : x.signal_type === "track_a" ? "🔴甲軌" : "🟠乙軌"}(${x.pattern})`).join("、")
      : "";
    readout.innerHTML =
      `<strong>${d.d}</strong> ${lightTxt} ｜ 收 <strong class="${twColorClass(d.chg)}">${fmtNum(d.c, 2)} (${_btFmtPct(d.chg)})</strong> ｜ ` +
      `量 ${Number(d.v).toLocaleString()}張 ｜ MA20:${d.ma20 ?? "-"} MA60:${d.ma60 ?? "-"} MA120:${d.ma120 ?? "-"}${esc(sigStr)}`;
  });

  chart.timeScale().fitContent();
  state.btChart = chart;

  if (typeof ResizeObserver !== "undefined") {
    const obs = new ResizeObserver(() => {
      if (state.btChart && container.clientWidth > 100) {
        state.btChart.applyOptions({ width: container.clientWidth });
      }
    });
    obs.observe(container);
    state.btResizeObs = obs;
  }
}

function focusBacktestDate(tradeDate) {
  if (!state.btChart || !state.backtest) return;
  const series = state.backtest.series || [];
  const idx = series.findIndex((d) => d.d === tradeDate);
  if (idx < 0) return;
  const fromIdx = Math.max(0, idx - 45);
  const toIdx = Math.min(series.length - 1, idx + 75);
  state.btChart.timeScale().setVisibleRange({
    from: series[fromIdx].d,
    to: series[toIdx].d,
  });
  document.getElementById("btChartContainer")?.scrollIntoView({ behavior: "smooth", block: "center" });
}

function setBacktestTableFilter(type) {
  state.btTableFilter = type;
  document.querySelectorAll(".bt-type-filter").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.btype === type);
  });
  renderBacktestSignalsTable();
}

function renderBacktestSignalsTable() {
  const tbody = document.getElementById("btSignalsTbody");
  const subEl = document.getElementById("btSignalTableSub");
  if (!tbody || !state.backtest) return;

  const all = state.backtest.key_signals || [];
  const filtered = state.btTableFilter === "all"
    ? all
    : all.filter((s) => s.signal_type === state.btTableFilter);

  subEl.textContent = `顯示 ${filtered.length} / ${all.length} 筆代表性波段訊號（${state.backtest.meta.cooldown_days} 日冷卻去重）`;

  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty-state">本篩選條件下無訊號觸發（策略保持空手觀望）</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((s) => {
      const warns = (s.risk_warnings || [])
        .map((w) => `<span class="badge warn" style="margin-top:3px;display:inline-block;">${esc(w)}</span>`)
        .join(" ");
      return `
        <tr class="bt-clickable-row" onclick="focusBacktestDate('${esc(s.trade_date)}')" title="點擊將圖表聚焦至 ${esc(s.trade_date)}">
          <td class="mono"><strong>${esc(s.trade_date)}</strong></td>
          <td>${_btLightBadge(s.taiex_light)}</td>
          <td>${_btTypeBadge(s.signal_type)}</td>
          <td class="num mono">${fmtNum(s.close, 2)} <span class="${twColorClass(s.change_pct)}">(${_btFmtPct(s.change_pct)})</span></td>
          <td class="num mono ${twColorClass(s.rev_yoy)}">${_btFmtPct(s.rev_yoy)}</td>
          <td class="num mono">${s.margin_usage_pct != null ? s.margin_usage_pct.toFixed(1) + "%" : "N/A"}</td>
          <td>
            <div>${esc(s.pattern)}</div>
            <div class="muted" style="font-size:0.75rem;">${esc(s.inst_summary || "")}</div>
            ${warns ? `<div>${warns}</div>` : ""}
          </td>
          <td class="num mono ${twColorClass(s.max_20d)}">${_btFmtPct(s.max_20d)}</td>
          <td class="num mono ${twColorClass(s.max_60d)}"><strong>${_btFmtPct(s.max_60d)}</strong></td>
          <td class="num mono ${twColorClass(s.ret_60d)}">${_btFmtPct(s.ret_60d)}</td>
        </tr>`;
    })
    .join("");
}


// ==================== 8. 趨勢嗅探（TW Trend Sniffer） ====================

function jumpBacktestFromHunter(ticker) {
  switchTab("backtest");
  quickRunBacktest(ticker, "2023-01-01", "");
}

async function loadHunter(forceUs = false) {
  const metaEl = document.getElementById("hunterMetaLine");
  if (metaEl) metaEl.textContent = forceUs ? "正在更新美股領先對標池與冷門甦醒雷達..." : "載入趨勢嗅探資料中...";
  try {
    const data = await apiFetch(`/api/hunter?force_us=${forceUs ? "true" : "false"}`);
    state.hunter = data;
    renderHunter(data);
    if (forceUs) {
      flashTabRefreshed("hunter");
      toast("✅ 已更新美股領先對標池與冷門甦醒雷達，畫面已自動刷新");
    }
  } catch (err) {
    if (metaEl) metaEl.textContent = `載入失敗：${err.message}`;
    toast(`載入趨勢嗅探失敗：${err.message}`, true);
  }
}

async function runHunterAiResearch() {
  const btn = document.getElementById("hunterAiBtn");
  const bar = document.getElementById("hunterAiStatusBar");
  const provider = document.getElementById("quickAiProvider")?.value || null;
  const model = (document.getElementById("quickAiModel")?.value || "").trim() || null;

  if (btn) btn.disabled = true;
  if (bar) {
    bar.hidden = false;
    bar.className = "notice-box";
    bar.textContent = "🤖 正在啟動 Gemini 聯網搜尋（Google Search Grounding），查核最新上游報價、美股巨頭法說與台股 6–8 條主線純度，約需 40–150 秒，請稍候...";
  }
  try {
    const data = await apiFetch("/api/hunter/ai-research", {
      method: "POST",
      body: JSON.stringify({ ai_provider: provider, ai_model: model, force_us: false }),
    });
    state.hunter = data;
    renderHunter(data);
    const aiR = data.ai_research || {};
    const aiErr = aiR.last_error || (String(aiR.status || "").includes("失敗") ? aiR.status : "");
    const hasThemes = (aiR.themes || []).length > 0;
    if (aiErr) {
      if (bar) {
        bar.hidden = false;
        bar.className = "notice-box error";
        bar.innerHTML = `❌ <strong>AI 聯網查證未完成</strong>：${esc(aiErr)}${hasThemes ? "（已保留前次成功查證結果）" : ""}`;
      }
      toast(`AI 聯網查證未完成：${aiErr.slice(0, 60)}`, true);
    } else {
      const aiSt = aiR.status || "完成";
      if (bar) {
        bar.hidden = false;
        bar.className = "notice-box";
        bar.innerHTML = `✅ <strong>AI 聯網深度查證完成</strong>（${esc(aiSt)}｜更新 ${(aiR.themes || []).length} 條主線）— 已於 ${nowTimeStr()} 自動更新頁面五關檢定分數、報價查核與備忘錄！`;
      }
      flashTabRefreshed("hunter");
      // 同步刷新大盤與歷史報告清單，確保跨頁資料一致
      loadDashboard();
      toast("✅ 趨勢嗅探 AI 聯網深度查證完成，已自動更新頁面");
    }
  } catch (err) {
    if (bar) {
      bar.className = "notice-box error";
      bar.textContent = `❌ AI 聯網查證失敗：${err.message}`;
    }
    toast(`AI 聯網查證失敗：${err.message}`, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderHunter(data) {
  const cards = data.theme_cards || [];
  const awake = data.awakening_stocks || [];
  const aiR = data.ai_research || null;
  const reg = data.market_regime || {};

  const cntThemes = document.getElementById("cntHunterThemes");
  if (cntThemes) cntThemes.textContent = cards.length;
  const cntAwake = document.getElementById("cntHunterAwake");
  if (cntAwake) cntAwake.textContent = data.awakening_total ?? awake.length;
  const redLeaders = data.red_light_leaders || [];
  const cntRed = document.getElementById("cntHunterRed");
  if (cntRed) cntRed.textContent = data.red_light_leaders_total ?? redLeaders.length;

  const metaEl = document.getElementById("hunterMetaLine");
  if (metaEl) {
    const aiTag = aiR?.updated_at ? `｜AI聯網：${aiR.updated_at}` : "｜AI聯網：尚未執行（點右側啟動）";
    metaEl.textContent = `台股資料日 ${data.trade_date || "N/A"}｜${reg.light_label || ""}｜美股更新 ${data.us_peers_updated_at || "N/A"}${aiTag}`;
  }
  const stBar = document.getElementById("hunterAiStatusBar");
  if (stBar && aiR) {
    const aiErr = aiR.last_error || (String(aiR.status || "").includes("失敗") ? aiR.status : "");
    if (aiErr) {
      stBar.hidden = false;
      stBar.className = "notice-box error";
      stBar.innerHTML = `⚠️ <strong>最近一次 AI 聯網查證異常</strong>：${esc(aiErr)}`;
    }
  }

  // ---- 1. 五關真偽檢定主線卡 ----
  const cardsEl = document.getElementById("hunterThemeCards");
  if (cardsEl) {
    if (!cards.length) {
      cardsEl.innerHTML = `<div class="empty-state">尚無主線資料，請先點右上角「同步全市場」或「完整同步＋產出週報」。</div>`;
    } else {
      cardsEl.innerHTML = cards
        .map((c) => {
          const sc = c.scores || {};
          const us = c.us_peers || {};
          const ft = c.forum_temp || {};
          const isVeto = Boolean(c.ai_false_catalyst_veto || c.tier_code === "VETO");
          const isDowngraded = Boolean(c.ai_downgraded);
          const dTier = Number(c.ai_driver_tier || 0);
          const tierCls = isVeto
            ? "tier-veto"
            : c.tier_code === "CORE"
              ? "tier-core"
              : c.tier_code === "WATCH"
                ? "tier-watch"
                : "";
          const ringCls = isVeto
            ? "veto"
            : c.tier_code === "CORE"
              ? "core"
              : c.tier_code === "WATCH"
                ? "watch"
                : "";
          const tierBadgeCls = isVeto
            ? "up"
            : c.tier_code === "CORE"
              ? "warn"
              : c.tier_code === "WATCH"
                ? "cyan"
                : "";
          const driverTierBadge =
            dTier === 1
              ? `<span class="badge down">一級結構</span>`
              : dTier === 2
                ? `<span class="badge cyan">二級轉型</span>`
                : dTier === 3 && !isVeto
                  ? `<span class="badge warn">三級純題材</span>`
                  : "";
          const forumCls = ft.stage_code === "OVERHEAT" ? "up" : ft.stage_code === "SEED" ? "down" : "cyan";

          const gateBox = (lbl, val, max) => `
            <div class="hunter-gate-box">
              <div style="display:flex;justify-content:space-between;">
                <span class="muted">${lbl}</span>
                <strong class="mono">${val}/${max}</strong>
              </div>
              <div class="hunter-gate-bar">
                <div class="hunter-gate-fill" style="width:${Math.min(100, Math.round((val / max) * 100))}%"></div>
              </div>
            </div>`;

          const leadersHtml = (c.leaders || []).length
            ? (c.leaders || [])
                .slice(0, 3)
                .map(
                  (l) => `
                <div class="hunter-leader-row">
                  <div>
                    ${stockClickBtn(l.ticker, l.name)}
                    ${l.is_awakening ? `<span class="badge down" style="font-size:0.68rem;">★甦醒</span>` : ""}
                    <span class="muted mono" style="font-size:0.74rem;">RS60:${l.rs60_pct != null ? (l.rs60_pct >= 0 ? "+" : "") + l.rs60_pct + "%" : "N/A"}｜量${l.vol_ratio_5_60}x｜${esc(l.rev_tag)}</span>
                  </div>
                  <div style="display:flex;gap:4px;flex-shrink:0;">
                    <button class="uiverse-btn-mini" onclick="jumpBacktestFromHunter('${esc(l.ticker)}')">◷</button>
                    <button class="uiverse-btn-mini" onclick="quickAddFromCandidate('${esc(l.ticker)}', ${l.close || 0}, 'H')" title="以趨勢嗅探(H軌)加入持股">＋H軌</button>
                  </div>
                </div>`
                )
                .join("")
            : `<div class="muted" style="font-size:0.78rem;">該題材成分股尚未補齊 60 日歷史（點「完整同步＋產出週報」可自動補齊）</div>`;

          const gateAlertHtml = c.ai_gate_note
            ? `<div class="hunter-gate-alert ${isVeto ? "veto" : "downgrade"}">${isVeto ? "🚫 " : "⬇️ "}${esc(c.ai_gate_note)}</div>`
            : "";

          const aiNoteBlock =
            c.ai_quote_check || c.ai_purity_note || c.driver_note || c.ai_gate_note
              ? `<div class="hunter-ai-note">
                  ${gateAlertHtml}
                  <div><strong>驅動來源（${esc(c.driver_source)}）：</strong>${esc(c.driver_note || "-")}</div>
                  ${c.ai_quote_check ? `<div style="margin-top:3px;"><strong>報價／CapEx 查核：</strong>${esc(c.ai_quote_check)}</div>` : ""}
                  ${c.ai_purity_note ? `<div style="margin-top:3px;"><strong>真龍頭純度：</strong>${esc(c.ai_purity_note)}</div>` : ""}
                  ${c.ai_risk_note ? `<div class="warn" style="margin-top:3px;"><strong>風險警訊：</strong>${esc(c.ai_risk_note)}</div>` : ""}
                 </div>`
              : "";

          const rawSub =
            isDowngraded && c.raw_total_score != null && Number(c.raw_total_score) > Number(c.total_score)
              ? `<div style="font-size:0.64rem;color:#fca5a5;margin-top:1px;">原${c.raw_total_score}→降</div>`
              : "";

          return `
            <div class="hunter-card ${tierCls}">
              <div class="hunter-card-head">
                <div>
                  <div style="font-size:1.1rem;font-weight:700;">${esc(c.theme_name)}</div>
                  <div style="display:flex;gap:5px;flex-wrap:wrap;margin-top:5px;">
                    <span class="badge ${tierBadgeCls}">${esc(c.tier_label)}</span>
                    ${driverTierBadge}
                    <span class="badge">${esc(us.status || "美股 N/A")}</span>
                    <span class="badge ${forumCls}">${esc(ft.stage_label || "🧊 冷清")}</span>
                  </div>
                </div>
                <div class="hunter-score-ring ${ringCls}">
                  <div class="hunter-score-num mono">${c.total_score}</div>
                  <div style="font-size:0.68rem;">/ 100分</div>
                  ${rawSub}
                </div>
              </div>

              <div class="hunter-gates">
                ${gateBox("1.驅動", sc.driver_25 ?? 0, 25)}
                ${gateBox("2.美股", sc.external_20 ?? 0, 20)}
                ${gateBox("3.共振", sc.resonance_20 ?? 0, 20)}
                ${gateBox("4.營收拐點", sc.rev2nd_15 ?? 0, 15)}
                ${gateBox("5.籌碼溫度", sc.chips_forum_20 ?? 0, 20)}
              </div>

              <div class="muted mono" style="font-size:0.76rem;display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;">
                <span>台股甦醒 ${c.awake_count} 檔 / 強勢 ${c.strong_count} 檔（已快取 ${c.member_cached}/${c.member_total}）</span>
                <span>20日法人：${c.net_ft_20d_lots >= 0 ? "+" : ""}${Number(c.net_ft_20d_lots || 0).toLocaleString()}張</span>
              </div>

              ${aiNoteBlock}

              <div style="display:flex;flex-direction:column;gap:5px;">
                <div class="muted" style="font-size:0.74rem;font-weight:600;">主線領頭羊（點 ◷ 回測｜＋H軌長波段建倉）</div>
                ${leadersHtml}
              </div>
            </div>`;
        })
        .join("");
    }
  }

  // ---- 2. 美股領先對標池 ----
  const usGrid = document.getElementById("hunterUsGrid");
  const usUpd = document.getElementById("hunterUsUpdated");
  if (usUpd && data.us_peers_updated_at) {
    usUpd.textContent = `最後更新：${data.us_peers_updated_at}（6 小時自動快取；可隨時手動重抓）`;
  }
  if (usGrid) {
    const entries = Object.values(data.us_peers_by_theme || {});
    entries.sort((a, b) => (b.us_score_20 || 0) - (a.us_score_20 || 0));
    usGrid.innerHTML = entries.length
      ? entries
          .map(
            (t) => `
          <div class="us-peer-card">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
              <strong>${esc(t.theme_name)}</strong>
              <span class="badge ${t.status_code === "STRONG" ? "up" : t.status_code === "WARMING" ? "cyan" : ""}">${esc(t.status)} (${t.us_score_20}/20)</span>
            </div>
            <div class="muted mono" style="font-size:0.75rem;margin-bottom:8px;">
              均20日 <strong class="${twColorClass(t.avg_ret_20d)}">${fmtSigned(t.avg_ret_20d, "%")}</strong>｜均60日 <strong class="${twColorClass(t.avg_ret_60d)}">${fmtSigned(t.avg_ret_60d, "%")}</strong>｜站200MA ${t.pct_above_200ma ?? "N/A"}%
            </div>
            ${(t.peers || [])
              .map((p) =>
                p.ok
                  ? `<div class="us-peer-item mono">
                      <span><strong>${esc(p.symbol)}</strong> <span class="muted">${esc(p.name)}</span></span>
                      <span>${fmtNum(p.close)} <span class="${twColorClass(p.ret_20d_pct)}">20d:${fmtSigned(p.ret_20d_pct, "%")}</span> ${p.above_200ma ? "🟢" : "⚪"}</span>
                     </div>`
                  : `<div class="us-peer-item muted"><span>${esc(p.symbol)} ${esc(p.name)}</span><span>N/A</span></div>`
              )
              .join("")}
          </div>`
          )
          .join("")
      : `<div class="empty-state">尚未抓到美股對標資料</div>`;
  }

  // ---- 3. 雙層抗雜訊「冷門甦醒雷達」----
  const dynEl = document.getElementById("hunterDynamicClusters");
  if (dynEl) {
    const dcs = data.dynamic_clusters || [];
    dynEl.innerHTML = dcs.length
      ? `<div class="notice-box" style="border-color:rgba(250,204,21,0.45);">
          💡 <strong>偵測到表外新興吸金產業聚落（已排除牛皮防禦業）：</strong>
          ${dcs
            .map(
              (dc) =>
                `<span style="margin-left:8px;"><strong>${esc(dc.sector)}</strong>(${dc.count}檔：${dc.stocks.map((x) => stockClickBtn(x.ticker, x.name)).join("、")})</span>`
            )
            .join("｜")}
         </div>`
      : "";
  }

  const sumAw = data.awakening_summary || {
    gold: awake.filter((x) => x.awake_tier === "GOLD").length,
    turnaround: awake.filter((x) => x.awake_tier === "TURNAROUND").length,
    curated: awake.filter((x) => x.awake_tier === "GOLD" || x.awake_tier === "TURNAROUND").length,
    raw: awake.filter((x) => !x.awake_tier || x.awake_tier === "RAW").length,
    market_is_green: (data.market_regime || {}).light_code === "GREEN",
  };
  const setTxt = (id, v) => {
    const el = document.getElementById(id);
    if (el) el.textContent = v;
  };
  setTxt("cntAwakeCurated", sumAw.curated);
  setTxt("cntAwakeGold", sumAw.gold);
  setTxt("cntAwakeTurn", sumAw.turnaround);
  setTxt("cntAwakeAll", awake.length);

  // 若尚無使用者手動選擇分頁，有精選時預設顯示「雙層精選」，否則自動展開「全部觀察」並附說明
  if (!state.hunterAwakeTierUserChosen) {
    state.hunterAwakeTier = sumAw.curated > 0 ? "curated" : "ALL";
  }
  renderHunterAwakeningList();

  // ---- 3.5 紅燈抗跌領頭羊備戰池 ----
  const redEl = document.getElementById("hunterRedLeadersTable");
  if (redEl) {
    if (!redLeaders.length) {
      redEl.innerHTML = `<div class="empty-state">目前本地快取中尚無同時符合「守年線＋守季線＋RS60 ≥ +15%＋均額 ≥ 1 億＋20日法人買超＋距年線 ≤ 35%」的抗跌領頭羊。</div>`;
    } else {
      redEl.innerHTML = `
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>標的</th>
                <th>主線 / 產業</th>
                <th class="num">現價（日漲跌）</th>
                <th class="num">RS60</th>
                <th class="num">距年線 / 防追高區間</th>
                <th class="num">20日均額</th>
                <th class="num">20日法人(張)</th>
                <th>營收拐點</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              ${redLeaders
                .map(
                  (s) => `
                <tr>
                  <td>${stockClickBtn(s.ticker, s.name)}</td>
                  <td>${(s.themes || []).map((t) => `<span class="badge cyan">${esc(t)}</span>`).join(" ") || `<span class="badge">${esc(s.sector || "-")}</span>`}</td>
                  <td class="num mono">${fmtNum(s.close)} <span class="${twColorClass(s.change_pct)}">(${fmtSigned(s.change_pct, "%")})</span></td>
                  <td class="num mono up"><strong>${fmtSigned(s.rs60_pct, "%")}</strong></td>
                  <td class="num mono">+${fmtNum(s.dist_anchor_pct, 1)}% <span class="badge ${s.is_golden_zone ? "up" : "warn"}" style="margin-left:4px;">${esc(s.chase_zone_label || "")}</span></td>
                  <td class="num mono">${fmtNum(s.val20_yi, 1)}億</td>
                  <td class="num mono up">+${Number(s.ft_20d_lots || 0).toLocaleString()}</td>
                  <td>${esc(s.rev_tag || "-")}</td>
                  <td>
                    <div style="display:flex;gap:4px;">
                      <button class="uiverse-btn-mini" onclick="jumpBacktestFromHunter('${esc(s.ticker)}')">◷ 回測</button>
                      <button class="uiverse-btn-mini" onclick="quickAddWatchlist('${esc(s.ticker)}', ${s.close}, '紅燈抗跌備戰')">⭐ 追蹤</button>
                      <button class="uiverse-btn-mini" onclick="quickAddFromCandidate('${esc(s.ticker)}', ${s.close}, 'H')">＋H軌</button>
                    </div>
                  </td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`;
    }
  }

  // ---- 4. AI 聯網深度研究備忘錄 ＋ 來源 URL ＋ 主題日誌 ----
  const aiMetaEl = document.getElementById("hunterAiMemoMeta");
  const aiMdEl = document.getElementById("hunterAiMarkdown");
  const aiSrcEl = document.getElementById("hunterAiSources");
  if (aiR && aiR.markdown) {
    if (aiMetaEl) aiMetaEl.textContent = `產出時間：${aiR.updated_at || ""}｜引擎：${aiR.status || aiR.provider || ""}`;
    if (aiMdEl) aiMdEl.innerHTML = simpleMarkdownToHtml(aiR.markdown);
    if (aiSrcEl) {
      const srcs = aiR.sources || [];
      const em = aiR.emerging_themes || [];
      const emHtml = em.length
        ? `<div class="sub-box" style="margin-bottom:12px;">
            <div class="sub-box-title">🆕 AI 聯網發掘之表外新興潛力主線</div>
            ${em
              .map(
                (e) =>
                  `<div style="font-size:0.82rem;margin-top:6px;"><strong>• ${esc(e.name)}</strong>：${esc(e.reason)} ${(e.tickers || []).map((t) => `<button class="ticker-link" onclick="openStockQuickModal('${esc(t)}')">${esc(t)}</button>`).join(" ")}</div>`
              )
              .join("")}
           </div>`
        : "";
      const srcHtml = srcs.length
        ? `<div class="sub-box">
            <div class="sub-box-title">🔗 Google Search Grounding 查證原始來源（共 ${srcs.length} 筆）</div>
            <div style="display:flex;flex-direction:column;gap:4px;margin-top:6px;font-size:0.79rem;">
              ${srcs
                .slice(0, 15)
                .map((s) => `<div>• <a href="${esc(s.uri)}" target="_blank" rel="noopener noreferrer">${esc(s.title)} ↗</a></div>`)
                .join("")}
            </div>
           </div>`
        : "";
      aiSrcEl.innerHTML = emHtml + srcHtml;
    }
  }

  const journalEl = document.getElementById("hunterJournalList");
  if (journalEl) {
    const jList = data.journal || [];
    journalEl.innerHTML = jList.length
      ? jList
          .map(
            (j) => `
          <div class="sub-box" style="margin-bottom:10px;">
            <div style="display:flex;justify-content:space-between;font-size:0.8rem;margin-bottom:6px;">
              <strong class="mono">${esc(j.date)}</strong>
              <span class="muted">大盤 ${esc(j.taiex_light)} ${j.has_ai_search ? "｜🤖已聯網" : ""}</span>
            </div>
            ${(j.top_themes || [])
              .map(
                (t, idx) =>
                  `<div style="font-size:0.78rem;padding:2px 0;">${idx + 1}. <strong>${esc(t.theme_name)}</strong> (${t.score}分) <span class="muted">${esc((t.leaders || []).join("、"))}</span></div>`
              )
              .join("")}
          </div>`
          )
          .join("")
      : `<div class="empty-state">尚未有主題日誌紀錄，首次執行「🤖 AI 聯網深度查證」後將自動建立每週追蹤紀錄。</div>`;
  }
}

function setHunterAwakeTier(tier) {
  state.hunterAwakeTier = tier;
  state.hunterAwakeTierUserChosen = true;
  renderHunterAwakeningList();
}

function renderHunterAwakeningList() {
  const data = state.hunter;
  const awakeEl = document.getElementById("hunterAwakeningTable");
  const bannerEl = document.getElementById("hunterAwakeBanner");
  if (!awakeEl || !data) return;

  const awake = data.awakening_stocks || [];
  const tier = state.hunterAwakeTier || "curated";
  const regime = data.market_regime || {};
  const isGreen = regime.light_code === "GREEN";

  document.querySelectorAll("#hunterAwakeFilter .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tier === tier);
  });

  const filtered = awake.filter((s) => {
    const t = s.awake_tier || "RAW";
    if (tier === "curated") return t === "GOLD" || t === "TURNAROUND";
    if (tier === "GOLD") return t === "GOLD";
    if (tier === "TURNAROUND") return t === "TURNAROUND";
    return true;
  });

  if (bannerEl) {
    if (!isGreen) {
      bannerEl.hidden = false;
      bannerEl.style.borderColor = "rgba(244, 63, 94, 0.45)";
      bannerEl.innerHTML = `🛡️ <strong>大盤目前為 ${esc(regime.light_label || "非綠燈")}</strong>：雙層精選（🔥黃金共振／🌱拐點早鳥）自動進入空頭防禦靜默模式，降低逆勢假突破風險。下方為「一般觀察名單」並標示各檔未入精選的原因。`;
    } else if (tier === "ALL" && awake.some((x) => x.awake_tier === "GOLD" || x.awake_tier === "TURNAROUND")) {
      bannerEl.hidden = false;
      bannerEl.style.borderColor = "rgba(56, 189, 248, 0.35)";
      bannerEl.innerHTML = `ℹ️ 目前已展開全市場一般觀察（含單股無共振或牛皮防禦業），建議優先聚焦 <strong>🔥 黃金共振</strong> 與 <strong>🌱 拐點早鳥</strong>。`;
    } else {
      bannerEl.hidden = true;
    }
  }

  if (!filtered.length) {
    awakeEl.innerHTML = `<div class="empty-state">${
      awake.length
        ? `目前此分級下沒有符合標的（可切換「⚪ 展開全部觀察 (${awake.length})」檢視單股甦醒與擋掉原因）。`
        : `目前本地快取尚無符合「剛站上年線＋5日/60日量比≥1.8x＋法人買超」的甦醒個股（可先執行「完整同步＋產出週報」補齊歷史）。`
    }</div>`;
    return;
  }

  const tierBadge = (s) => {
    const t = s.awake_tier || "RAW";
    const czHtml = s.chase_zone_label
      ? `<div style="margin-top:3px;"><span class="badge ${s.is_golden_zone ? "cyan" : "warn"}" style="font-size:0.68rem;">${esc(s.chase_zone_label)}</span></div>`
      : "";
    if (t === "GOLD") return `<span class="badge up">🔥 黃金共振</span>${czHtml}`;
    if (t === "TURNAROUND") return `<span class="badge warn">🌱 拐點早鳥</span>${czHtml}`;
    const reasons = (s.filter_blockers || []).slice(0, 2).join("・");
    return `<span class="badge">⚪ 一般觀察</span>${czHtml}${reasons ? `<div class="muted" style="font-size:0.7rem;margin-top:2px;">擋：${esc(reasons)}</div>` : ""}`;
  };

  awakeEl.innerHTML = `
    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr>
            <th>嗅探分級</th>
            <th>標的</th>
            <th>所屬題材 / 產業</th>
            <th class="num">收盤（日漲跌）</th>
            <th class="num">距年線</th>
            <th class="num">5日/60日量比</th>
            <th class="num">RS60</th>
            <th class="num">20日法人(張)</th>
            <th>營收二階拐點</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          ${filtered
            .map(
              (s) => `
            <tr>
              <td>${tierBadge(s)}</td>
              <td>${stockClickBtn(s.ticker, s.name)}</td>
              <td>
                ${(s.themes || []).map((t) => `<span class="badge cyan">${esc(t)}</span>`).join(" ") || `<span class="badge">${esc(s.sector || "-")}</span>`}
                ${Number(s.group_awake_count || 0) >= 2 ? `<div class="muted" style="font-size:0.7rem;margin-top:2px;">同族共振 ${s.group_awake_count} 檔</div>` : ""}
              </td>
              <td class="num mono">${fmtNum(s.close)} <span class="${twColorClass(s.change_pct)}">(${fmtSigned(s.change_pct, "%")})</span></td>
              <td class="num mono">+${fmtNum(s.dist_anchor_pct, 1)}% <span class="muted" style="font-size:0.7rem;">(${esc(s.anchor_label)})</span></td>
              <td class="num mono"><strong class="up">${s.vol_ratio_5_60}x</strong> <span class="muted">(${s.val5_yi}億)</span></td>
              <td class="num mono ${twColorClass(s.rs60_pct)}">${fmtSigned(s.rs60_pct, "%")}</td>
              <td class="num mono ${twColorClass(s.ft_20d_lots)}">${s.ft_20d_lots >= 0 ? "+" : ""}${Number(s.ft_20d_lots || 0).toLocaleString()}</td>
              <td>${esc(s.rev_tag)}</td>
              <td>
                <div style="display:flex;gap:4px;">
                  <button class="uiverse-btn-mini" onclick="jumpBacktestFromHunter('${esc(s.ticker)}')">◷ 回測</button>
                  <button class="uiverse-btn-mini" onclick="quickAddWatchlist('${esc(s.ticker)}', ${s.close}, '趨勢嗅探年線甦醒')">⭐</button>
                  <button class="uiverse-btn-mini" onclick="quickAddFromCandidate('${esc(s.ticker)}', ${s.close}, 'H')">＋H軌</button>
                </div>
              </td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>`;
}


// ==================== 9. 策略說明：名詞解釋字典 ====================

const GUIDE_GLOSSARY = [
  {
    term: "RS60（60日相對強度）與封頂 60%",
    cat: "Top 5 / 動能",
    desc: "公式為「個股近 60 交易日報酬率 − 加權指數（TAIEX）同期報酬率」。RS60 > 0 代表明顯強於大盤。在 Top 5 月換股黃金版中，RS60 超過 60% 一律以 60% 計分（封頂），避免短線已垂直噴漲 150% 的妖股靠漲幅獨霸分數而害我們接最後一棒。",
    ex: "例：個股 60 日漲 +90%、大盤漲 +10%，RS60 = +80%，黃金評分封頂以 60% × 0.8 = 48 分計。",
  },
  {
    term: "進 5 出 8 緩衝帶（Rank Buffer）",
    cat: "Top 5 月換股",
    desc: "Top 5 月換股的防洗盤機制：空缺只買進綜合排名前 5 名；但已經持有的股票，下個月只要還留在第 1～8 名就繼續抱著不賣，直到跌出前 8 名才汰弱換股。",
    ex: "實測效果：大幅減少無謂換手與 0.78% 摩擦成本，同時避免把短暫休息但主升段未完的強股提早洗掉。",
  },
  {
    term: "盈虧比 PF（Profit Factor）",
    cat: "回測績效",
    desc: "公式為「所有賺錢交易總獲利 ÷ 所有賠錢交易總虧損（絕對值）」。衡量策略整體「賺的錢是賠的錢的幾倍」。通常 PF > 1.5 算健康、> 2.0 優秀、> 3.0 屬頂尖趨勢策略。",
    ex: "例：Top 5 黃金版 7 年實測 PF = 3.91，代表每承擔 1 元虧損平均可賺回 3.91 元。",
  },
  {
    term: "單向棘輪防守線（Ratchet Stop）",
    cat: "甲軌寬鬆",
    desc: "只會跟著股價創高「單向往上抬」、永遠不會往下降的動態停損／停利價位。初期守 -8% 保護本金 → 曾漲 +7% 拉上 +1.2% 保本 → 獲利 ≥ 15% 守 max(60MA, 最高收盤×0.85) → 獲利 ≥ 80% 收緊至回檔 10%。",
    ex: "好處：小賺不變大賠、大賺不坐電梯回原點，且中途不會被短線 5% 震盪洗下車。",
  },
  {
    term: "營收二階導數（衰退收斂拐點）",
    cat: "趨勢嗅探",
    desc: "超級循環股（如記憶體、航運）在起漲前，月營收年增率（YoY）往往還是負的，但「負成長幅度連續 2～3 個月大幅收斂」，代表最壞情況已過、產業拐點浮現。",
    ex: "例：南亞科 2025/01～06 營收 YoY 從 -30.2% → -18.8% → -2.7% → -0.5%，此時股價已站上年線起漲，比 YoY 翻正早 3 個月。",
  },
  {
    term: "冷門甦醒（5日/60日量比 ≥ 1.8x）",
    cat: "趨勢嗅探",
    desc: "比較「近 5 日平均成交值」與「近 60 日平均成交值」的倍數。許多超級黑馬（陽明、弘塑、萬潤）起漲前非常冷門，20 日均額不到 0.5 億，靠 5 日突襲爆量 ≥ 1.8 倍才能在剛睡醒時第一時間揪出來。",
    ex: "門檻：近 5 日均成交值 ≥ 5,000 萬且放大 ≥ 1.8 倍，同時剛站上 240MA 年線 0%–40% 內。",
  },
  {
    term: "五關真偽檢定卡（0–100 分）",
    cat: "趨勢嗅探",
    desc: "用來區分「跨年度真大主線」與「三日遊假題材」的五項計分：① 驅動源頭格局（25分）② 美股外部硬指標（20分）③ 台股族群共振度（20分）④ 營收二階拐點（15分）⑤ 法人籌碼與論壇溫度（20分）。總分 ≥ 75 分晉升年度核心主線。",
    ex: "對照：元宇宙炒作時外資倒貨近萬張、無外部報價與產業鏈支撐，在五關檢定會直接被刷掉。",
  },
  {
    term: "PTT 生命週期溫度計",
    cat: "輿情分析",
    desc: "不拿論壇來盲目跟單，而是區分「[標的]/[心得] 專業分析文」與「散戶洗版狂熱量」，判斷主線處在 🌱 萌芽期（最佳追蹤）、🔥 主升段升溫、還是 🚨 魚尾過熱警戒（準備分批賣）。",
    ex: "提醒：新聞量暴增 3 倍以上＋全民洗版＋股價爆量收黑，是典型的高檔派發魚尾訊號。",
  },
  {
    term: "美股領先對標池",
    cat: "外部驗證",
    desc: "台股 90% 的超級主流源頭在美股供應鏈與巨頭資本支出（如 AI 看 NVDA/AVGO、散熱看 VRT、記憶體看 MU、CPO 看 COHR/LITE、重電看 GEV/ETN、航運看 ZIM）。美股同業同步強勢，幾乎可確認是全球級大循環。",
    ex: "系統每 6 小時自動快取更新，計算 20/60 日報酬與 60MA/200MA 站穩比例。",
  },
  {
    term: "Google Search Grounding（AI 聯網查證）",
    cat: "AI 研究",
    desc: "在趨勢嗅探中呼叫 Gemini 時直接掛載 Google 即時搜尋工具，讓 AI 主動查證最新一週 DRAM/NAND/SCFI 報價、巨頭法說與台股供應鏈純度，並回傳可點擊的真實網頁出處清單，杜絕 AI 憑空捏造。",
    ex: "注意：僅 Gemini 後端支援即時聯網；切換本地 Ollama/llama.cpp 時會優雅降級為本地資料推論。",
  },
  {
    term: "最大回撤 MDD（Max Drawdown）",
    cat: "風險指標",
    desc: "投資組合從歷史最高淨值滑落到後續最低點的「最大跌幅百分比」，用來衡量最煎熬時期會面臨多大的帳面回檔壓力。",
    ex: "Top 5 黃金版因大盤破 60MA 切現金，7 年跨越多空循環 MDD 控制在 -23.8%。",
  },
  {
    term: "融資使用率分級",
    cat: "籌碼風控",
    desc: "融資餘額佔融資限額的比例，反映散戶槓桿擁擠度。甲軌嚴守 < 40%；乙軌與早鳥放寬至 40%–55%（但須近 5 日法人買超且融資 5 日增幅 < 10%，並加註 ⚠️高融資注意）。",
    ex: "無信用交易標的預設放行，避免誤殺剛掛牌或特定中大型優質股。",
  },
  {
    term: "無前視偏差（No Look-Ahead Bias）",
    cat: "回測紀律",
    desc: "歷史回測嚴格模擬當時真實資訊時間點：台灣法規月營收於次月 10 日前公布，因此回測統一於「次月 11 日」才讓新營收生效；盤後訊號一律以「次一交易日（T+1）開盤價」成交並內扣 0.78% 手續費、證交稅與滑價。",
    ex: "確保回測數字真實可落地，絕不使用未來數據美化績效。",
  },
  {
    term: "處置股與出關日防呆",
    cat: "交易實務",
    desc: "台股異常漲幅進入處置分盤撮合（5 分鐘或 20 分鐘／2 分鐘新制）。系統自動比對證交所／櫃買公告，標註處置期間與預估出關日；若缺基本面且出關日開高走低跌破開盤價，立即提示出場。",
    ex: "高波動處置期間建議以收盤價搭配雲端智慧單輔助紀律。",
  },
];

function renderGlossary() {
  const grid = document.getElementById("guideGlossaryGrid");
  const cntEl = document.getElementById("guideGlossaryCount");
  if (!grid) return;
  const q = (document.getElementById("guideGlossarySearch")?.value || "").trim().toLowerCase();
  const items = q
    ? GUIDE_GLOSSARY.filter(
        (x) =>
          x.term.toLowerCase().includes(q) ||
          x.cat.toLowerCase().includes(q) ||
          x.desc.toLowerCase().includes(q) ||
          x.ex.toLowerCase().includes(q)
      )
    : GUIDE_GLOSSARY;

  if (cntEl) cntEl.textContent = `顯示 ${items.length} / ${GUIDE_GLOSSARY.length} 條名詞`;
  if (!items.length) {
    grid.innerHTML = `<div class="empty-state">找不到符合「${esc(q)}」的名詞說明。</div>`;
    return;
  }
  grid.innerHTML = items
    .map(
      (g) => `
      <div class="glossary-item">
        <div class="glossary-item-head">
          <span class="glossary-term">${esc(g.term)}</span>
          <span class="badge cyan">${esc(g.cat)}</span>
        </div>
        <div class="glossary-desc">${esc(g.desc)}</div>
        <div class="glossary-ex">${esc(g.ex)}</div>
      </div>`
    )
    .join("");
}

function filterGlossary() {
  renderGlossary();
}
