"use strict";
const $ = (id) => document.getElementById(id);
const catalog = JSON.parse($("catalog").textContent);
const percent = (n) => (n == null ? "不可计算" : n + "%");
const signed = (n) => (n == null ? "不可计算" : (n > 0 ? "+" : "") + n);
const tone = (n) => (n > 0 ? "up" : n < 0 ? "down" : "");
const names = { demo: "主样本", volume: "评论量翻倍", mix: "平台构成变化", edge: "异常样本" };
let current,
  scope,
  chart,
  token,
  generation = 0,
  quoteRequest = 0,
  page = 1;
function node(tag, text, cls = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = cls;
  return el;
}
function options(id, values, first) {
  const el = $(id);
  el.replaceChildren();
  if (first) el.add(new Option(first, ""));
  for (const value of values) el.add(new Option(value, value));
}
function status(text = "") {
  $("status").textContent = text;
  $("status").hidden = !text;
}
async function post(url, body, headers = {}) {
  const res = await fetch(url, { method: "POST", body, headers });
  if (!res.ok) {
    const error = await res.json().catch(() => ({}));
    throw new Error(error.detail || "请求失败，请检查本地服务");
  }
  return res.json();
}
const query = (url) => post(url, JSON.stringify(scope), { "Content-Type": "application/json" });
function invalidate() {
  generation++;
  quoteRequest++;
  $("report").hidden = true;
  $("records").replaceChildren();
  status("筛选已修改，请更新对比。");
}
function selectSnapshot(auto = true) {
  invalidate();
  current = catalog.find((s) => s.id === Number($("snap").value));
  const s = current;
  $("source").textContent =
    s.app === "learn" && names[s.channel] ? names[s.channel] + " · " + s.channel : s.channel;
  $("cutoff").textContent = "收录截止 " + s.cutoff + "　·　" + s.label;
  options("base", s.versions);
  options("target", s.versions);
  $("target").selectedIndex = s.ordered ? 1 : -1;
  options("platform", s.platforms, s.platforms.length ? "全部平台" : "缺少平台字段，无法筛选");
  $("platform").disabled = !s.platforms.length;
  $("start").value = s.start;
  $("end").value = s.end;
  if (s.versions.length < 2) return status("此快照不足两个已知版本，无法对比。");
  if (!s.ordered) return status("缺少发布顺序，请手动选择基准与对比版本。");
  if (auto) update();
}
async function update() {
  invalidate();
  const id = generation;
  if (!$("target").value) return status("请选择对比版本");
  scope = { snapshot_id: current.id };
  for (const field of ["base", "target", "start", "end", "platform"]) scope[field] = $(field).value;
  status("正在计算…");
  try {
    const data = await query("/compare");
    if (generation !== id) return;
    status();
    $("report").hidden = false;
    draw(data);
    loadQuotes();
  } catch (error) {
    if (generation === id) status(error.message);
  }
}
function draw(data) {
  const [a, b] = data.groups;
  $("scope").textContent = [
    current.app,
    current.channel,
    "快照 #" + current.id,
    scope.platform || "全部平台",
    data.complete_week ? "完整自然周" : "自定义时间窗",
    "Asia/Shanghai",
  ].join("　·　");
  $("exclusions").textContent =
    "排除　未知版本 " +
    data.unknown +
    " 条　/　缺评分 " +
    a.version +
    " 版 " +
    a.missing +
    " 条，" +
    b.version +
    " 版 " +
    b.missing +
    " 条";
  $("warning").hidden = !data.warnings.length;
  $("warning").textContent = data.warnings.join("　·　");
  $("delta").textContent = signed(data.delta);
  $("delta").className = tone(data.delta);
  $("unit").textContent =
    data.delta == null ? "存在零分母" : "个百分点" + (data.delta === 0 ? " · 低分率持平" : "");
  if (!chart) {
    chart = echarts.init($("chart"), null, { renderer: "svg" });
    chart.on("click", (event) => drill(scope[event.dataIndex === 0 ? "base" : "target"], ""));
    new ResizeObserver(() => chart.resize()).observe($("chart"));
  }
  chart.resize();
  chart.setOption(
    {
      animation: false,
      grid: { top: 7, bottom: 22, left: 8, right: 65, containLabel: true },
      xAxis: {
        type: "value",
        min: 0,
        axisLabel: { formatter: "{value}%", color: "#637684" },
        splitLine: { lineStyle: { color: "#ebeff2" } },
      },
      yAxis: {
        type: "category",
        inverse: true,
        data: [a.version, b.version],
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: "#192f3b", fontWeight: "bold", width: 65, overflow: "truncate" },
      },
      series: [
        {
          type: "bar",
          barWidth: 24,
          itemStyle: { borderRadius: [0, 5, 5, 0] },
          label: { show: true, position: "right", fontWeight: "bold", fontSize: 14, formatter: "{c}%" },
          data: data.groups.map((g, i) => ({
            value: g.rate,
            itemStyle: { color: i ? "#00977f" : "#7791a6" },
          })),
        },
      ],
    },
    true,
  );
  $("counts").replaceChildren();
  for (const g of data.groups) {
    const btn = node("button", g.version + "　" + g.low + " / " + g.rated + "　" + percent(g.rate));
    btn.onclick = () => drill(g.version, "");
    $("counts").append(btn);
  }
  $("strata").replaceChildren();
  for (const row of data.platforms) {
    $("strata").append(
      node(
        "div",
        row.platform +
          "　" +
          row.rates.map((v, i) => percent(v) + "（" + row.rated[i] + " 条）").join(" → "),
      ),
    );
  }
  $("check").textContent = data.checked ? "✓ 贡献合计 " + signed(data.delta) + " 个百分点" : "分母不足";
  $("thA").textContent = a.version;
  $("thB").textContent = b.version;
  const summary = data.summary;
  $("summary").textContent = summary
    ? summary.issue +
      "贡献 " +
      signed(summary.change) +
      " 个百分点，其余主问题合计 " +
      signed(summary.rest) +
      " 个百分点。"
    : "以各版本全部有评分评论为分母。";
  $("topics").replaceChildren();
  const max = Math.max(1, ...data.issues.map((i) => Math.abs(i.delta)));
  for (const issue of data.issues) {
    const tr = node("tr", ""),
      first = node("td", ""),
      btn = node("button", issue.issue);
    btn.onclick = () => drill("", issue.issue);
    first.append(btn);
    tr.append(first);
    issue.counts.forEach((n, i) => {
      const td = node("td", n + " / " + data.groups[i].rated + " · " + percent(issue.shares[i]));
      tr.append(td);
    });
    const last = node("td", signed(issue.delta), tone(issue.delta));
    const bar = node("i", "", "bar");
    bar.style.width = (60 * Math.abs(issue.delta)) / max + "%";
    last.prepend(bar);
    tr.append(last);
    $("topics").append(tr);
  }
  if (!data.issues.length) $("topics").append(node("tr", "暂无低分主问题"));
  options("quoteVersion", [a.version, b.version], "两个版本");
  options(
    "quoteTopic",
    data.issues.map((i) => i.issue),
    "全部主问题",
  );
}
function drill(version, issue) {
  $("quoteVersion").value = version;
  $("quoteTopic").value = issue;
  loadQuotes(1, true);
}
async function loadQuotes(number = 1, scroll = false) {
  const id = ++quoteRequest;
  const params = new URLSearchParams({
    version: $("quoteVersion").value,
    issue: $("quoteTopic").value,
    page: number,
  });
  $("records").replaceChildren();
  $("prev").disabled = $("next").disabled = true;
  $("total").textContent = "读取中";
  try {
    const data = await query("/evidence?" + params);
    if (quoteRequest !== id) return;
    page = data.page;
    $("total").textContent = "· " + data.total + " 条";
    $("page").textContent = page + " / " + Math.max(1, Math.ceil(data.total / 10));
    $("prev").disabled = page <= 1;
    $("next").disabled = page * 10 >= data.total;
    $("query").textContent = "快照 #" + scope.snapshot_id + " · 原文筛选 " + data.evidence_filter_id;
    for (const r of data.rows) {
      const record = node("article", "", "record"),
        meta = node("div", "");
      meta.append(
        node("b", r.rating + " 星"),
        node("strong", r.main_issue),
        node("span", r.version + "　" + (r.platform || "未知平台")),
        node("span", r.posted_at.replace("T", " ")),
        node("span", "ID " + r.external_id + "　·　修订 #" + r.id),
      );
      record.append(meta, node("span", r.text));
      $("records").append(record);
    }
    if (!data.total) $("records").append(node("p", "当前范围没有匹配的低分评论。"));
    if (scroll) $("quotes").scrollIntoView();
  } catch (error) {
    if (quoteRequest === id) $("total").textContent = error.message;
  }
}
function formData() {
  const data = new FormData(),
    mapping = {};
  for (const input of document.querySelectorAll("[data-field]")) {
    if (input.value.trim()) mapping[input.dataset.field] = input.value.trim();
  }
  data.append("mapping", JSON.stringify(mapping));
  if ($("originTime").value!=="unknown" || $("originName").value!=="local" || $("sampled").checked || $("complete").checked) {
    data.append("source",JSON.stringify({name:$("originName").value.trim(),precision:$("originTime").value,zone:$("originTime").value==="minute"?"Asia/Shanghai":"unknown",sampled:$("sampled").checked,complete:$("complete").checked,start:$("since").value||null,end:$("until").value||null}));
  }
  data.append("file", $("file").files[0]);
  return data;
}
$("open").onclick = () => $("upload").showModal();
$("close").onclick = () => $("upload").close();
$("importForm").oninput = () => {
  token = null;
  $("confirm").disabled = true;
  $("preview").replaceChildren();
};
$("importForm").onsubmit = async (event) => {
  event.preventDefault();
  const box = $("preview");
  $("confirm").disabled = true;
  try {
    const p = await post("/imports/preview", formData());
    token = p.token;
    box.replaceChildren(
      node(
        "strong",
        p.app +
          " / " +
          p.channel +
          "　" +
          Object.entries(p.counts)
            .map(([k, v]) => k + " " + v)
            .join("　"),
      ),
    );
    box.append(node("p", p.message));
    $("confirm").textContent = ["replay", "unchanged"].includes(p.status) ? "打开已有快照" : "确认导入";
    for (const s of p.samples)
      box.append(
        node(
          "p",
          "第 " +
            s.line +
            " 行　" +
            (s.version || "未知版本") +
            " · " +
            (s.rating || "未评分") +
            "　" +
            s.text,
        ),
      );
    for (const n of p.notes) box.append(node("p", "第 " + n.line + " 行　" + n.kind + " · " + n.reason));
    $("confirm").disabled = !p.can_confirm;
  } catch (error) {
    box.textContent = error.message;
  }
};
$("confirm").onclick = async () => {
  $("confirm").disabled = true;
  try {
    const result = await post("/imports/" + token + "/confirm", formData(), { "X-Lens-Confirm": "1" });
    location.href = "/?snapshot=" + result.snapshot_id;
  } catch (error) {
    $("preview").textContent = error.message;
  }
};
$("filters").oninput = invalidate;
$("filters").onsubmit = (event) => {
  event.preventDefault();
  update();
};
$("snap").onchange = selectSnapshot;
$("quoteVersion").onchange = $("quoteTopic").onchange = () => loadQuotes();
$("prev").onclick = () => loadQuotes(page - 1, true);
$("next").onclick = () => loadQuotes(page + 1, true);
for (const s of catalog) $("snap").add(new Option(s.app + " / " + s.channel + " / #" + s.id, s.id));
if (catalog.length) {
  const wanted = Number(new URLSearchParams(location.search).get("snapshot"));
  $("snap").value = (
    catalog.find((s) => s.id === wanted) ||
    catalog.find((s) => s.app === "learn" && s.channel === "demo") ||
    catalog[0]
  ).id;
  selectSnapshot();
} else {
  $("filters").hidden = true;
  status("暂无快照，请先导入本地 CSV。");
}
