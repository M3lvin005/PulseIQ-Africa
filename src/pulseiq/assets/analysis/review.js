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
    draw(points);
  }
  function draw(points) {
    const selectedMonth = byId("chart-month").value;
    const observed = points.filter(point => point.transaction_value !== null);
    const svg = svgNode("svg", {viewBox:"0 0 800 300", role:"img", "aria-labelledby":"chart-description"});
    svg.append(svgNode("title", {id:"chart-description"}, "Monthly observed transaction value. Use Inspect month for exact values; the table includes every month."));
    const values = observed.map(point => point.transaction_value);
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
      if (byId("chart-mode").value === "bar") {
        const width = Math.max(2, Math.min(36, 500 / points.length));
        const bar = svgNode("rect", {x:px-width/2,y:Math.min(py,zero),width,height:Math.max(1,Math.abs(py-zero)),class:"bar"});
        bar.append(svgNode("title", {}, describe(point))); svg.append(bar);
      } else {
        segment.push(`${px},${py}`);
        const circle = svgNode("circle", {cx:px,cy:py,r:point.month === selectedMonth ? 6 : 3,class:point.month === selectedMonth ? "selected" : "point"});
        circle.append(svgNode("title", {}, describe(point))); svg.append(circle);
      }
    });
    flush();
    byId("monthly-chart").replaceChildren(svg);
    const selected = points.find(point => point.month === selectedMonth);
    byId("chart-selection").textContent = selected ? describe(selected) : "Choose an observed month.";
  }
  byId("chart-mode").addEventListener("change", () => draw(observations()));
  byId("chart-window").addEventListener("change", render);
  byId("chart-month").addEventListener("change", () => draw(observations()));
  render();
})();
