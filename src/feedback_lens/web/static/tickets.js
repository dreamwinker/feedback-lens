"use strict";
const {id,version,digest} = document.currentScript.dataset;
const $ = key=>document.getElementById(key);
const url = "/drafts/"+id;
const review = $("decision").querySelector("fieldset");
const editor = $("editor").querySelector("fieldset");
let request;
function feedback(message) {
  $("feedback").textContent=message;
  $("feedback").scrollIntoView({block:"nearest"});
}
async function send(endpoint,method,body) {
  const res=await fetch(endpoint,{method,headers:{"Content-Type":"application/json","X-Lens-Confirm":"1"},body:JSON.stringify(body)});
  const result=await res.json();
  if (!res.ok) throw Error(res.status===422 ? "请检查草稿字段、确认选项及关联目标。" : result.detail);
  return result;
}
$("editor").oninput=()=>{
  review.disabled=true;
  $("confirm").checked=false;
  $("feedback").textContent="内容已修改，请先保存并重新查重。";
};
$("editor").onsubmit=async event=>{
  event.preventDefault();
  const body={version:Number(version),revisions:Array.from(editor.querySelectorAll("input:checked"),box=>Number(box.value))};
  for (const field of ["title","phenomenon","hypothesis","steps"]) body[field]=$(field).value;
  editor.disabled=review.disabled=true;
  try {
    await send(url,"PATCH",body);
    location.reload();
  } catch(error) {
    editor.disabled=false;
    feedback(error.message);
  }
};
$("target").onchange=()=>{ $("confirm").checked=false; };
async function decide() {
  $("retry").hidden=true;
  editor.disabled=review.disabled=true;
  try {
    await send(url+"/decision","POST",request);
    location.reload();
  } catch(error) {
    feedback("未取得成功回执。"+error.message+"。请重新读取状态，或按原决定重试。");
    $("retry").hidden=false;
  }
}
$("decision").onsubmit=event=>{
  event.preventDefault();
  if (!$("confirm").checked) return feedback("请先勾选人工确认。");
  const decision=event.submitter.value;
  const ticket_id=$("target").value || null;
  if ((decision==="linked")!==Boolean(ticket_id)) return feedback("关联时请选择目标，其他操作请清空目标。");
  request={content_digest:digest||undefined,decision,ticket_id,confirmed:true,operation_key:crypto.randomUUID(),version:Number(version)};
  decide();
};
$("retry").onclick=async()=>{
  try {
    const r=await fetch(url+"/decisions/"+request.operation_key);
    if(r.ok) return location.reload();
    if(r.status===404) return decide();
  } catch {}
  feedback("未能核对原回执，请重新读取状态。");
};
