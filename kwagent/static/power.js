// 전력수요 화면 그래프 (Chart.js). 자료는 페이지 안 <script id="pdata"> JSON.
(function () {
  const el = document.getElementById("pdata");
  const c = document.getElementById("p-chart");
  if (!el || !c || !window.Chart) return;
  const D = JSON.parse(el.textContent);
  const narrow = window.matchMedia("(max-width: 640px)").matches;
  const kwMark = document.querySelector('meta[name="copyright"]');
  if (kwMark) Chart.register({ id: "kwMark", afterDraw(ch) {
    const { ctx } = ch; ctx.save(); ctx.font = "10px 'Noto Sans KR', sans-serif"; ctx.fillStyle = "rgba(110,120,130,0.55)";
    ctx.textAlign = "right"; ctx.textBaseline = "bottom"; ctx.fillText(kwMark.content + " · kwagent", ch.width - 2, ch.height - 1);
    ctx.restore();
  } });
  Chart.defaults.font.family = "'Noto Sans KR', system-ui, sans-serif";
  Chart.defaults.font.size = narrow ? 11 : 12;
  Chart.defaults.layout.padding = { bottom: 14 };
  Chart.defaults.color = "#5b6670";
  const lab = (s) => { const d = new Date(s + "T00:00:00"); return (d.getMonth() + 1) + "." + d.getDate(); };
  const dates = [...D.recent.map((r) => r.date), ...D.days.map((x) => x.date)];
  const idx = Object.fromEntries(dates.map((d, i) => [d, i]));
  const arr = () => dates.map(() => null);
  const act = arr(), q10 = arr(), q50 = arr(), q90 = arr(), nor = arr();
  D.recent.forEach((r) => { act[idx[r.date]] = r.actual / 1000; });
  D.days.forEach((x) => { const i = idx[x.date]; q10[i] = x.q10 / 1000; q50[i] = x.q50 / 1000; q90[i] = x.q90 / 1000; nor[i] = x.normal / 1000; });
  const first15 = D.days.find((x) => x.lead >= 15);
  const zone = { id: "zone", beforeDatasetsDraw(ch) {
    if (!first15) return; const { ctx, chartArea: a, scales: { x } } = ch;
    const x0 = x.getPixelForValue(idx[first15.date]) - 4; ctx.save(); ctx.fillStyle = "rgba(120,130,140,0.07)";
    ctx.fillRect(x0, a.top, a.right - x0, a.bottom - a.top); ctx.fillStyle = "#9aa3ac"; ctx.font = "11px 'Noto Sans KR'";
    ctx.fillText("15일~ 경향", x0 + 6, a.top + 14); ctx.restore();
  } };
  const byDate = Object.fromEntries(D.days.map((x) => [x.date, x]));
  new Chart(c, {
    type: "line",
    data: { labels: dates.map(lab), datasets: [
      { label: "실제", data: act, borderColor: "#1f2937", backgroundColor: "#1f2937", borderWidth: 2, pointRadius: 2, spanGaps: false },
      { label: "10%", data: q10, borderWidth: 0, pointRadius: 0, fill: false },
      { label: "범위", data: q90, borderWidth: 0, pointRadius: 0, fill: "-1", backgroundColor: "rgba(47,111,219,0.16)" },
      { label: "예측", data: q50, borderColor: "#2f6fdb", backgroundColor: "#2f6fdb", borderWidth: 2.2, pointRadius: narrow ? 1.5 : 2.5 },
      { label: "평년", data: nor, borderColor: "#9aa3ac", borderDash: [5, 4], borderWidth: 1.4, pointRadius: 0 },
    ] },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      interaction: { mode: "index", intersect: false },
      scales: { x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: narrow ? 7 : 14 } },
                y: { title: { display: !narrow, text: "GW" }, grid: { color: "#eef0f3" } } },
      plugins: {
        legend: { labels: { filter: (it) => it.text !== "10%" && it.text !== "범위", boxWidth: 12, font: { size: 11 } } },
        tooltip: { backgroundColor: "rgba(24,30,38,.94)", padding: 10, filter: (it) => it.dataset.label !== "10%" && it.dataset.label !== "범위",
          callbacks: {
            title: (it) => { const d = dates[it[0].dataIndex], x = byDate[d]; return x ? `${x.label} · ${x.lead ? x.lead + "일 뒤" : "오늘(어제 발표 예측)"}` : lab(d) + " (실제)"; },
            label: (ctx) => ctx.raw == null ? null : ` ${ctx.dataset.label}: ${ctx.raw.toFixed(1)} GW`,
            footer: (it) => { const x = byDate[dates[it[0].dataIndex]]; return x ? `범위 ${(x.q10 / 1000).toFixed(1)}~${(x.q90 / 1000).toFixed(1)} GW` : ""; },
          } },
      },
    },
    plugins: [zone],
  });
  // 수도권 vs 비수도권
  const cc = document.getElementById("p-cap");
  if (cc && D.capital) {
    const L = D.days.filter((x) => x.lead >= 1).map((x) => lab(x.date));   // 권역은 내일부터
    const mk = (o) => { let chart = null; const draw = () => { if (chart || !cc.offsetParent) return;
      chart = new Chart(cc, o); }; return draw; };
    const draw = mk({ type: "line", data: { labels: L, datasets: [
        { label: "수도권", data: D.capital.map((v) => v / 1000), borderColor: "#c9473b", backgroundColor: "#c9473b", borderWidth: 2, pointRadius: 1.5 },
        { label: "비수도권", data: D.noncap.map((v) => v / 1000), borderColor: "#2f6fdb", backgroundColor: "#2f6fdb", borderWidth: 2, pointRadius: 1.5 } ] },
      options: { responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: "index", intersect: false },
        scales: { x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: narrow ? 6 : 10 } },
                  y: { title: { display: !narrow, text: "GW" }, grid: { color: "#eef0f3" } } },
        plugins: { legend: { labels: { boxWidth: 12, font: { size: 11 } } },
          tooltip: { backgroundColor: "rgba(24,30,38,.94)", padding: 10, callbacks: {
            label: (ctx) => ` ${ctx.dataset.label}: ${ctx.raw.toFixed(1)} GW`,
            footer: (it) => { const a = it[0] && D.capital[it[0].dataIndex], b = it[0] && D.noncap[it[0].dataIndex];
              return a ? `수도권 몫 ${(a / (a + b) * 100).toFixed(1)}%` : ""; } } } } } });
    // 탭이 숨겨진 채로 그리면 크기가 0 → 탭을 눌러 보일 때 그림
    document.querySelectorAll(".seg button[data-k=cap]").forEach((b) => b.addEventListener("click", () => setTimeout(draw, 0)));
    draw();
  }
})();

// 이유 알약을 누르면 자세한 설명(휴대폰은 마우스 올리기가 없어서)
document.addEventListener("click", (e) => {
  const p = e.target.closest(".wp[title]");
  if (!p) return;
  let t = document.getElementById("kwToast");
  if (!t) { t = document.createElement("div"); t.id = "kwToast"; t.setAttribute("role", "status"); document.body.appendChild(t); }
  t.textContent = p.title; t.className = "show"; clearTimeout(t._t); t._t = setTimeout(() => { t.className = ""; }, 4000);
});
