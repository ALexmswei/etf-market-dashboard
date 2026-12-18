/* 一致预期看板：三渠道（东财 / 同花顺 / 卖方研报）PE NTM 与近三年百分位 */
(function () {
  "use strict";
  const CH_META = {
    em: { name: "东方财富", desc: "一致预期口径", color: "#e5484d" },
    ths: { name: "同花顺", desc: "盈利预测口径", color: "#3e8fdd" },
    broker: { name: "卖方研报", desc: "近200天研报自算", color: "#f5a524" },
  };
  let data = null;
  let selected = "000933";
  let chart = null;

  const $ = (sel) => document.querySelector(sel);
  const fmt = (n, d = 2) => (n == null || Number.isNaN(Number(n))) ? "--" : Number(n).toLocaleString("zh-CN", { minimumFractionDigits: d, maximumFractionDigits: d });

  function percentileOf(series, value) {
    if (!series.length || value == null) return null;
    const vals = series.map((p) => p.v).filter((v) => v != null);
    const below = vals.filter((v) => v <= value).length;
    return Math.round((below / vals.length) * 100);
  }
  function statsOf(series) {
    const vals = series.map((p) => p.v).filter((v) => v != null);
    if (!vals.length) return null;
    const sorted = [...vals].sort((a, b) => a - b);
    return {
      max: sorted[sorted.length - 1],
      min: sorted[0],
      med: sorted[Math.floor(sorted.length / 2)],
    };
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
          <p class="cs-sub">三渠道免费数据：东方财富一致预期 / 同花顺盈利预测 / 卖方研报自算 · 近三年历史与百分位</p>
        </div>
        <div class="cs-actions">
          <span class="cs-updated" id="csUpdated"></span>
          <button class="cs-refresh" id="csRefresh">🔄 刷新数据</button>
        </div>
      </div>
      <div class="cs-chips" id="csChips"></div>
      <div id="csDetail"></div>
      <div class="chart-card cs-overview">
        <div class="chart-head"><div><h3>全部股票 · PE NTM 一览</h3><p class="se-note">三渠道当前值与近三年百分位（%），百分位越低代表越便宜</p></div></div>
        <div class="table-wrap"><table class="cs-table" id="csTable"></table></div>
      </div>
      <p class="se-note" style="padding:8px 4px">历史说明：近三年曲线以「前复权股价 ÷ 最新 NTM 一致预期 EPS」近似回算，蓝色圆点为每日真实记录（随时间积累）。NTM = 按财年剩余时间加权的 FY1/FY2 预测。数据仅供参考，不构成投资建议。</p>`;
    $("#csRefresh").addEventListener("click", () => {
      $("#csUpdated").textContent = "更新中…";
      load().then(() => renderAll(root)).catch((e) => { $("#csUpdated").textContent = "刷新失败"; });
    });
  }

  function renderChips() {
    const box = $("#csChips");
    box.innerHTML = Object.entries(data.stocks).map(([code, s]) => `
      <button class="cs-chip${code === selected ? " active" : ""}" data-code="${code}">${s.name}</button>`).join("");
    box.querySelectorAll(".cs-chip").forEach((b) => b.addEventListener("click", () => {
      selected = b.dataset.code;
      renderChips(); renderDetail();
    }));
  }

  function channelCard(key, ch) {
    const meta = CH_META[key];
    const series = (ch.series || []).concat([]);
    const cur = ch.ntm && ch.ntm.pe;
    const pct = percentileOf(series, cur);
    const st = statsOf(series);
    const fy1 = ch.fy1 || {}, fy2 = ch.fy2 || {};
    return `
      <div class="cs-card" style="--c:${meta.color}">
        <div class="cs-card-head"><span class="cs-dot" style="background:${meta.color}"></span><b>${meta.name}</b><span class="cs-desc">${meta.desc}</span></div>
        <div class="cs-main">
          <div class="cs-pe">${fmt(cur)}<span class="cs-unit">倍</span></div>
          <div class="cs-pct"><b style="color:${barColor(pct)}">${pct == null ? "--" : pct + "%"}</b><span>近三年百分位</span></div>
        </div>
        <div class="cs-bar"><i style="width:${pct == null ? 0 : pct}%;background:${barColor(pct)}"></i></div>
        <div class="cs-stats">
          <div><span>近三年最高</span><b>${fmt(st ? st.max : null)}</b></div>
          <div><span>近三年最低</span><b>${fmt(st ? st.min : null)}</b></div>
          <div><span>中位数</span><b>${fmt(st ? st.med : null)}</b></div>
        </div>
        <div class="cs-eps">
          <div><span>FY1 EPS ${fy1.year || ""}</span><b>${fmt(fy1.eps)}</b></div>
          <div><span>FY2 EPS ${fy2.year || ""}</span><b>${fmt(fy2.eps)}</b></div>
          <div><span>NTM EPS</span><b>${fmt(ch.ntm && ch.ntm.eps)}</b></div>
        </div>
        ${ch.orgCount ? `<div class="cs-org">覆盖机构：${ch.orgCount} 家</div>` : ""}
      </div>`;
  }

  function renderDetail() {
    const s = data.stocks[selected];
    if (!s) return;
    const box = $("#csDetail");
    box.innerHTML = `
      <div class="cs-cards">
        ${channelCard("em", s.channels.em || {})}
        ${channelCard("ths", s.channels.ths || {})}
        ${channelCard("broker", s.channels.broker || {})}
      </div>
      <div class="chart-card">
        <div class="chart-head"><div><h3>${s.name} · PE NTM 近三年走势</h3><p class="se-note">三渠道对比 · 前复权股价 ÷ 最新 NTM 一致预期 EPS</p></div></div>
        <div class="se-chart" id="csChart" style="height:360px"></div>
      </div>`;
    renderChart(s);
  }

  function renderChart(s) {
    const el = document.getElementById("csChart");
    if (!el || !window.echarts) return;
    if (!chart) chart = window.echarts.init(el);
    else chart.dispose(), (chart = window.echarts.init(el));
    const channels = ["em", "ths", "broker"].filter((k) => s.channels[k] && s.channels[k].series && s.channels[k].series.length);
    const dates = channels.length ? s.channels[channels[0]].series.map((p) => p.d) : [];
    const series = channels.map((k) => ({
      name: CH_META[k].name,
      type: "line",
      showSymbol: false,
      data: s.channels[k].series.map((p) => p.v),
      lineStyle: { width: 1.6, color: CH_META[k].color },
      itemStyle: { color: CH_META[k].color },
      connectNulls: true,
    }));
    const snaps = s.snapshots || [];
    if (snaps.length) {
      series.push({
        name: "每日真实记录",
        type: "scatter",
        symbolSize: 7,
        data: snaps.map((sn) => [snaps.length ? dates.indexOf(sn.date) >= 0 ? sn.date : sn.date : sn.date, sn.em ? sn.em.peNtm : null]).filter((p) => p[1] != null),
        itemStyle: { color: "#9ecbff", borderColor: "#fff", borderWidth: 1 },
      });
    }
    chart.setOption({
      tooltip: { trigger: "axis" },
      legend: { top: 0, textStyle: { fontSize: 12 } },
      grid: { left: 50, right: 20, top: 34, bottom: 42 },
      xAxis: { type: "category", data: dates, axisLabel: { fontSize: 11 } },
      yAxis: { type: "value", scale: true, axisLabel: { formatter: (v) => v + "x" } },
      series,
    });
  }

  function renderTable() {
    const rows = Object.entries(data.stocks).map(([code, s]) => {
      const cells = ["em", "ths", "broker"].map((k) => {
        const ch = s.channels[k];
        if (!ch || !ch.ntm) return "<td>--</td><td>--</td>";
        const pct = percentileOf(ch.series || [], ch.ntm.pe);
        return `<td>${fmt(ch.ntm.pe)}</td><td style="color:${barColor(pct)}">${pct == null ? "--" : pct + "%"}</td>`;
      }).join("");
      return `<tr><td><b>${s.name}</b><br><span class="cs-code">${code}</span></td>${cells}</tr>`;
    }).join("");
    $("#csTable").innerHTML = `
      <thead><tr>
        <th rowspan="2">股票</th>
        <th colspan="2">${CH_META.em.name}</th>
        <th colspan="2">${CH_META.ths.name}</th>
        <th colspan="2">${CH_META.broker.name}</th>
      </tr>
      <tr>
        <th>PE NTM</th><th>百分位</th><th>PE NTM</th><th>百分位</th><th>PE NTM</th><th>百分位</th>
      </tr></thead>
      <tbody>${rows}</tbody>`;
  }

  function renderAll(root) {
    $("#csUpdated").textContent = "数据更新：" + (data.updatedAt || "--");
    renderChips(); renderDetail(); renderTable();
  }

  window.renderConsensus = function (root) {
    renderShell(root);
    return load()
      .then(() => renderAll(root))
      .catch((e) => {
        $("#csUpdated").textContent = "加载失败";
        root.insertAdjacentHTML("beforeend", `<p class="se-error">一致预期数据载入失败：${e.message}</p>`);
      });
  };
})();
