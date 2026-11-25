"use strict";
(() => {
  const byId = id => document.getElementById(id);
  const monthly = analysisConfig.monthly;
  const ns = "http://www.w3.org/2000/svg";
  function svgNode(tag, attributes = {}, text = null) {
    const node = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value));
    if (text !== null) node.textContent = text;
    return node;
  }
  function observations() {
    const count = byId("chart-window").value;
    return count === "all" ? monthly : monthly.slice(-Number(count));
  }
  function describe(point) {
    return point.transaction_value === null
      ? `${point.month}: no usable observations; value unavailable.`
      : `${point.month}: ${point.transaction_value} ${analysisConfig.currency}; ${point.records} records.`;
  }
  function render() {
    const points = observations();
    const old = byId("chart-month").value;
    byId("chart-month").replaceChildren();
    for (const point of points) {
      const option = document.createElement("option");
      option.value = point.month; option.textContent = point.month;
      byId("chart-month").append(option);
    }
    byId("chart-month").value = points.some(point => point.month === old) ? old : points.at(-1).month;
    const previous = byId("comparison-month").value;
    byId("comparison-month").replaceChildren();
    for (const point of monthly) {
      const option = document.createElement("option");
      option.value = point.month; option.textContent = point.month;
      byId("comparison-month").append(option);
    }
    byId("comparison-month").value = monthly.some(point => point.month === previous)
      ? previous : monthly[Math.max(0, monthly.length - 2)].month;
    draw(points);
  }
  function draw(points) {
    const selectedMonth = byId("chart-month").value;
    const observed = points.filter(point => point.transaction_value !== null);
    const svg = svgNode("svg", {viewBox:"0 0 800 300", role:"img", "aria-labelledby":"chart-description"});
    const mode = byId("chart-mode").value;
    svg.append(svgNode("title", {id:"chart-description"}, mode === "bridge"
      ? "Monthly value bridge. Bars connect adjacent observed month totals; missing months break the bridge. Use native month controls and the exact table."
      : "Monthly observed transaction value. Use Inspect month for exact values; the table includes every month."));
    const values = observed.map(point => point.transaction_value);
    if (mode === "bridge") {
      const beforeWindow = monthly[monthly.indexOf(points[0]) - 1];
      if (beforeWindow && beforeWindow.transaction_value !== null) values.push(beforeWindow.transaction_value);
    }
    const low = Math.min(0, ...values), high = Math.max(0, ...values);
    const span = high - low || 1;
    const x = index => 90 + index * 670 / Math.max(1, points.length - 1);
    const y = value => 250 - (value - low) * 220 / span;
    const zero = y(0);
    svg.append(svgNode("line", {x1:80,x2:775,y1:zero,y2:zero,class:"axis"}));
    svg.append(svgNode("text", {x:5,y:35}, String(high)));
    svg.append(svgNode("text", {x:5,y:250}, String(low)));
    svg.append(svgNode("text", {x:90,y:285}, points[0].month));
    svg.append(svgNode("text", {x:760,y:285,"text-anchor":"end"}, points.at(-1).month));
    let segment = [];
    const flush = () => {
      if (segment.length > 1) svg.append(svgNode("polyline", {points:segment.join(" "),class:"series"}));
      segment = [];
    };
    points.forEach((point,index) => {
      if (point.transaction_value === null) { flush(); return; }
      const px = x(index), py = y(point.transaction_value);
      if (mode === "bar" || mode === "bridge") {
        const preceding = monthly[monthly.indexOf(point) - 1];
        if (mode === "bridge" && (!preceding || preceding.transaction_value === null)) return;
        const start = mode === "bridge" ? y(preceding.transaction_value) : zero;
        const width = Math.max(2, Math.min(36, 500 / points.length));
        const selected = point.month === selectedMonth;
        const bar = svgNode("rect", {x:px-width/2,y:Math.min(py,start),width,height:Math.max(1,Math.abs(py-start)),class:selected ? "bar selected-bar" : "bar"});
        bar.append(svgNode("title", {}, mode === "bridge"
          ? `${preceding.month} to ${point.month}: ${point.transaction_value - preceding.transaction_value} ${analysisConfig.currency}. ${describe(point)}`
          : describe(point)));
        bar.addEventListener("click", () => select(point.month)); svg.append(bar);
        if (mode === "bridge") svg.append(svgNode("line", {x1:px-width/2,x2:px+width/2,y1:start,y2:start,class:"bridge-start"}));
      } else {
        segment.push(`${px},${py}`);
        const circle = svgNode("circle", {cx:px,cy:py,r:point.month === selectedMonth ? 6 : 3,class:point.month === selectedMonth ? "selected" : "point"});
        circle.append(svgNode("title", {}, describe(point)));
        circle.addEventListener("click", () => select(point.month)); svg.append(circle);
      }
    });
    flush();
    byId("monthly-chart").replaceChildren(svg);
    const selected = points.find(point => point.month === selectedMonth);
    const hasBridge = points.some(point => {
      const preceding = monthly[monthly.indexOf(point) - 1];
      return point.transaction_value !== null && preceding && preceding.transaction_value !== null;
    });
    byId("chart-selection").textContent = (mode === "bridge" && !hasBridge
      ? "Bridge unavailable: there are no adjacent observed month pairs in this window. " : "")
      + (selected ? describe(selected) : "Choose an observed month.");
    const previous = monthly.find(point => point.month === byId("comparison-month").value);
    const comparison = byId("chart-comparison");
    if (!selected || !previous || selected.transaction_value === null || previous.transaction_value === null) {
      comparison.textContent = "Comparison unavailable: both months need usable observations; missing months are not zero.";
    } else if (selected.month === previous.month) {
      comparison.textContent = "Choose two different months to compare.";
    } else {
      const delta = selected.transaction_value - previous.transaction_value;
      const percentage = delta / Math.abs(previous.transaction_value) * 100;
      const percent = previous.transaction_value === 0 ? "Percentage change unavailable because the comparison value is zero."
        : !Number.isFinite(percentage) ? "Percentage change exceeds the supported numeric range."
        : `Change relative to the absolute comparison value: ${percentage.toFixed(2)}%.`;
      comparison.textContent = Number.isFinite(delta)
        ? `${previous.month} → ${selected.month}: ${delta} ${analysisConfig.currency}. ${percent}`
        : "Comparison unavailable: the difference exceeds the supported numeric range.";
    }
    document.querySelectorAll("tr[data-month]").forEach(row => {
      row.classList.toggle("inspected-month", row.dataset.month === selectedMonth);
      if (row.dataset.month === selectedMonth) row.setAttribute("aria-current", "true");
      else row.removeAttribute("aria-current");
    });
  }
  function select(month) { byId("chart-month").value = month; draw(observations()); }
  byId("chart-mode").addEventListener("change", () => draw(observations()));
  byId("chart-window").addEventListener("change", render);
  byId("chart-month").addEventListener("change", () => draw(observations()));
  byId("comparison-month").addEventListener("change", () => draw(observations()));
  render();
})();
