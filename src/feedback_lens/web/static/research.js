"use strict";
(() => {
  const el = id => document.getElementById(id);
  const root = el("research"), status = el("researchStatus"), results = el("researchResults");
  const mode = el("researchMode"), q = el("researchQuestion");
  if (!el("snap").options.length) { root.hidden = true; return; }
  let epoch = 0, cursor = "", busy = false;
  const labels = {positive:"正面", negative:"负面", invalid:"无效候选", neutral:"中性", mixed:"褒贬并存"};
  function reset() {
    epoch++;
    cursor = "";
    status.textContent = "";
    q.value = "";
    results.replaceChildren();
    el("researchDraft").disabled = true;
  }
  function scope() {
    const s = {snapshot_id: Number(el("snap").value)};
    for (const field of ["base","target","start","end","platform"]) s[field] = el(field).value;
    return s;
  }
  function action(text, fn) {
    const button = node("button", text, "outline");
    button.type = "button";
    button.addEventListener("click",fn);
    return button;
  }
  function show(data, question) {
    const panel = node("article","");
    const s = data.scope;
    const link = r => {
      const a = node("a", "#" + r.id + " · " + r.version + " / " + (r.platform || "未标平台")
        + " / " + (r.rating ? r.rating + " 星" : "无评分") + "　" + r.text);
      a.href = "/analysis/revision/" + s.snapshot_id + "/" + r.id;
      a.target = "_blank";
      a.rel = "noopener";
      return a;
    };
    if (data.reviews) {
      panel.append(node("h3","正文复核 · 第 " + data.page + " 页"));
      for (const r of data.reviews) {
        const line = node("p","");
        line.append(node("strong",[labels[r.label],...r.flags].join(" · ")),link(r));
        if (r.aspects.length > 1) line.append(node("small",r.aspects.map(a=>labels[a.label]+"「"+a.quote+"」").join("　")));
        panel.append(line);
      }
      if (data.page>1) panel.append(action("上一页",()=>run("inspect","",data.page-1)));
      if (data.pool>data.page*12) panel.append(action("下一页",()=>run("inspect","",data.page+1)));
    } else if (data.groups) {
      panel.append(node("h3", data.unknown+" 条未分类，发现 "+data.groups.length+" 个候选主题"));
      for (const g of data.groups) {
        panel.append(node("p", g.title+" · "+g.expressions+" 种表达 / "+g.revision_ids.length+" 条"));
        g.examples.forEach(r=>panel.append(link(r)));
        panel.append(action("查找相近体验",()=>run("ask",g.title+"，请找相近评论",1,true)));
      }
    } else {
      cursor = data.cursor;
      if(!cursor) panel.append(node("small","本轮未建立引用。下次提问请明确主题。"));
      panel.append(node("h3",question));
      if(data.intent!=="clarify"){
        panel.append(node("p", [data.version || s.base+" / "+s.target, data.platform || s.platform || "全部平台",
          data.stars ? data.stars.join("、")+" 星" : "全部星级", data.retrieval==="hybrid"?"E5 + BM25":"BM25"].join(" · ")));
      }
      panel.append(node("div",data.answer,"researchAnswer"));
      for (const r of data.evidence) {
        const claim = data.claims.find(c=>c.indices.includes(r.index));
        const label = claim.source==="summary" ? "摘要来源" : "直接引用";
        panel.append(node("small","〔"+r.version+" · "+(r.index+1)+"〕"+label),link(r));
      }
      if (data.intent==="brief" && data.claims.length) {
        panel.append(action("下载待审核草稿",()=>{
          const a = document.createElement("a");
          const url = URL.createObjectURL(new Blob([data.draft],{type:"text/markdown;charset=utf-8"}));
          a.href = url;
          a.download = "feedback-research-"+s.snapshot_id+".md";
          a.click();
          setTimeout(()=>URL.revokeObjectURL(url),1000);
        }));
      }
    }
    const trace=node("details","");
    const {cursor:ignored,...details}=data;
    trace.append(node("summary","查看筛选、检索与原始结果"),node("pre", JSON.stringify(details,null,2)));
    panel.append(trace);
    results.prepend(panel);
  }
  async function run(task,question="",page=1,fresh=false) {
    if (busy || !el("filters").reportValidity()) return;
    const ticket=epoch;
    busy=true;
    const body={task,scope:scope(),question,page,mode:mode.value,cursor:fresh?"":cursor};
    root.querySelectorAll("button").forEach(b=>b.disabled=true);
    status.textContent="正在本机分析，请稍候…";
    try {
      const data=await post("/analysis/research",JSON.stringify(body),
        {"Content-Type":"application/json","X-Lens-Confirm":"1"});
      if (ticket!==epoch || JSON.stringify(body.scope)!==JSON.stringify(scope())) return;
      if (q.value===question) q.value="";
      show(data,question);
      status.textContent="快照 #"+data.scope.snapshot_id+" · "+data.pool+" 条 · "
        + (data.model_seconds ? "本机模型 "+data.model_seconds.length+" 次" : "候选待人工复核")
        + (data.seconds ? " · "+data.seconds+" 秒" : "");
    } catch (error) {
      if(ticket===epoch) status.textContent=error.message;
    } finally {
      busy=false;
      root.querySelectorAll("button").forEach(b=>b.disabled=false);
      el("researchDraft").disabled=!cursor;
    }
  }
  el("filters").addEventListener("change",reset);
  mode.addEventListener("change",reset);
  el("researchForm").addEventListener("submit",e=>{e.preventDefault();run("ask",q.value);});
  el("researchReset").onclick=reset;
  el("researchDraft").onclick=()=>run("ask","根据刚才的分析拟一份工单草稿");
  el("researchInspect").onclick=()=>run("inspect");
  el("researchDiscover").onclick=()=>run("discover");
})();
