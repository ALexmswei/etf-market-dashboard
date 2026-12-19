/* 一致预期看板 v3：四类17股 · 六渠道 · 机构明细 · 逐日点对点重建的历史与百分位 */
(function () {
  "use strict";
  const CH_META = {
    em: { name: "东方财富", desc: "F10一致预期", color: "#e5484d" },
    ths: { name: "同花顺", desc: "机构预测均值", color: "#3e8fdd" },
    broker200: { name: "研报·200天", desc: "近200天研报均值", color: "#f5a524" },
    broker90: { name: "研报·90天", desc: "近90天研报均值", color: "#d89024" },
    broker365: { name: "研报·1年", desc: "近365天研报均值", color: "#12a594" },
    latest: { name: "最新研报", desc: "最近一篇券商预测", color: "#8b6fc7" },
  };
  const CH_ORDER = ["em", "ths", "broker200", "broker90", "broker365", "latest"];
  let data = null;
  let selected = "000933";
  let category = "all";
  let chart = null;

  const $ = (sel) => document.querySelector(sel);
  const fmt = (n, d = 2) => (n == null || Number.isNaN(Number(n))) ? "--" : Number(n).toLocaleString("zh-CN", { minimumFractionDigits: d, maximumFractionDigits: d });
  const stocks = () => Object.entries(data.stocks);
  const inCat = (s) => category === "all" || s.category === category;

  function percentileOf(series, value) {
    if (!series.length || value == null) return null;
    const vals = series.map((p) => p.v).filter((v) => v != null);
    return Math.round((vals.filter((v) => v <= value).length / vals.length) * 100);
  }
  function statsOf(series) {
    const vals = series.map((p) => p.v).filter((v) => v != null);
    if (!vals.length) return null;
    const s = [...vals].sort((a, b) => a - b);
    return { max: s[s.length - 1], min: s[0], med: s[Math.floor(s.length / 2)] };
  }
  function barColor(pct) {
    if (pct == null) return "#8fa0b8";
    if (pct <= 20) return "#30a46c";
    if (pct <= 40) return "#57b894";
    if (pct <= 60) return "#f5a524";
    if (pct <= 80) return "#ef8b3a";
    return "#e5484d";
  }
  function load() {
    return fetch("./data/consensus.json?t=" + Date.now())
      .then((r) => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then((d) => { data = d; });
  }

  function renderShell(root) {
    root.innerHTML = `
      <div class="cs-head">
        <div>
          <h3>一致预期 · PE NTM 跟踪</h3>
          <p class="cs-sub">六渠道免费数据 · 四大类17只股票 · 逐日重建历史与百分位 · 机构明细</p>
        </div>
        <div class="cs-actions">
          <span class="cs-updated" id="csUpdated"></span>
          <button class="cs-refresh" id="csRefresh">🔄 刷新数据</button>
        </div>
      </div>
      <div class="cs-cats" id="csCats"></div>
      <div class="cs-chips" id="csChips"></div>
      <div id="csDetail"></div>
      <div class="chart-card cs-overview">
        <div class="chart-head"><div><h3>全部股票 · PE NTM 一览</h3><p class="se-note">六渠道当前值与历史百分位（%）<span id="csRange"></span>，百分位越低代表相对自身历史越便宜</p></div></div>
        <div class="table-wrap"><table class="cs-table" id="csTable"></table></div>
      </div>
      <p class="se-note" style="padding:8px 4px">口径说明：NTM EPS 按财年剩余时间加权 FY1/FY2。历史曲线为<b>逐日点对点重建</b>——每个交易日只用当日及此前已发布的券商研报预测（东财研报明细），按各渠道口径（东财/同花顺一致预期为近6个月口径，其中同花顺按机构去重；研报系列为近90天 / 近200天 / 近365天滚动均值及最新一篇）重算当日 NTM EPS，再除以当日不复权收盘价得到当日 PE NTM；不再用「最新 NTM EPS」回算历史。免费源的次年预测最早到 2025 年 3 月，故曲线自 <span id="csStart">2025-03</span> 起（各股起点略异），随时间推移自动延长；蓝点为每日真实快照；研报系列三个窗口同源（东财研报明细），差异来自统计窗口长短。数据来自免费公开渠道（东方财富、同花顺），仅供参考，不构成投资建议。</p>`;
    $("#csRefresh").addEventListener("click", () => {
      $("#csUpdated").textContent = "更新中…";
      load().then(() => renderAll()).catch(() => { $("#csUpdated").textContent = "刷新失败"; });
    });
  }

  function renderCats() {
    const cats = [{ key: "all", name: "全部" }].concat(data.categories || []);
    $("#csCats").innerHTML = cats.map((c) => `<button class="cs-cat${c.key === category ? " active" : ""}" data-cat="${c.key}">${c.name}</button>`).join("");
    $("#csCats").querySelectorAll(".cs-cat").forEach((b) => b.addEventListener("click", () => {
      category = b.dataset.cat;
      const first = stocks().find(([c, s]) => inCat(s));
      if (first && !inCat(data.stocks[selected] || {})) selected = first[0];
      renderCats(); renderChips(); renderDetail();
    }));
  }

  function renderChips() {
    const box = $("#csChips");
    box.innerHTML = stocks().filter(([c, s]) => inCat(s)).map(([code, s]) => `
      <button class="cs-chip${code === selected ? " active" : ""}" data-code="${code}">${s.name}</button>`).join("");
    box.querySelectorAll(".cs-chip").forEach((b) => b.addEventListener("click", () => {
      selected = b.dataset.code;
      renderChips(); renderDetail();
    }));
  }

  function channelCard(key, ch) {
    const meta = CH_META[key];
    const series = ch.series || [];
    const cur = ch.ntm && ch.ntm.pe;
    const pct = percentileOf(series, cur);
    const st = statsOf(series);
    const fy1 = ch.fy1 || {}, fy2 = ch.fy2 || {};
    return `
      <div class="cs-card" style="--c:${meta.color}">
        <div class="cs-card-head"><span class="cs-dot" style="background:${meta.color}"></span><b>${meta.name}</b><span class="cs-desc">${meta.desc}</span></div>
        <div class="cs-main">
          <div class="cs-pe">${fmt(cur)}<span class="cs-unit">倍</span></div>
          <div class="cs-pct"><b style="color:${barColor(pct)}">${pct == null ? "--" : pct + "%"}</b><span>历史百分位</span></div>
        </div>
        <div class="cs-bar"><i style="width:${pct == null ? 0 : pct}%;background:${barColor(pct)}"></i></div>
        <div class="cs-stats">
          <div><span>最高</span><b>${fmt(st ? st.max : null)}</b></div>
          <div><span>最低</span><b>${fmt(st ? st.min : null)}</b></div>
          <div><span>中位数</span><b>${fmt(st ? st.med : null)}</b></div>
        </div>
        <div class="cs-eps">
          <div><span>FY1 EPS ${fy1.year || ""}</span><b>${fmt(fy1.eps)}</b></div>
          <div><span>FY2 EPS ${fy2.year || ""}</span><b>${fmt(fy2.eps)}</b></div>
          <div><span>NTM EPS</span><b>${fmt(ch.ntm && ch.ntm.eps)}</b></div>
        </div>
        <div class="cs-org">${ch.orgCount ? `样本：${ch.orgCount} ${key.startsWith("broker") || key === "latest" ? "篇研报" : "家机构"}` : ""}${ch.note ? " · " + ch.note : ""}</div>
      </div>`;
  }

  function brokerTable(s) {
    const rows = (s.brokers || []).slice(0, 20);
    if (!rows.length) return "";
    return `
      <details class="cs-brokers">
        <summary>🏛 机构预测明细（${(s.brokers || []).length} 篇，点击展开）</summary>
        <div class="table-wrap"><table class="cs-table cs-btable">
          <thead><tr><th>日期</th><th>机构</th><th>分析师</th><th>评级</th><th>FY1 EPS</th><th>FY2 EPS</th><th>FY1 净利润(亿)</th></tr></thead>
          <tbody>${rows.map((r) => `<tr>
            <td>${r.date || ""}</td><td>${r.org || ""}</td><td>${r.researcher || ""}</td><td>${r.rating || ""}</td>
            <td>${fmt(r.epsFy1)}</td><td>${fmt(r.epsFy2)}</td><td>${r.npFy1 != null ? fmt(r.npFy1 / 1e8) : "--"}</td>
          </tr>`).join("")}</tbody>
        </table></div>
      </details>`;
  }

  function renderDetail() {
    const s = data.stocks[selected];
    if (!s) return;
    $("#csDetail").innerHTML = `
      <div class="cs-cards">${CH_ORDER.filter((k) => s.channels[k]).map((k) => channelCard(k, s.channels[k])).join("")}</div>
      ${brokerTable(s)}
      <div class="chart-card">
        <div class="chart-head"><div><h3>${s.name} · PE NTM 历史走势（逐日点对点重建）</h3><p class="se-note">六渠道对比 · 当日收盘价 ÷ 当日已发布研报一致预期 NTM EPS · 蓝点为每日真实快照</p></div></div>
        <div class="se-chart" id="csChart" style="height:380px"></div>
      </div>`;
    renderChart(s);
  }

  function renderChart(s) {
    const el = document.getElementById("csChart");
    if (!el || !window.echarts) return;
    if (chart) chart.dispose();
    chart = window.echarts.init(el);
    const keys = CH_ORDER.filter((k) => s.channels[k] && s.channels[k].series && s.channels[k].series.length);
    const dates = keys.length ? s.channels[keys[0]].series.map((p) => p.d) : [];
    const series = keys.map((k) => ({
      name: CH_META[k].name,
      type: "line",
      showSymbol: false,
      data: s.channels[k].series.map((p) => p.v),
      lineStyle: { width: 1.5, color: CH_META[k].color },
      itemStyle: { color: CH_META[k].color },
      connectNulls: true,
    }));
    const snaps = (s.snapshots || []).filter((sn) => sn.em && sn.em.peNtm != null);
    if (snaps.length) {
      series.push({
        name: "每日真实快照",
        type: "scatter",
        symbolSize: 8,
        data: snaps.map((sn) => [sn.date, sn.em.peNtm]),
        itemStyle: { color: "#9ecbff", borderColor: "#fff", borderWidth: 1 },
      });
    }
    chart.setOption({
      tooltip: { trigger: "axis" },
      legend: { top: 0, textStyle: { fontSize: 11 }, type: "scroll" },
      grid: { left: 48, right: 16, top: 40, bottom: 40 },
      xAxis: { type: "category", data: dates, axisLabel: { fontSize: 10 } },
      yAxis: { type: "value", scale: true, axisLabel: { formatter: (v) => v + "x" } },
      series,
    });
  }

  function renderTable() {
    const rows = stocks().filter(([c, s]) => inCat(s)).map(([code, s]) => {
      const cells = CH_ORDER.map((k) => {
        const ch = s.channels[k];
        if (!ch || !ch.ntm) return `<td>--</td><td>--</td>`;
        const pct = percentileOf(ch.series || [], ch.ntm.pe);
        return `<td>${fmt(ch.ntm.pe)}</td><td style="color:${barColor(pct)}">${pct == null ? "--" : pct + "%"}</td>`;
      }).join("");
      return `<tr><td class="cs-sticky"><b>${s.name}</b><br><span class="cs-code">${code}</span></td>${cells}</tr>`;
    }).join("");
    $("#csTable").innerHTML = `
      <thead><tr><th rowspan="2" class="cs-sticky">股票</th>${CH_ORDER.map((k) => `<th colspan="2">${CH_META[k].name}</th>`).join("")}</tr>
      <tr>${CH_ORDER.map(() => "<th>PE</th><th>分位</th>").join("")}</tr></thead>
      <tbody>${rows}</tbody>`;
  }

  function renderAll() {
    $("#csUpdated").textContent = "数据更新：" + (data.updatedAt || "--");
    const hs = (data.historyStart || "").slice(0, 7);
    const rangeEl = document.getElementById("csRange");
    if (rangeEl) rangeEl.textContent = hs ? `，区间自 ${hs} 起逐日重建` : "";
    const startEl = document.getElementById("csStart");
    if (startEl && hs) startEl.textContent = hs;
    renderCats(); renderChips(); renderDetail(); renderTable();
  }

  window.renderConsensus = function (root) {
    renderShell(root);
    return load().then(() => renderAll()).catch((e) => {
      $("#csUpdated").textContent = "加载失败";
      root.insertAdjacentHTML("beforeend", `<p class="se-error">一致预期数据载入失败：${e.message}</p>`);
    });
  };
})();
