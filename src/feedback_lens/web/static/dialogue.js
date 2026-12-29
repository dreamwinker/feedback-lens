"use strict";
(() => {
  const el = id => document.getElementById(id);
  const key = "lens.dialogue." + location.pathname;
  const storage = sessionStorage;
  let sid = storage.getItem(key), epoch = 0, pageEpoch = 0, pending = Promise.resolve();
  let context = null, running = false;
  const root = () => "/sessions/" + sid;
  const node = (tag, text) => {
    const x = document.createElement(tag);
    x.textContent = text;
    return x;
  };
  if (!el("snap").options.length) { el("multi").hidden = true; return; }
  async function api(path, body) {
    const r = await fetch(path, body === undefined ? {} : {
      method: "POST", headers: {"Content-Type":"application/json","X-Lens-Confirm":"1"},
      body: JSON.stringify(body)
    });
    const value = await r.json();
    if (!r.ok) throw new Error(value.detail || "请求失败，请刷新");
    return value;
  }
  function wait(busy) {
    running = busy;
    el("multiCancel").hidden = !busy;
    el("multiSend").disabled = busy;
    el("multiConfirm").disabled = busy;
  }
  function clear(message) {
    ++pageEpoch;
    el("multiStatus").textContent = message;
    el("multiResult").hidden = true;
    el("multiTrace").textContent = "";
    el("multiReceipt").replaceChildren();
    for (const id of ["multiPage","multiMembers","multiEvidence","multiTable","multiGroups"]) el(id).replaceChildren();
  }
  function link(snapshot, id, label) {
    const a = node("a", "#" + id + " " + label);
    a.href = "/analysis/revision/" + snapshot + "/" + id;
    a.target = "_blank";
    a.rel = "noopener";
    return a;
  }
  function button(label,click) {
    const b=node("button",label);
    b.type="button"; b.className="outline"; b.onclick=click;
    return b;
  }
  async function members(run,name,page,label) {
    const seq=++pageEpoch, box=el("multiPage");
    const params=new URLSearchParams({key:name,page,scope_key:run.tool_plan.scope_key});
    try {
      const data=await api(root()+"/runs/"+run.run_id+"/members?"+params);
      if (seq!==pageEpoch) return;
      box.replaceChildren(node("p",label+" · "+data.count+" 条 · 第 "+page+" 页"));
      for (const row of data.rows) {
        const line=node("div",row.version+" "+row.platform+" "+(row.rating || "缺评")+" ");
        line.append(link(run.tool_plan.scope.snapshot_id,row.id,row.text));
        box.append(line);
      }
      if (page>1) box.append(button("上一页",()=>members(run,name,page-1,label)));
      if (page*20<data.count) box.append(button("下一页",()=>members(run,name,page+1,label)));
    } catch(e) { if(seq===pageEpoch) box.textContent=e.message; }
  }
  function render(run) {
    clear(run.answer || "本轮没有可展示的结果");
    if (run.question) el("multiStatus").prepend(node("p", "本轮问题 · " + run.question));
    if (run.status!=="completed") {
      el("multiScope").textContent="暂无有效完成轮";
      const eligible=context.pending?.selection_context?.preview?.eligible;
      if(eligible?.length) {
        el("multiResult").hidden=false;
        el("multiGroups").append(node("p","勾选疑似组后输入“确认”并追问。"));
        for(const number of eligible) {
          const label=node("label","疑似组 #"+number);
          const input=document.createElement("input");
          input.type="checkbox"; input.value=number;
          label.prepend(input);
          el("multiGroups").append(label);
        }
      }
      return;
    }
    const out=run.tool_results, details=out.context_details, s=run.tool_plan.scope;
    el("multiScope").textContent="#"+s.snapshot_id+" · "+(s.versions.join(" → ")||"全版本")+" · "+
      (s.platform||"全部平台")+" · "+(s.start||"不限")+" 至 "+(s.end||"不限")+" · "+s.label_version;
    el("multiResult").hidden=false;
    el("multiTrace").textContent=JSON.stringify(run,null,2);
    const groups=out.quality_compare?.columns.selected.groups || out.statistics?.groups;
    if(groups) {
      const table=node("table","");
      table.setAttribute("aria-label","当前版本评分背景");
      const header=table.insertRow();
      for(const label of ["版本","有效评分","低分率","高星","均分","缺评"]) header.append(node("th",label));
      for(const g of groups) {
        const tr=table.insertRow();
        for(const value of [g.version,g.rated,g.low_rate==null?"不可计算":g.low_rate+"%",g.high,g.mean??"不可计算",g.missing]) tr.insertCell().textContent=value;
        if(g.rated) {
          const meter=node("meter","");
          meter.min=0; meter.max=100; meter.value=g.low_rate;
          meter.setAttribute("aria-label",g.version+" 低分率");
          tr.cells[2].append(" ",meter);
        }
      }
      el("multiTable").append(node("small",out.quality_compare?"仅排所选后的评分背景":"各版评分背景 · 具体子集见答案和明细"),table);
    }
    const metricLabels={
      mean:"均分计分成员（分母）",share:"占比命中（分子）",
      share_denominator:"占比基数（分母）",count:"计数成员",distribution:"分布成员"
    };
    for (const [name,ids] of Object.entries(details.members)) {
      const label=name.replace(/ (mean|share|share_denominator|count|distribution)$/,(_,k)=>" "+metricLabels[k]);
      el("multiMembers").append(button(label+" "+ids.length,()=>members(run,name,1,label)));
    }
    const labels={support:"支持",counter:"反例",related:"相关",uncertain:"待核",examples:"代表原文",published_match:"发布意见"};
    for(const b of out.retrieve_evidence||[]) {
      for(const row of [...(b.rows||[]),...Object.values(b.evidence||{}).flat()]) {
        const role=labels[row.role||b.role]||"相关原文";
        el("multiEvidence").append(link(s.snapshot_id,row.id,role+" · "+row.version+" "+(row.span?.quote||row.text)));
      }
    }
    for(const ref of details.published?.counter||[]) {
      el("multiEvidence").append(link(s.snapshot_id,ref.id,"同主题相反体验 · "+ref.topic+" "+ref.quote));
    }
    for(const group of details.groups||[]) {
      const item=node("details","");
      item.append(node("summary",(group.suspect?"疑似":"同文提示")+" #"+group.number+" · 范围内 "+group.matching.length+" / 全组 "+group.size));
      if(group.suspect) {
        const label=node("label","下轮选择此组 ");
        const input=document.createElement("input");
        input.type="checkbox"; input.value=group.number;
        input.checked=context.focus.selected.includes(group.number);
        label.append(input); item.append(label);
      }
      item.append(node("p",group.representative+" · "+(group.end||"时间覆盖不足")+" · 极端评分 "+group.extreme+"/"+group.rated+" · "+group.notes.join("，")));
      for(const id of group.matching) item.append(link(s.snapshot_id,id,""));
      el("multiGroups").append(item);
    }
  }
  async function restore(token) {
    if(!sid) return;
    const state=await api(root()+"/context");
    if(token!==epoch) return;
    if(state.base && Number(el("snap").value)!==state.base.snapshot_id) {
      storage.removeItem(key);
      sid=null; context=null; wait(false);
      clear("来源已切换，请重新确认范围。");
      return;
    }
    context=state;
    if(state.status==="running") {
      wait(true); clear("正在查询…");
      setTimeout(()=>{ if(token===epoch) restore(token).catch(e=>fail(token,e)); },400);
      return;
    }
    if(state.active_id && ["completed","failed","cancelled","needs_input"].includes(state.status)) {
      const run=await api("/runs/"+state.active_id);
      const current=await api(root()+"/context");
      if(token!==epoch) return;
      if(state.generation!==current.generation || state.status!==current.status) return restore(token);
      render(run);
      if(state.completed_id && storage.getItem(key+".report."+state.completed_id)){
        const receipt=await api("/reports/requests/"+state.completed_id+"?session_id="+sid);
        if(token!==epoch) return;
        showReceipt(receipt);
      }
      if(state.source_check && !storage.getItem(key+".report."+state.completed_id)) el("multiStatus").append(node("div","报告来源已核验 "+state.source_check.run_id+" · "+state.source_check.limitations+" 尚未生成正式报告。"));
    } else clear(state.status==="editing"?"筛选已修改，请确认后查询。":"请先确认范围并提出问题。");
    wait(false);
  }
  function fail(token,e) {
    if(token!==epoch) return;
    wait(false); clear(e.message);
  }
  function showReceipt(receipt) {
    storage.setItem(key+".report."+receipt.source_run_id,receipt.task_id);
    const box=el("multiReceipt");
    box.replaceChildren(node("p",receipt.answer || receipt.error || "任务 "+receipt.task_id+" · "+receipt.status));
    if(receipt.report_id) {
      const a=node("a","打开冻结报告 "+receipt.report_id);
      a.href="/reports/"+receipt.report_id+"/view";
      box.append(a);
    } else if(receipt.task_id) {
      const a=node("a","查看后台任务");
      a.href=receipt.mode==="sync"?"/reports":"/reports#job-"+receipt.task_id;
      box.append(a);
    }
  }
  async function generate(background) {
    const rid=context?.completed_id;
    if(!rid || running) return;
    const token=epoch;
    const data={contract:"a7.4",session_id:sid,run_id:rid,operation_key:rid};
    const box=el("multiReceipt");
    box.textContent="正在核验冻结输入…";
    try {
      const receipt=await api(background?"/reports/tasks":"/reports",data);
      if(token===epoch) showReceipt(receipt);
    } catch(e) {
      if(token!==epoch) return;
      try {
        const receipt=await api("/reports/requests/"+rid+"?session_id="+sid);
        if(token===epoch) showReceipt(receipt);
      } catch { if(token===epoch) box.textContent=e.message; }
    }
  }
  el("multiGenerate").onclick=()=>generate(false);
  el("multiQueue").onclick=()=>generate(true);
  async function submit(q,confirmScope,checkOnly=false) {
    if(running) return;
    if(!q && confirmScope) q="按当前筛选";
    if(!q) return;
    const token=++epoch;
    const legacy=new URLSearchParams(location.search).get("contract")==="a7.3";
    const data={contract:checkOnly||legacy?"a7.3":"a7.4",question:q};
    if(!legacy && !checkOnly && context?.completed_id) data.operation_key=context.completed_id;
    if(confirmScope) {
      if(el("stars")) {
        data.analysis=scope();
        data.quality_run=el("quality").value || undefined;
      } else {
        if(!el("filters").reportValidity()) return;
        data.confirmed=manualScope();
      }
    }
    const groups=[...el("multiGroups").querySelectorAll("input:checked")].map(x=>Number(x.value));
    if(groups.length && /暂排|剔除|排除|确认/.test(q)) data.quality_groups=groups;
    wait(true); clear("正在查询…"); el("multiQuestion").value="";
    try {
      await pending;
      if(token!==epoch) return;
      if(!sid) {
        const session=await api("/sessions",{});
        if(token!==epoch) return;
        sid=session.session_id;storage.setItem(key,sid);
        context=null;
      }
      data.generation=context?.generation||0;
      const run=await api(root()+"/runs",data);
      if(token!==epoch) return;
      const current=await api(root()+"/context");
      if(token!==epoch) return;
      context=current;
      if(current.status==="invalid" || current.generation!==run.generation) return restore(token);
      wait(false);
      if(run.action==="generate_report" && run.task_id) {
        await restore(token);
        if(token===epoch && context?.completed_id===run.source_run_id) {
          el("multiStatus").textContent=run.answer;
          showReceipt(run);
        }
      } else if(run.status==="source_ready") {
        await restore(token);
        if(token===epoch && context?.completed_id===run.source_run_id) el("multiStatus").textContent=run.answer;
      } else render(run);
    } catch(e) {fail(token,e);}
  }
  function invalidateState(reset) {
    const token=++epoch;
    wait(false);
    clear(reset?"已重置分析。":"筛选已修改，请确认后查询。");
    el("multiScope").textContent="请重新确认范围";
    if(!sid) return;
    const path=root()+(reset?"/reset":"/edit");
    pending=pending.catch(()=>{}).then(()=>api(path,{})).then(state=>{
      if(token===epoch || !context || state.generation>context.generation) context=state;
    });
    pending.catch(e=>fail(token,e));
  }
  el("multiForm").onsubmit=e=>{
    e.preventDefault();
    submit(el("multiQuestion").value.trim(),e.submitter===el("multiConfirm"));
  };
  el("multiSource").onclick=()=>submit("帮我出报告",false,true);
  el("multiCancel").onclick=async()=>{
    const token=++epoch;
    try {
      if(sid) {
        const s=await api(root()+"/context");
        if(token!==epoch) return;
        if(s.status==="running") await api("/runs/"+s.active_id+"/cancel",{});
        else if(s.generation===(context?.generation||0)) await api(root()+"/reset?generation="+s.generation,{});
        await restore(token);
      } else {wait(false);clear("已取消。");}
    } catch(e) {fail(token,e);}
  };
  el("multiReset").onclick=()=>invalidateState(true);
  for(const id of ["filters","semanticFilters","quality"]) {
    el(id)?.addEventListener("input",e=>invalidateState(e.target.id==="snap"));
  }
  restore(epoch).catch(e=>fail(epoch,e));
})();
