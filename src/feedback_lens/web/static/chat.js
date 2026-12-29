"use strict";
// 只有显式确认才把筛选条传给对话。初始页面的示例不代表用户已选定范围。
let sessionId = "", lastTurn = null, busy = false;
function manualScope() {
  const selected = { snapshot_id: Number($("snap").value) };
  for (const key of ["base", "target", "start", "end", "platform"]) selected[key] = $(key).value;
  return selected;
}
function resetConversation() {
  sessionId = "";
  lastTurn = null;
  $("conversation").hidden = true;
  $("past").replaceChildren();
  $("question").value = "";
}
function setWaiting(waiting) {
  busy = waiting;
  for (const el of document.querySelectorAll("#shortcuts button,#send,#sendScoped,#sendStructured,#resetChat,#bindScope,#filters input,#filters select,#filters button")) el.disabled = waiting;
  $("platform").disabled = waiting || !current?.platforms.length;
  $("cancelRun").hidden = !waiting;
  $("cancelRun").disabled = false;
}
function displayTurn(run) {
  lastTurn = run;
  $("turnReport").hidden = run.plan?.metric !== "low_rating_rate" || !(run.metrics || run.reference) || !!run.kind || !["completed","insufficient_data"].includes(run.status);
  $("turnReport").textContent = run.reference ? "生成追问报告（沿用引用）" :
    run.evidence ? "生成本轮报告（含原话页）" : "生成本轮统计报告";
  $("answer").textContent = run.answer || "已取消本轮查询。";
  $("bindScope").hidden = run.status !== "needs_input" || run.kind === "a7.2";
  const lines = (run.tools || []).map(t => t.name+" "+t.elapsed_ms+" ms");
  if (run.model_requests) lines.unshift("模型 "+run.model_ms+" ms");
  if (run.correction) lines.push(run.correction);
  if (run.platform_correction) lines.push(run.platform_correction);
  $("trace").textContent = lines.join("　·　");
  if (run.reference) {
    $("trace").textContent += "　依据修订 " + run.reference.revision_ids.map(id=>"#"+id).join("、");
  }
  $("inspect").hidden = !run.tools?.length && !run.reference && run.kind !== "a7.2";
  const refs = $("structuredEvidence");
  refs.replaceChildren();
  for (const bucket of run.tool_results?.retrieve_evidence || []) {
    const rows = [...(bucket.rows || []), ...Object.values(bucket.evidence || {}).flat()];
    for (const row of rows) {
      const link = node("a", "#" + row.id + " " + (row.span?.quote || row.text));
      link.href = "/analysis/revision/" + bucket.scope.snapshot_id + "/" + row.id;
      const item = node("li", (row.role || bucket.role) + " · ");
      item.append(link);
      refs.append(item);
    }
  }
  refs.hidden = !refs.childElementCount;
  $("plan").textContent = JSON.stringify({
    run_id:run.run_id, proposal:run.proposal, action:run.action,
    pending:run.pending, plan:run.tool_plan || run.plan, tools:run.tools, reference:run.reference,
    model_trace:run.model_trace, bindings:run.bindings, tool_results:run.tool_results, status:run.status
  },null,2);
  if (run.pending?.platform && current?.platforms.includes(run.pending.platform)) {
    $("platform").value = run.pending.platform;
  }
  if (!run.metrics) return;
  $("snap").value = run.scope.snapshot_id;
  selectSnapshot(false);
  scope = run.scope;
  for (const key of ["base","target","start","end","platform"]) $(key).value = scope[key];
  status();
  $("report").hidden = false;
  draw(run.metrics);
  if (run.evidence) {
    const f = run.evidence.filter;
    $("quoteVersion").value = f.version;
    // 零命中的主题可能不在贡献表中。直接赋给 select 会变为空串，导致查询全部。
    const topic = $("quoteTopic");
    if (f.issue && !Array.from(topic.options).some(option => option.value === f.issue)) {
      topic.add(new Option(f.issue, f.issue));
    }
    topic.value = f.issue;
  }
  loadQuotes();
}
async function askQuestion(question, confirmed, contract) {
  if (busy || !question.trim()) return;
  lastTurn = null;
  $("turnReport").hidden = true;
  setWaiting(true);
  invalidate();
  status();
  $("conversation").hidden = false;
  $("inspect").hidden = $("bindScope").hidden = true;
  $("trace").textContent = "";
  $("structuredEvidence").hidden = true;
  $("plan").textContent = "";
  $("answer").textContent = "正在核对范围与工具参数…";
  $("question").value = "";
  const past = $("past");
  past.append(node("div",question));
  while (past.children.length > 4) past.firstChild.remove();
  try {
    if (!sessionId) sessionId = (await post("/sessions")).session_id;
    const run = await post("/sessions/"+sessionId+"/runs",JSON.stringify({question,confirmed,contract}),{"Content-Type":"application/json"});
    displayTurn(run);
  } catch (error) {
    $("answer").textContent = error.message;
  } finally {
    setWaiting(false);
  }
}
$("ask").onsubmit = event => {
  event.preventDefault();
  const structured = event.submitter === $("sendStructured");
  const scoped = structured || event.submitter === $("sendScoped");
  if (scoped && !$("filters").reportValidity()) return;
  askQuestion($("question").value, scoped ? manualScope() : undefined, structured ? "a7.2" : undefined);
};
$("shortcuts").onclick = event => {
  if (event.target.dataset.q) askQuestion(event.target.dataset.q);
};
$("filters").addEventListener("input", () => {
  lastTurn = null;
  $("turnReport").hidden = true;
});
$("bindScope").onclick = () => askQuestion("按当前筛选查询低分率",manualScope());
$("resetChat").onclick = () => {
  resetConversation();
  invalidate();
  status("已开始新对话，请提问或手动更新对比。");
};
$("filters").addEventListener("input", () => {
  if (lastTurn?.status === "needs_input") return;
  resetConversation();
});
$("filters").addEventListener("submit",resetConversation);
$("cancelRun").onclick = async () => {
  if (!sessionId) return;
  $("cancelRun").disabled = true;
  try {
    const res = await fetch("/sessions/"+sessionId+"/latest");
    if (!res.ok) return;
    const run = await res.json();
    if (run.status === "running") {
      await post("/runs/"+run.run_id+"/cancel");
      $("answer").textContent = "已取消，等待当前调用结束。";
    }
  } catch (error) {
    if (busy) $("answer").textContent = error.message;
  } finally {
    $("cancelRun").disabled = false;
  }
};
$("turnReport").onclick = async () => {
  const run = lastTurn;
  if (!run || $("turnReport").hidden) return;
  $("turnReport").disabled = true;
  try {
    const r = await post("/reports",JSON.stringify({run_id:run.run_id}),{"Content-Type":"application/json"});
    if (lastTurn === run) location.assign("/reports/"+r.id+"/view");
  } catch (error) {
    status(error.message);
  } finally {
    $("turnReport").disabled = false;
  }
};
if (!catalog.length) $("chat").hidden = true;
