// 실적 비교 화면: 매일 낸 예측 vs 실적, 과거 백테스트(해 고르기). 자료는 <script id="cdata">.
(function () {
  const el = document.getElementById("cdata");
  if (!el || !window.Chart) return;
  const D = JSON.parse(el.textContent);
  const narrow = window.matchMedia("(max-width: 640px)").matches;
  const kwMark = document.querySelector('meta[name="copyright"]');
  if (kwMark) Chart.register({ id: "kwMark", afterDraw(ch) {
    const { ctx } = ch; ctx.save(); ctx.font = "10px 'Noto Sans KR', sans-serif"; ctx.fillStyle = "rgba(110,120,130,0.55)";
    ctx.textAlign = "right"; ctx.textBaseline = "bottom"; ctx.fillText(kwMark.content + " · kwagent", ch.width - 2, ch.height - 1);
    ctx.restore(); } });
  Chart.defaults.font.family = "'Noto Sans KR', system-ui, sans-serif";
  Chart.defaults.font.size = narrow ? 11 : 12;
  Chart.defaults.layout.padding = { bottom: 14 };
  Chart.defaults.color = "#5b6670";
  const lab = (s) => { const d = new Date(s + "T00:00:00"); return (d.getMonth() + 1) + "." + d.getDate(); };
  const gw = (x) => (x == null ? null : x / 1000);
  const tip = { backgroundColor: "rgba(24,30,38,.94)", padding: 10 };
  const charts = {};

  function opsChart(kind) {
    const c = document.getElementById("c-ops-" + kind), R = (D[kind] || {}).ops;
    if (!c || !R || charts["ops" + kind] || !c.offsetParent) return;
    charts["ops" + kind] = new Chart(c, { type: "line",
      data: { labels: R.map((r) => lab(r.date)), datasets: [
        { label: "범위 10%", data: R.map((r) => gw(r.q10)), borderWidth: 0, pointRadius: 0 },
        { label: "범위", data: R.map((r) => gw(r.q90)), borderWidth: 0, pointRadius: 0, fill: "-1", backgroundColor: "rgba(47,111,219,0.15)" },
        { label: "하루 전 예측", data: R.map((r) => gw(r.q50)), borderColor: "#2f6fdb", backgroundColor: "#2f6fdb", borderWidth: 2, pointRadius: 3 },
        { label: "실적", data: R.map((r) => gw(r.actual)), borderColor: "#1f2937", backgroundColor: "#1f2937", borderWidth: 2.2, pointRadius: 3 } ] },
      options: { responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: "index", intersect: false },
        scales: { x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true } }, y: { title: { display: !narrow, text: "GW" }, grid: { color: "#eef0f3" } } },
        plugins: { legend: { labels: { filter: (it) => !it.text.startsWith("범위"), boxWidth: 12, font: { size: 11 } } },
          tooltip: { ...tip, filter: (it) => !it.dataset.label.startsWith("범위"), callbacks: {
            label: (ctx) => ` ${ctx.dataset.label}: ${ctx.raw.toFixed(1)} GW`,
            footer: (it) => { const r = R[it[0].dataIndex]; return `오차 ${((r.q50 - r.actual) / r.actual * 100).toFixed(1)}% · 범위 ${(r.q10 / 1000).toFixed(1)}~${(r.q90 / 1000).toFixed(1)}`; } } } } } });
  }

  function btChart(kind, year) {
    const c = document.getElementById("c-bt-" + kind), B = (D[kind] || {}).bt;
    if (!c || !B || !c.offsetParent) return;
    const R = B.filter((r) => r[0].startsWith(year));
    if (charts["bt" + kind]) charts["bt" + kind].destroy();
    charts["bt" + kind] = new Chart(c, { type: "line",
      data: { labels: R.map((r) => r[0].slice(5).replace("-", ".")), datasets: [
        { label: "실적", data: R.map((r) => gw(r[1])), borderColor: "#1f2937", borderWidth: 1.4, pointRadius: 0 },
        { label: "백테스트 예측", data: R.map((r) => gw(r[2])), borderColor: "#2f6fdb", borderWidth: 1.4, pointRadius: 0 },
        { label: "평년 날씨로 예측", data: R.map((r) => gw(r[3])), borderColor: "#9aa3ac", borderDash: [4, 3], borderWidth: 1, pointRadius: 0 } ]
        .concat(R.length && R[0].length > 5 ? [
          { label: "7일 전", data: R.map((r) => gw(r[4])), borderColor: "#e08a1e", borderWidth: 1.2, pointRadius: 0, hidden: true },
          { label: "14일 전", data: R.map((r) => gw(r[5])), borderColor: "#8a5cc7", borderWidth: 1.2, pointRadius: 0, hidden: true } ] : []) },
      options: { responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: "index", intersect: false },
        scales: { x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: narrow ? 6 : 12 } },
                  y: { title: { display: !narrow, text: "GW" }, grid: { color: "#eef0f3" } } },
        plugins: { legend: { labels: { boxWidth: 12, font: { size: 11 } } },
          tooltip: { ...tip, callbacks: { title: (it) => R[it[0].dataIndex][0],
            label: (ctx) => ` ${ctx.dataset.label}: ${ctx.raw.toFixed(1)} GW`,
            footer: (it) => { const r = R[it[0].dataIndex]; return `오차 ${((r[2] - r[1]) / r[1] * 100).toFixed(1)}%`; } } } } } });
  }

  function leadChart(kind) {
    const c = document.getElementById("c-lead-" + kind), Y = (D[kind] || {}).lead;
    if (!c || !Y || charts["lead" + kind] || !c.offsetParent) return;
    const ys = Object.keys(Y).sort();
    const S = [["하루 전", "#2f6fdb"], ["7일 전", "#e08a1e"], ["14일 전", "#8a5cc7"], ["평년 날씨", "#b4bcc4"]];
    charts["lead" + kind] = new Chart(c, { type: "bar",
      data: { labels: ys, datasets: S.map(([n, col], i) => ({ label: n, data: ys.map((y) => Y[y][i]), backgroundColor: col, borderRadius: 3 })) },
      options: { responsive: true, maintainAspectRatio: false, animation: false,
        scales: { x: { grid: { display: false } }, y: { beginAtZero: true, title: { display: !narrow, text: "평균 오차 %" }, grid: { color: "#eef0f3" } } },
        plugins: { legend: { labels: { boxWidth: 12, font: { size: 11 } } },
          tooltip: { ...tip, callbacks: { label: (ctx) => ` ${ctx.dataset.label}: ${ctx.raw.toFixed(2)}%` } } } } });
  }

  function draw(kind) {
    opsChart(kind);
    leadChart(kind);
    const on = document.querySelector(`.ysel[data-kind="${kind}"] button.on`);
    if (on && !charts["bt" + kind]) btChart(kind, on.dataset.y);
  }
  document.querySelectorAll(".ysel").forEach((s) => s.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    s.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    btChart(s.dataset.kind, b.dataset.y);
  })));
  document.querySelectorAll(".ktabs button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll(".ktabs button").forEach((x) => x.classList.toggle("on", x === b));
    document.querySelectorAll(".ksec").forEach((s) => { s.hidden = s.dataset.kind !== b.dataset.k; });
    setTimeout(() => draw(b.dataset.k), 0);
  }));
  draw("peak");
})();
