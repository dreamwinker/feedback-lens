"use strict";
const $ = id => document.getElementById(id);
const catalog = JSON.parse($("catalog").textContent);
const fields = ["base", "target", "start", "end", "platform"];
let scope, review, busy = false;
const stateName = {pending:"待审核", published:"已发布", rejected:"已拒绝"};
function el(tag, text, cls) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function options(id, choices) {
  $(id).replaceChildren(...choices.map(([value, title]) => new Option(title, value)));
}
function note(text = "", error = false) {
  $("notice").textContent = text;
  $("notice").className = error ? "error" : "";
}
async function api(url, data) {
  const res = await fetch(url, data === undefined ? {} : {
    method:"POST", headers:{"Content-Type":"application/json","X-Lens-Confirm":"1"},
    body:JSON.stringify(data)
  });
  const out = await res.json();
  if (!res.ok) throw Error(out.detail || "查询失败");
  return out;
}
async function task(fn) {
  if (busy) return;
  busy = true;
  document.querySelector("main").inert = true;
  note("正在处理…");
  try {
    const message = await fn();
    note(message || "");
  } catch (err) {
    note(err.message,true);
  } finally {
    busy = false;
    document.querySelector("main").inert = false;
  }
}
const sources = new Map();
function updateSelection() {
  $("chosen").replaceChildren();
  for (const [key, item] of sources) {
    const row = el("p",item.title+" · "+(item.revisions.map(id=>"#"+id).join("、") || "无命中")+" ");
    const remove = el("button","移除");
    remove.onclick = () => { sources.delete(key); updateSelection(); };
    row.append(remove);
    $("chosen").append(row);
  }
  $("buildReport").textContent = sources.size ? "生成报告（"+sources.size+" 组来源）" : "生成统计报告";
}
$("buildReport").onclick = () => build(false);
$("queueReport").onclick = () => build(true);
function build(background) {
  return task(async()=>{
    const selected = Array.from(sources,([search_id,item])=>({search_id,revisions:item.revisions}));
    const r = await api(background ? "/reports/tasks" : "/reports",{scope,sources:selected});
    location.assign(background ? "/reports#job-"+r.task_id : "/reports/"+r.id+"/view");
  });
}
function clearResults() {
  sources.clear();
  updateSelection();
  scope = review = null;
  $("workspace").hidden = $("review").hidden = $("transition").hidden = true;
  $("hits").replaceChildren();
  $("groups").replaceChildren();
  $("approval").checked = false;
}
async function historyList() {
  const id = $("snap").value;
  const runs = await api("/topics/history/" + id);
  const s = catalog.find(s => s.id == id);
  options("label", [["",s.label], ...runs.filter(r => r.status === "published")
    .map(r => [r.id,"审核 · "+r.id.slice(3,13)])]);
  options("history", [["","选择历史分析或审核记录"],...runs.map(r =>
    [r.id, stateName[r.status]+" · "+r.method+" · "+r.id.slice(3,13)])]);
}
async function selectSnapshot() {
  clearResults();
  const s = catalog.find(s => s.id == $("snap").value);
  if (!s) return "请载入演示或在版本对比页导入 CSV。";
  for (const key of ["base","target"]) options(key,s.versions.map(v=>[v,v]));
  $("target").selectedIndex = s.ordered ? 1 : -1;
  $("start").value = s.start;
  $("end").value = s.end;
  options("platform",[["","全部平台"],...s.platforms.map(p=>[p,p])]);
  await historyList();
  if (!$("target").value) return "请选择两个版本，再更新范围。";
  return refresh();
}
function line(parent, values, tag = "td") {
  const tr = el("tr","");
  values.forEach(v=>tr.append(el(tag,v)));
  parent.append(tr);
}
function change(x) {
  return x == null ? "不可计算" : (x > 0 ? "+" : "")+x+" 个百分点";
}
async function refresh() {
  clearResults();
  const input = {snapshot_id:Number($("snap").value)};
  for (const k of fields) input[k] = $(k).value;
  input.label_version = $("label").value || catalog.find(s=>s.id===input.snapshot_id).label;
  const m = await api("/compare",input);
  scope = input;
  $("workspace").hidden = false;
  $("scopeNote").textContent = "上海时间 · 标签 "+(input.label_version || $("label").selectedOptions[0].text);
  $("metrics").replaceChildren();
  for (const g of m.groups) {
    const box=el("div",g.version+" 版 · 低分 / 有评分");
    box.append(el("strong",g.low+" / "+g.rated),el("small",g.rate==null?"不可计算":g.rate+"%"));
    $("metrics").append(box);
  }
  const delta=el("div","低分率变化");
  delta.append(el("strong",change(m.delta)),el("small",m.checked?"贡献已核对":"分母不足"));
  $("metrics").append(delta);
  $("headers").replaceChildren();
  $("issues").replaceChildren();
  line($("headers"),["主问题",scope.base,scope.target,"变化"],"th");
  for (const row of m.issues) line($("issues"),[row.issue,...row.counts,change(row.delta)]);
  options("version",[["","两版"],[scope.base,scope.base],[scope.target,scope.target]]);
  options("issue",[["","全部主题"],...m.issues.map(r=>[r.issue,r.issue])]);
  const sample = catalog.find(s=>s.id===scope.snapshot_id);
  const demo = sample.channel==="lab" && sample.app==="learn" ? "演示批次仅含低分样例，不能据此估算产品低分率。 " : "";
  $("caution").textContent=demo+m.warnings.join(" · ");
}
function quote(r) {
  const div=el("div","");
  const cite=el("button","#"+r.id,"cite");
  cite.type="button";
  const bound = {...scope};
  cite.onclick=()=>task(async()=>{
    const exact=await api("/topics/revision/"+r.id+"?"+new URLSearchParams(bound));
    if (exact.text!==r.text || exact.main_issue!==r.main_issue) throw Error("原文已发生变化");
    $("detail").textContent = ["快照 #"+bound.snapshot_id, "修订 #"+r.id+" · "+exact.external_id,
      exact.version+" · "+(exact.platform||"未知平台")+" · "+exact.posted_at,exact.main_issue,exact.text].join("\n");
    $("revision").showModal();
  });
  div.append(cite,el("small",r.version+" · "+(r.platform||"未知平台")+" · "+r.main_issue),el("div",r.text));
  return div;
}
$("searchForm").onsubmit=e=>{ e.preventDefault(); lookup(false); };
$("sample").onclick=()=>lookup(true);
function lookup(sample) {
  task(async()=>{
    $("hits").replaceChildren();
    const params=new URLSearchParams({q:$("query").value,mode:$("mode").value,
      version:$("version").value,issue:$("issue").value});
    const url=sample ? "/evidence?save=true&"+new URLSearchParams({
      version:$("version").value,issue:$("issue").value}) : "/topics/search?"+params;
    const result=await api(url,scope);
    const title=[sample ? "筛选取样 · 第 1 页" : params.get("mode")+" · "+params.get("q"),
      params.get("version")||"两版",params.get("issue")||"全部主题"].join(" · ");
    const checks=[];
    $("hits").append(el("p",result.rows.length ?
      "范围内 "+(result.eligible ?? result.total)+" 条 · 返回 "+result.rows.length+" 条 · "+result.evidence_filter_id :
      "当前范围未找到足够相关的原文，请核对筛选条件。"));
    for (const row of result.rows) {
      const item=el("article","");
      const label=el("label",sample ? "选入" : "选入 · 匹配分 "+row.score.toFixed(3));
      const box=el("input","");
      box.type="checkbox";
      box.checked=true;
      label.prepend(box);
      checks.push(box);
      item.append(quote(row),label);
      $("hits").append(item);
    }
    const add=el("button",checks.length ? "加入所选原文" : "记录本次无命中");
    add.onclick=()=>{
      const revisions=result.rows.filter((r,i)=>checks[i].checked).map(r=>r.id);
      if (checks.length && !revisions.length) return note("请勾选原文",true);
      sources.set(result.search_id,{title,revisions});
      updateSelection();
      note("已更新报告来源。");
    };
    $("hits").append(el("p",title),add);
  });
}
$("searchForm").oninput=()=>$("hits").replaceChildren();
function render(run) {
  review=run;
  $("groups").replaceChildren();
  const editable=run.status==="pending";
  $("approval").checked=false;
  $("actions").hidden=$("guide").hidden=!editable;
  $("actions").style.display=editable?"flex":"none";
  $("review").hidden=false;
  const {clusters, predictions} = run.proposal;
  $("runTitle").textContent = stateName[run.status]+" · "+run.method+" · "+clusters.groups.length+
    " 组 · "+clusters.noise.length+" 条噪声 · "+run.id;
  const byId = new Map(run.rows.map(r=>[r.id,r]));
  function block(title, ids, group, index) {
    if (!ids.length) return;
    const section=el("section","");
    const n = ids.filter(id=>byId.get(id).version===scope.base).length;
    section.append(el("h3",title+"　"+scope.base+" 版 "+n+" 条 / "+scope.target+" 版 "+(ids.length-n)+" 条"));
    if (group && editable) {
      const controls=el("div","","row");
      const name=document.createElement("input");
      name.placeholder="本组审核名称";
      name.maxLength=80;
      const fill=el("button","填入本组","outline");
      fill.onclick=()=>section.querySelectorAll("[data-id]").forEach(input=>input.value=name.value);
      const suggest=el("button","本机 Qwen 建议名称","outline");
      const hint=el("small","");
      suggest.onclick=()=>task(async()=>{
        const res=await api("/topics/analysis/"+run.id+"/suggest/"+index,{});
        hint.textContent="模型建议 · "+res.suggestion+"（待人工核对）";
      });
      controls.append(name,fill,suggest,hint);
      section.append(controls);
    }
    for (const id of ids) {
      const item=el("article","");
      const div=quote(byId.get(id));
      if (id===group?.representative) div.prepend(el("small","代表原文　","pill"));
      const predicted=predictions[run.proposal.ids.indexOf(id)];
      if(predicted!=="未分类") div.append(el("small","分类建议 · "+predicted));
      item.append(div);
      if (editable) {
        const input=document.createElement("input");
        input.placeholder="保留未分类";
        input.maxLength=80;
        input.dataset.id=id;
        input.setAttribute("aria-label","修订 "+id+" 的审核名称");
        item.append(input);
      } else item.append(el("span",run.decision.changes[id] || "保留未分类"));
      section.append(item);
    }
    if (group?.nearest_other!=null) {
      const other=el("div","组外近例 · 相似度 "+group.similarity+" · 请核对是否真的属于同一问题","contrast");
      other.append(quote(byId.get(group.nearest_other)));
      section.append(other);
    }
    $("groups").append(section);
  }
  clusters.groups.forEach((g,i)=>block("候选 "+(i+1),g.members,g,i));
  block("噪声 · 未成组",clusters.noise);
  block("已知主题建议",run.proposal.ids.filter((_,i)=>predictions[i]!=="未分类"));
}
$("discover").onclick=()=>task(async()=>{
  $("review").hidden=true;
  const run=await api("/topics/discover?method="+$("method").value,scope);
  const selected=$("label").value;
  await historyList();
  $("label").value=selected;
  render(run);
  $("history").value=run.id;
});
$("restore").onclick=()=>task(async()=>{
  const id=$("history").value;
  if(!id) return "请先选择一条历史记录。";
  const run=await api("/topics/analysis/"+id);
  for(const k of fields) $(k).value=run.scope[k];
  $("label").value=run.scope.label_version===catalog.find(s=>s.id===run.scope.snapshot_id).label ? "" : run.scope.label_version || "";
  $("method").value=run.method;
  await refresh();
  $("history").value=id;
  render(run);
  return "已恢复审核前的范围与归类。";
});
function decide(decision) {
  task(async()=>{
    if(!$("approval").checked) throw Error("请核对原文并勾选确认。");
    const edits=decision==="rejected"?[]:Array.from(document.querySelectorAll("[data-id]"))
      .filter(input=>input.value.trim()).map(input=>({revision:Number(input.dataset.id),issue:input.value.trim()}));
    if(decision==="published" && !edits.length) throw Error("请至少填写一条审核名称。");
    const result=await api("/topics/analysis/"+review.id+"/review",{decision,edits,confirmed:true});
    const old=$("label").value;
    clearResults();
    await historyList();
    $("label").value=result.label_version || old;
    await refresh();
    if(decision==="rejected") return "已拒绝，正式标签未改变。";
    const counts=m=>m.issues.find(r=>r.issue==="未分类")?.counts.join(" / ") || "0 / 0";
    $("transition").hidden=false;
    $("transition").textContent="两版未分类条数（基准 / 对比）　"+counts(result.before)+" → "+counts(result.after)+
      "　低分数、分母与整体差值均不变。";
    $("breakdown").open=true;
    return "新标签已发布。切换标签版本可复算历史结果。";
  });
}
$("publish").onclick=()=>decide("published");
$("reject").onclick=()=>decide("rejected");
$("filters").oninput=()=>{ clearResults();note("范围已变化，请更新范围。"); };
$("snap").onchange=()=>task(selectSnapshot);
$("refresh").onclick=()=>task(refresh);
$("load").onclick=()=>task(async()=>{
  const r=await api("/topics/demo",{});
  location.assign("/discovery?snapshot="+r.snapshot_id);
});
options("snap",catalog.map(s=>[s.id,s.app+" / "+s.channel+" / #"+s.id]));
const chosen=new URLSearchParams(location.search).get("snapshot");
const first=catalog.find(s=>s.id==chosen)||catalog.find(s=>s.channel==="lab")||catalog[0];
if (first) $("snap").value=first.id;
task(selectSnapshot);
