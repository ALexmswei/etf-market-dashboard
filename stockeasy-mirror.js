/* 年华数据镜像渲染器
 * 将 stockeasy.top/dash（需登录）的全部板块按原站格式复刻为本地静态镜像。
 * 数据快照：./data/stockeasy-dash.json（由 scripts/fetch_stockeasy_dash.py 定时刷新）。
 */
(function () {
  "use strict";

  const UP = "#cf2d1c";
  const DOWN = "#2db579";
  const PALETTE = ["#cf2d1c", "#2f80c7", "#d89024", "#2db579", "#8b6fc7"];
  const STATE = { data: null, loading: null, charts: [], resizeBound: false };

  function fmt(value, digits) {
    digits = digits == null ? 2 : digits;
    if (value == null || Number.isNaN(Number(value))) return "--";
    return Number(value).toLocaleString("zh-CN", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  }
  function fmtSigned(value, digits) {
    if (value == null || Number.isNaN(Number(value))) return "--";
    return (value > 0 ? "+" : "") + fmt(value, digits);
  }
  function fmtInt(value) {
    if (value == null || Number.isNaN(Number(value))) return "--";
    return Number(value).toLocaleString("zh-CN", { maximumFractionDigits: 0 });
  }
  function cnDate(value) {
    const s = String(value);
    if (/^\d{8}$/.test(s)) return s.slice(0, 4) + "-" + s.slice(4, 6) + "-" + s.slice(6, 8);
    return s;
  }
  function dirOf(delta) {
    return delta > 0 ? "up" : delta < 0 ? "down" : "flat";
  }
  function ensureData() {
    if (STATE.data) return Promise.resolve(STATE.data);
    if (!STATE.loading) {
      STATE.loading = fetch("./data/stockeasy-dash.json")
        .then((r) => {
          if (!r.ok) throw new Error("HTTP " + r.status);
          return r.json();
        })
        .then((d) => {
          STATE.data = d;
          return d;
        });
    }
    return STATE.loading;
  }
  function disposeCharts() {
    STATE.charts.forEach((c) => {
      try { c.dispose(); } catch (e) { /* noop */ }
    });
    STATE.charts = [];
  }
  function initChart(el) {
    const chart = echarts.init(el);
    STATE.charts.push(chart);
    return chart;
  }
  function bindResize() {
    if (STATE.resizeBound) return;
    STATE.resizeBound = true;
    window.addEventListener("resize", () => STATE.charts.forEach((c) => c.resize()));
  }

  function el(tag, className, html) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (html != null) node.innerHTML = html;
    return node;
  }

  function cardHtml(card) {
    const dir = card.dir ? ` ${card.dir}` : "";
    const unit = card.unit ? `<span class="summary-unit">${card.unit}</span>` : "";
    const sub = card.sub ? `<div class="se-card-sub">${card.sub}</div>` : "";
    return `
      <article class="summary-card">
        <p class="summary-name">${card.label}</p>
        <div class="summary-row">
          <span class="summary-value">${card.value}</span>
          ${unit}
        </div>
        ${card.change ? `<div class="summary-change${dir}">${card.change}</div>` : ""}
        ${sub}
      </article>`;
  }

  function block(root, title, meta, blockId) {
    const section = el("section", "chart-card se-block");
    if (blockId) section.id = blockId;
    section.appendChild(
      el(
        "div",
        "se-block-head",
        `<div><h3 class="se-block-title">${title}</h3>${meta ? `<p class="se-block-meta">${meta}</p>` : ""}</div>`,
      ),
    );
    root.appendChild(section);
    return section;
  }
  function cardsRow(section, cards) {
    section.appendChild(el("div", "summary-grid", cards.map(cardHtml).join("")));
  }
  function chartBox(section, heading, note) {
    const wrap = el("div", "chart-card se-inner");
    wrap.appendChild(
      el(
        "div",
        "chart-head",
        `<div><h3>${heading}</h3>${note ? `<p class="se-note">${note}</p>` : ""}</div>`,
      ),
    );
    const box = el("div", "se-chart");
    wrap.appendChild(box);
    section.appendChild(wrap);
    return box;
  }

  const BASE = {
    tooltip: { trigger: "axis" },
    legend: { top: 0, textStyle: { fontSize: 12 } },
    grid: { left: 56, right: 24, top: 34, bottom: 42 },
  };
  function axisDates(dates) {
    return { type: "category", data: dates, boundaryGap: false, axisLabel: { fontSize: 11 } };
  }
  function lineChart(box, dates, seriesList, options) {
    const chart = initChart(box);
    const series = seriesList
      .filter((s) => s && s.data)
      .map((s, i) => ({
        name: s.name,
        type: "line",
        showSymbol: false,
        data: s.data,
        lineStyle: { width: 1.6, color: s.color || PALETTE[i % PALETTE.length] },
        itemStyle: { color: s.color || PALETTE[i % PALETTE.length] },
        connectNulls: s.connectNulls !== false,
      }));
    chart.setOption(Object.assign({}, BASE, { xAxis: axisDates(dates), yAxis: { type: "value", scale: true }, series }, options || {}));
    return chart;
  }
  function barChart(box, dates, seriesList, options) {
    const chart = initChart(box);
    const series = seriesList.map((s, i) => ({
      name: s.name,
      type: "bar",
      data: s.data,
      barMaxWidth: 18,
      itemStyle: s.upDown
        ? { color: (p) => (p.value > 0 ? UP : p.value < 0 ? DOWN : "#aeb5bf") }
        : { color: s.color || PALETTE[i % PALETTE.length] },
    }));
    chart.setOption(Object.assign({}, BASE, { xAxis: { type: "category", data: dates, axisLabel: { fontSize: 11 } }, yAxis: { type: "value" }, series }, options || {}));
    return chart;
  }

  /* ---------- ETF 份额板块（沪深300 / 红利） ---------- */
  function pivotShares(rows) {
    const dates = [];
    const byCode = new Map();
    rows.forEach((row) => {
      const date = row["日期"];
      if (!dates.includes(date)) dates.push(date);
      const code = String(row["基金代码"]);
      if (!byCode.has(code)) {
        byCode.set(code, { code, name: row["基金简称"], dates: [], values: [] });
      }
      const fund = byCode.get(code);
      fund.dates.push(date);
      fund.values.push(row["总份额(万份)"] == null ? null : row["总份额(万份)"] / 10000);
    });
    return { dates, funds: [...byCode.values()] };
  }
  function latestFlow(flowRows) {
    const byCode = new Map();
    (flowRows || []).forEach((row) => {
      const code = String(row["基金代码"]);
      const prev = byCode.get(code);
      if (!prev || row["日期"] > prev["日期"]) byCode.set(code, row);
    });
    return byCode;
  }
  function renderEtfSection(root, title, sharesRows, flowRows, sourceNote, category, blockId) {
    if (category) {
      sharesRows = sharesRows.filter((r) => r["类别"] === category);
      flowRows = flowRows.filter((r) => r["类别"] === category);
    }
    const { dates, funds } = pivotShares(sharesRows);
    const flows = latestFlow(flowRows);
    const section = block(root, title, `${funds.length} 只 · ${dates.length} 个交易日 · ${dates[0]} ~ ${dates[dates.length - 1]}`, blockId);

    const cards = funds.map((fund) => {
      const n = fund.values.length;
      const latest = fund.values[n - 1];
      const prev = fund.values[n - 2];
      const delta = latest != null && prev != null ? latest - prev : null;
      const pct = delta != null && prev ? (delta / prev) * 100 : null;
      const flow = flows.get(fund.code);
      const netflow = flow ? flow["净流入(亿元)"] : null;
      const flowText = netflow == null ? "" : netflow > 0 ? `当日流入 +${fmt(netflow)} 亿元` : netflow < 0 ? `当日流出 ${fmt(netflow)} 亿元` : "当日流入 +0.00 亿元";
      return {
        label: `${fund.name} · ${fund.code}`,
        value: fmt(latest),
        unit: "亿份",
        change: delta == null ? "" : `${fmtSigned(delta)} (${fmtSigned(pct)}%)`,
        dir: dirOf(delta || 0),
        sub: flowText,
      };
    });
    cardsRow(section, cards);

    lineChart(chartBox(section, "总份额变化曲线（全部）"), dates, funds.map((fund, i) => ({
      name: fund.name,
      color: PALETTE[i % PALETTE.length],
      data: dates.map((d) => {
        const idx = fund.dates.indexOf(d);
        return idx >= 0 ? fund.values[idx] : null;
      }),
    })));

    const first = funds[0];
    const deltas = first.values.map((v, i) => (i && v != null && first.values[i - 1] != null ? v - first.values[i - 1] : null));
    barChart(chartBox(section, `每日份额变化量 — ${first.name}`), first.dates.slice(1), [{ name: "份额变化", upDown: true, data: deltas.slice(1) }]);

    const recentDates = first.dates.slice(-11);
    const recentVals = first.values.slice(-11);
    const recent = recentVals.map((v, i) => (i && v != null && recentVals[i - 1] != null ? v - recentVals[i - 1] : null));
    barChart(chartBox(section, `近10日份额变化 — ${first.name}`), recentDates.slice(1), [{ name: "份额变化", upDown: true, data: recent.slice(1) }]);

    section.appendChild(el("div", "chart-foot", `<p>数据口径：交易所披露的基金总份额，单位亿份。份额变化通常对应申购赎回。${sourceNote || ""}</p>`));
  }

  /* ---------- 融资融券 ---------- */
  function renderMarginSection(root, rows, blockId) {
    const rows2 = rows.map((r) => Object.assign({}, r, { 日期: cnDate(r["日期"]) }));
    const dates = rows2.map((r) => r.日期);
    const latest = rows2[rows2.length - 1];
    const prev = rows2[rows2.length - 2];
    const section = block(root, "融资融券 · 市场情绪", `沪深合计 · ${rows2.length} 个交易日 · ${dates[0]} ~ ${dates[dates.length - 1]}`, blockId);
    const defs = [
      ["融资余额", "融资余额(亿)", "亿"],
      ["融资买入额", "融资买入额(亿)", "亿"],
      ["融资偿还额", "融资偿还额(亿)", "亿"],
      ["融券余量", "融券余量(亿股)", "亿股"],
      ["融券余量金额", "融券余量金额(亿)", "亿"],
      ["融资融券余额", "融资融券余额(亿)", "亿"],
    ];
    cardsRow(section, defs.map(([label, key, unit]) => {
      const value = latest[key];
      const delta = prev ? value - prev[key] : null;
      const pct = delta != null && prev[key] ? (delta / prev[key]) * 100 : null;
      return {
        label,
        value: fmt(value),
        unit,
        change: delta == null ? "" : `${fmtSigned(delta)} (${fmtSigned(pct)}%)`,
        dir: dirOf(delta || 0),
      };
    }));

    const balDelta = rows2.map((r, i) => (i ? r["融资融券余额(亿)"] - rows2[i - 1]["融资融券余额(亿)"] : null)).slice(1);
    barChart(chartBox(section, "融资融券余额变化曲线"), dates.slice(1), [{ name: "余额变化", upDown: true, data: balDelta }]);

    const shortDelta = rows2.map((r, i) => (i ? r["融券余量(亿股)"] - rows2[i - 1]["融券余量(亿股)"] : null)).slice(1);
    barChart(chartBox(section, "融券余量变化"), dates.slice(1), [{ name: "余量变化", upDown: true, data: shortDelta }]);

    lineChart(chartBox(section, "融资买入额 vs 偿还额"), dates, [
      { name: "融资买入额", data: rows2.map((r) => r["融资买入额(亿)"]), color: UP },
      { name: "融资偿还额", data: rows2.map((r) => r["融资偿还额(亿)"]), color: DOWN },
    ]);
  }

  /* ---------- 通用单序列板块 ---------- */
  function simpleSection(root, title, meta, cards, chartDefs, blockId) {
    const section = block(root, title, meta, blockId);
    cardsRow(section, cards);
    chartDefs.forEach((def) => {
      if (def.kind === "bar") barChart(chartBox(section, def.heading, def.note), def.dates, def.series, def.options);
      else lineChart(chartBox(section, def.heading, def.note), def.dates, def.series, def.options);
    });
    return section;
  }
  function windowStats(values) {
    const clean = values.filter((v) => v != null && !Number.isNaN(Number(v)));
    const latest = clean[clean.length - 1];
    const prev = clean[clean.length - 2];
    return {
      latest,
      delta: prev != null ? latest - prev : null,
      max: Math.max.apply(null, clean),
      min: Math.min.apply(null, clean),
      avg: clean.reduce((a, b) => a + b, 0) / clean.length,
      count: clean.length,
    };
  }

  /* ---------- 主入口 ---------- */
  function render(root, data) {
    disposeCharts();
    root.replaceChildren();
    const s = data.series;

    renderEtfSection(root, "沪深300 ETF", s.hs300_etf_shares, s.etf_flow, "", "沪深300", "sec-csi300");
    renderEtfSection(root, "红利 ETF", s.dividend_etf_shares, s.etf_flow, "", "红利", "sec-dividend");
    renderMarginSection(root, s.margin_data, "sec-margin");

    // 煤炭价格
    const coal = s.coal_data;
    const coalDates = coal.map((r) => r["日期"]);
    const coalGrades = ["Q5500K(元/吨)", "Q5000K(元/吨)", "Q4500K(元/吨)"];
    const coalCards = coalGrades.map((key, gi) => {
      const st = windowStats(coal.map((r) => r[key]));
      const prev = st.latest - st.delta;
      return {
        label: key.slice(0, 6) + " 动力煤",
        value: fmt(st.latest, 0),
        unit: "元/吨",
        change: `${fmtSigned(st.delta, 0)} (${fmtSigned(prev ? (st.delta / prev) * 100 : null, 2)}%)`,
        dir: dirOf(st.delta || 0),
      };
    });
    const coal20 = coal.slice(-20);
    simpleSection(root, "CCTD 环渤海动力煤现货参考价", `${coal.length} 个交易日 · ${coalDates[0]} ~ ${coalDates[coalDates.length - 1]} · CCTD中国煤炭市场网`, coalCards, [
      { kind: "line", heading: "动力煤现货参考价走势（元/吨）", dates: coalDates, series: [
        { name: "Q5500K", data: coal.map((r) => r["Q5500K(元/吨)"]), color: UP },
        { name: "Q5000K", data: coal.map((r) => r["Q5000K(元/吨)"]), color: "#2f80c7" },
        { name: "Q4500K", data: coal.map((r) => r["Q4500K(元/吨)"]), color: "#d89024" },
      ] },
      { kind: "bar", heading: "Q5500K 每日价格变化（元/吨）", dates: coalDates.slice(1), series: [
        { name: "每日变化", upDown: true, data: coal.map((r) => r["Q5500K(元/吨)"]).map((v, i, a) => (i && v != null && a[i - 1] != null ? v - a[i - 1] : null)).slice(1) },
      ] },
      { kind: "bar", heading: "近20日价格对比（元/吨）", dates: coal20.map((r) => r["日期"]), series: coalGrades.map((key, gi) => ({
        name: key.slice(0, 6),
        data: coal20.map((r) => r[key]),
        color: PALETTE[gi % PALETTE.length],
      })) },
    ], "sec-coal");

    // 电解铝 & 氧化铝
    const alu = s.aluminum;
    const aluDates = alu.map((r) => r.date);
    const aluLatest = alu[alu.length - 1];
    const aluPrev = alu[alu.length - 2];
    const spread = alu.map((r) => (r.al_avg != null && r.ao_avg != null ? r.al_avg - r.ao_avg : null));
    simpleSection(root, "电解铝 & 氧化铝 · SMM价格", `${alu.length} 个交易日 · ${aluDates[0]} ~ ${aluDates[aluDates.length - 1]}`, [
      { label: "A00铝均价", value: fmt(aluLatest.al_avg, 0), unit: "元/吨", change: fmtSigned(aluLatest.al_change, 0), dir: dirOf(aluLatest.al_change || 0) },
      { label: "氧化铝均价", value: fmt(aluLatest.ao_avg, 0), unit: "元/吨", change: fmtSigned(aluLatest.ao_change, 0), dir: dirOf(aluLatest.ao_change || 0) },
      { label: "铝-氧化铝价差", value: fmt(aluLatest.al_avg - aluLatest.ao_avg, 0), unit: "元/吨", change: fmtSigned((aluLatest.al_avg - aluLatest.ao_avg) - (aluPrev.al_avg - aluPrev.ao_avg), 0), dir: dirOf((aluLatest.al_avg - aluLatest.ao_avg) - (aluPrev.al_avg - aluPrev.ao_avg) || 0) },
    ], [
      { kind: "line", heading: "A00铝 价格走势（元/吨）", dates: aluDates, series: [{ name: "A00铝均价", data: alu.map((r) => r.al_avg), color: UP }] },
      { kind: "line", heading: "氧化铝(山西) 价格走势（元/吨）", dates: aluDates, series: [{ name: "氧化铝均价", data: alu.map((r) => r.ao_avg), color: "#df7b2d" }] },
      { kind: "line", heading: "电解铝 vs 氧化铝 价差", dates: aluDates, series: [{ name: "价差", data: spread, color: "#2f80c7" }] },
      { kind: "bar", heading: "价格对比（近20日，元/吨）", dates: aluDates.slice(-20), series: [
        { name: "A00铝", data: alu.slice(-20).map((r) => r.al_avg), color: UP },
        { name: "氧化铝", data: alu.slice(-20).map((r) => r.ao_avg), color: "#df7b2d" },
      ] },
    ], "sec-alu");

    // 铝锭库存
    const inv = s.inventory;
    const invDates = inv.map((r) => r.date);
    const invStats = windowStats(inv.map((r) => r.inventory));
    const maxIdx = inv.map((r) => r.inventory).reduce((best, v, i, arr) => (v != null && (arr[best] == null || v > arr[best]) ? i : best), 0);
    const minIdx = inv.map((r) => r.inventory).reduce((best, v, i, arr) => (v != null && (arr[best] == null || v < arr[best]) ? i : best), 0);
    simpleSection(root, "铝锭库存 · Mysteel 电解铝社会库存", `${inv.length} 个数据点 · ${invDates[0]} ~ ${invDates[invDates.length - 1]}`, [
      { label: "最新库存", value: fmt(invStats.latest), unit: "万吨", sub: invDates[invDates.length - 1] },
      { label: "较上期变化", value: fmtSigned(invStats.delta), unit: "万吨", change: fmtSigned((invStats.delta / (invStats.latest - invStats.delta)) * 100) + "%", dir: dirOf(invStats.delta || 0) },
      { label: "区间最高", value: fmt(invStats.max), unit: "万吨", sub: invDates[maxIdx] },
      { label: "区间最低", value: fmt(invStats.min), unit: "万吨", sub: invDates[minIdx] },
      { label: "区间均值", value: fmt(invStats.avg), unit: "万吨", sub: `${invStats.count} 个数据点` },
    ], [
      { kind: "line", heading: "国内电解铝库存（万吨）", dates: invDates, series: [{ name: "社会库存", data: inv.map((r) => r.inventory), color: "#2f80c7" }] },
      { kind: "line", heading: "沪铝期货仓单（万吨）", dates: s.aluminum_warrants.map((r) => r.date), series: [{ name: "仓单", data: s.aluminum_warrants.map((r) => (r.warrants == null ? null : r.warrants / 10000)), color: "#d89024" }] },
      { kind: "bar", heading: "库存变化对比（近 20 期，万吨）", dates: invDates.slice(-20), series: [
        { name: "较上期变化", upDown: true, data: inv.map((r) => r.inventory).map((v, i, a) => (i && v != null && a[i - 1] != null ? v - a[i - 1] : null)).slice(-20) },
      ] },
    ], "sec-inv");

    // 电解铜价格
    const cu = s.copper;
    const cuDates = cu.map((r) => r.date);
    const cuStats = windowStats(cu.map((r) => r.cu_avg));
    const cuLatest = cu[cu.length - 1];
    simpleSection(root, "电解铜 · SMM 1#电解铜价格", `${cu.length} 个数据点 · ${cuDates[0]} ~ ${cuDates[cuDates.length - 1]}`, [
      { label: "最新均价", value: fmt(cuStats.latest, 0), unit: "元/吨", sub: cuDates[cuDates.length - 1] },
      { label: "较前日涨跌", value: fmtSigned(cuLatest.cu_change, 0), unit: "元/吨", change: fmtSigned((cuLatest.cu_change / (cuStats.latest - cuLatest.cu_change)) * 100) + "%", dir: dirOf(cuLatest.cu_change || 0) },
      { label: "区间最高", value: fmt(cuStats.max, 0), unit: "元/吨" },
      { label: "区间最低", value: fmt(cuStats.min, 0), unit: "元/吨" },
      { label: "区间均价", value: fmt(cuStats.avg, 0), unit: "元/吨" },
    ], [
      { kind: "line", heading: "电解铜价格走势（元/吨）", dates: cuDates, series: [{ name: "1#电解铜均价", data: cu.map((r) => r.cu_avg), color: UP }] },
    ], "sec-cu");

    // 电解铜库存
    const cuinv = s.copper_inventory;
    const cuinvDates = cuinv.map((r) => r.date);
    const cuinvStats = windowStats(cuinv.map((r) => r.inventory));
    simpleSection(root, "电解铜库存 · Mysteel 国内市场电解铜库存统计", `${cuinv.length} 个数据点 · ${cuinvDates[0]} ~ ${cuinvDates[cuinvDates.length - 1]}`, [
      { label: "最新库存", value: fmtInt(cuinvStats.latest), unit: "吨", sub: cuinvDates[cuinvDates.length - 1] },
      { label: "较上期变化", value: fmtSigned(cuinvStats.delta, 0), unit: "吨", change: fmtSigned((cuinvStats.delta / (cuinvStats.latest - cuinvStats.delta)) * 100) + "%", dir: dirOf(cuinvStats.delta || 0) },
      { label: "区间最高", value: fmtInt(cuinvStats.max), unit: "吨" },
      { label: "区间最低", value: fmtInt(cuinvStats.min), unit: "吨" },
      { label: "区间均值", value: fmtInt(cuinvStats.avg), unit: "吨" },
    ], [
      { kind: "line", heading: "电解铜库存走势（吨）", dates: cuinvDates, series: [{ name: "库存", data: cuinv.map((r) => r.inventory), color: "#b66331" }] },
    ], "sec-cuinv");

    // 碳酸锂现货
    const li = s.lithium;
    const liDates = li.map((r) => r.date);
    const liStats = windowStats(li.map((r) => r.li_price));
    simpleSection(root, "碳酸锂现货 · 电池级碳酸锂早盘价（Mysteel MMLC）", `${li.length} 个数据点 · ${liDates[0]} ~ ${liDates[liDates.length - 1]}`, [
      { label: "最新早盘价格", value: fmtInt(liStats.latest), unit: "元/吨", sub: liDates[liDates.length - 1] },
      { label: "较上期变化", value: fmtSigned(liStats.delta, 0), unit: "元/吨", change: fmtSigned((liStats.delta / (liStats.latest - liStats.delta)) * 100) + "%", dir: dirOf(liStats.delta || 0) },
      { label: "区间最高", value: fmtInt(liStats.max), unit: "元/吨" },
      { label: "区间最低", value: fmtInt(liStats.min), unit: "元/吨" },
      { label: "区间均值", value: fmtInt(liStats.avg), unit: "元/吨" },
    ], [
      { kind: "line", heading: "电池级碳酸锂价格走势（元/吨）", dates: liDates, series: [{ name: "电池级碳酸锂", data: li.map((r) => r.li_price), color: "#27ac78" }] },
    ], "sec-li");

    // 碳酸锂仓单
    const liw = s.lithium_warrants;
    const liwDates = liw.map((r) => r.date);
    const liwStats = windowStats(liw.map((r) => r.li_warrants));
    simpleSection(root, "碳酸锂期货仓单 · 广期所 LC 主力合约", `${liw.length} 个交易日 · ${liwDates[0]} ~ ${liwDates[liwDates.length - 1]}`, [
      { label: "最新仓单", value: fmtInt(liwStats.latest), unit: "手", sub: liwDates[liwDates.length - 1] },
      { label: "环比变化", value: fmtSigned(liwStats.delta, 0), unit: "手", change: fmtSigned((liwStats.delta / (liwStats.latest - liwStats.delta)) * 100) + "%", dir: dirOf(liwStats.delta || 0) },
      { label: "区间最高", value: fmtInt(liwStats.max), unit: "手" },
      { label: "区间最低", value: fmtInt(liwStats.min), unit: "手" },
      { label: "平均仓单", value: fmtInt(liwStats.avg), unit: "手" },
    ], [
      { kind: "line", heading: "碳酸锂期货仓单走势（手）", dates: liwDates, series: [{ name: "仓单", data: liw.map((r) => r.li_warrants), color: "#209c6c" }] },
    ], "sec-liw");

    // 黄金储备
    const gold = s.gold_reserve;
    const goldDates = gold.map((r) => r.date);
    const goldLatest = gold[gold.length - 1];
    const cumBuy = goldLatest.gold_tons - gold[0].gold_tons;
    simpleSection(root, "央行黄金储备 · 月度储备变化（国家外汇管理局）", `${gold.length} 个月 · ${goldDates[0]} ~ ${goldDates[goldDates.length - 1]}`, [
      { label: "最新储备量", value: fmtInt(goldLatest.gold_oz_wan), unit: "万盎司", sub: `${fmt(goldLatest.gold_tons)} 吨 · ${goldDates[goldDates.length - 1]}` },
      { label: "环比变化", value: fmtSigned(goldLatest.change_tons) + " 吨", change: fmtSigned((goldLatest.change_tons / (goldLatest.gold_tons - goldLatest.change_tons)) * 100) + "%", dir: dirOf(goldLatest.change_tons || 0) },
      { label: "累计增持", value: "+" + fmt(cumBuy) + " 吨", sub: `${goldDates[0]} 至 ${goldDates[goldDates.length - 1]}` },
    ], [
      { kind: "line", heading: "黄金储备走势（万盎司 / 吨）", dates: goldDates, series: [
        { name: "万盎司", data: gold.map((r) => r.gold_oz_wan), color: "#e1ac24" },
        { name: "吨", data: gold.map((r) => r.gold_tons), color: "#8b6fc7", connectNulls: true },
      ], options: { yAxis: [{ type: "value", scale: true }, { type: "value", scale: true }] } },
    ], "sec-gold");

    // SCFI
    const scfi = s.scfi;
    const scfiDates = scfi.map((r) => r.date);
    const scfiStats = windowStats(scfi.map((r) => r.scfi));
    const ccfiLatest = scfi.filter((r) => r.ccfi != null).slice(-1)[0];
    simpleSection(root, "集运运价 · SCFI 出口集装箱运价指数", `${scfi.length} 期 · ${scfiDates[0]} ~ ${scfiDates[scfiDates.length - 1]}`, [
      { label: "最新 SCFI", value: fmt(scfiStats.latest), unit: "点", sub: scfiDates[scfiDates.length - 1] },
      { label: "环比上期", value: fmtSigned(scfiStats.delta), unit: "点", change: fmtSigned((scfiStats.delta / (scfiStats.latest - scfiStats.delta)) * 100) + "%", dir: dirOf(scfiStats.delta || 0) },
      { label: "区间最高", value: fmt(scfiStats.max), unit: "点" },
      { label: "区间最低", value: fmt(scfiStats.min), unit: "点" },
      { label: "CCFI 结算指数（参照）", value: ccfiLatest ? fmt(ccfiLatest.ccfi) : "--", unit: "点", sub: ccfiLatest ? ccfiLatest.date : "" },
    ], [
      { kind: "line", heading: "SCFI 综合指数走势（点）· CCFI 结算指数参照", dates: scfiDates, series: [
        { name: "SCFI", data: scfi.map((r) => r.scfi), color: "#27a9b8" },
        { name: "CCFI", data: scfi.map((r) => r.ccfi), color: "#d89024" },
      ] },
    ], "sec-scfi");

    // 长江电力
    const cyp = s.yangtze_power;
    const cypLatest = cyp[cyp.length - 1];
    const inflowRow = cyp.filter((r) => r.inflow != null).slice(-1)[0];
    const genRow = cyp.filter((r) => r.total_gen_q != null).slice(-1)[0];
    const sxRow = cyp.filter((r) => r.sanxia_q != null).slice(-1)[0];
    simpleSection(root, "长江电力 · 季度来水与发电量完成情况", `${cyp.length} 个季度 · ${cyp[0].period_code_q} ~ ${cypLatest.period_code_q} · 发电量均为当季单季度值`, [
      { label: "最新公告", value: cypLatest.period_code_q, sub: cypLatest.report_date },
      { label: "三峡来水总量", value: inflowRow ? fmt(inflowRow.inflow) + " 亿m³" : "--", sub: inflowRow ? `${inflowRow.period_name_q || inflowRow.inflow_desc || ""}${inflowRow.inflow_yoy != null ? " · 同比 " + fmtSigned(inflowRow.inflow_yoy) + "%" : ""}` : "" },
      { label: "梯级电站发电量 · 当季", value: genRow ? fmt(genRow.total_gen_q) + " 亿kWh" : "--", sub: genRow && genRow.total_gen_q_yoy != null ? "同比 " + fmtSigned(genRow.total_gen_q_yoy) + "%" : "" },
      { label: "三峡电站发电量 · 当季", value: sxRow ? fmt(sxRow.sanxia_q) + " 亿kWh" : "--", sub: sxRow && sxRow.sanxia_q_yoy != null ? "同比 " + fmtSigned(sxRow.sanxia_q_yoy) + "%" : "" },
    ], [
      { kind: "bar", heading: "三峡水库来水总量（亿立方米）", note: "公告披露口径 · 多为累计值", dates: cyp.map((r) => r.period_code_q), series: [{ name: "来水总量", data: cyp.map((r) => r.inflow), color: "#2f80c7" }] },
      { kind: "bar", heading: "梯级电站总发电量（亿千瓦时）", note: "当季单季度值", dates: cyp.map((r) => r.period_code_q), series: [
        { name: "梯级总发电量", data: cyp.map((r) => r.total_gen_q), color: "#258ec1" },
        { name: "三峡电站", data: cyp.map((r) => r.sanxia_q), color: "#d89024" },
      ] },
    ], "sec-cyp");

    // 三峡水位
    const tg = s.three_gorges_level;
    const tgLatest = tg[tg.length - 1];
    simpleSection(root, "三峡水库 · 实时水位", `${tg.length} 条记录 · ${tg[0].datetime} ~ ${tgLatest.datetime} · 长江水文网实时`, [
      { label: "最新水位", value: fmt(tgLatest.level), unit: "m", sub: tgLatest.datetime },
      { label: "出库流量", value: tgLatest.outflow != null ? fmtInt(tgLatest.outflow) : "--", unit: "m³/s", sub: "长江水文网实时" },
      { label: "数据点数", value: fmtInt(tg.length), unit: "条", sub: `自 ${tg[0].datetime}` },
    ], [
      { kind: "line", heading: "三峡水库坝前水位（米）", dates: tg.map((r) => r.datetime), series: [{ name: "坝前水位", data: tg.map((r) => r.level), color: "#1ba184" }] },
    ], "sec-tg");

    root.appendChild(el("div", "chart-foot se-mirror-foot",
      `<p>本页为 <a href="https://stockeasy.top/dash#sec-hs300" target="_blank" rel="noreferrer">年华数据仪表盘（stockeasy.top，需登录）</a> 的完整镜像快照，格式与板块与原站一致；快照由计划任务自动刷新。</p>`));

    bindResize();
    setTimeout(() => STATE.charts.forEach((c) => c.resize()), 60);
  }

  function ensureEcharts() {
    if (window.echarts) return Promise.resolve();
    return new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "./vendor/echarts.min.js";
      script.onload = () => resolve();
      script.onerror = () => reject(new Error("echarts 加载失败（CDN 与本地均不可用）"));
      document.head.appendChild(script);
    });
  }

  window.renderStockeasyMirror = function (root) {
    return ensureEcharts()
      .then(ensureData)
      .then((data) => {
        if (!window.echarts) throw new Error("echarts 未加载");
        render(root, data);
      })
      .catch((error) => {
        root.replaceChildren(el("p", "se-error", "镜像数据载入失败：" + error.message));
      });
  };
})();
