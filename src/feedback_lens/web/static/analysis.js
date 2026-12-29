'use strict'
const $=id=>document.getElementById(id),val=id=>$(id).value
const catalog=JSON.parse($('data').textContent)
let page=1, epoch=0, session=null
function setOptions(id,options){$(id).replaceChildren(...options.map(([key,text])=>new Option(text,key)))}
function table(id,heads,rows){
 const t=document.createElement('table')
 for(const row of [heads,...rows]){
  const tr=t.insertRow()
  for(const value of row){
   const cell=document.createElement(row===heads?'th':'td')
   if(value instanceof Node)cell.append(value)
   else cell.textContent=value??'不可计算'
   tr.append(cell)
  }
 }
 $(id).replaceChildren(t)
}
function button(text,fn){
 const b=document.createElement('button');b.textContent=text;b.onclick=()=>guard(fn);return b
}
async function guard(fn){$('msg').textContent='';try{await fn()}catch(err){$('msg').textContent=err.message}}
async function post(url,body){
 const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-Lens-Confirm':'1'},body:JSON.stringify(body)})
 const data=await r.json()
 if(!r.ok)throw Error(data.detail||r.status)
 return data
}
function clear(){
 $('base').disabled=val('mode')==='all';$('target').disabled=val('mode')!=='pair'
 $('export').hidden=true;$('structured').hidden=true;epoch++;page=1;session=null;selected=null
 for(const id of ['answer','stats','rows','body','summary','coverage','count','comparison','groups','log','breakdown','quote','facets'])if($(id))$(id).replaceChildren()
 $('opinions').value=$('editQuote').value=''
 $('detail').open=false
 $('next').disabled=$('prev').disabled=true
}
function snap(){
 const d=catalog.find(r=>r.id==val('snap'))
 if(!d)throw Error('请返回首页导入数据')
 for(const id of ['base','target'])setOptions(id,d.versions.map(x=>[x,x]))
 $('target').selectedIndex=d.versions.length-1
 setOptions('platform',[['','全部'],...d.platforms.map(x=>[x,x])])
 $('start').value=d.start;$('end').value=d.end
 $('mode').value='all';$('stars').value='';$('base').disabled=$('target').disabled=true
}
function scope(){
 const mode=val('mode')
 return {snapshot_id:+val('snap'),mode,versions:mode==='all'?[]:mode==='single'?[val('base')]:[val('base'),val('target')],platform:val('platform'),start:val('start')||null,end:val('end')||null,stars:val('stars')?val('stars').split(',').map(Number):[],...extra()}
}
function extra(){return {release:val('release')||null,view:val('view'),topic:val('topic'),intent:val('intent'),flag:val('flag')}}
async function inspect(row){
 const n=epoch
 const versions=await get('/analysis/revision/'+val('snap')+'/'+row.id)
 if(n!==epoch)return
 selected=row
 $('quote').textContent='#'+row.id+' · '+(row.manifest?.name||'历史来源')+' · '+(row.manifest?.complete?'已声明连续覆盖':'无完整小时覆盖')+' · '+row.text
 const a=row.analysis
 table('facets',['来源','对象','时间','主题','判断','证据','备注'],(a?.doc?.opinions||[]).map(o=>[a.source,o.object,o.time,o.topic,o.intent,o.quote,o.reason]))
 $('editQuote').value=row.text
 row.history=versions
 const ops=row.analysis?.doc?.opinions||[{quote:row.text,topic:'未知',intent:'不确定'}]
 $('opinions').value=JSON.stringify(ops.map(({quote,topic,intent})=>({quote,topic,intent})),null,1)
 $('body').textContent=JSON.stringify(row,null,2);$('detail').open=true;$('detail').scrollIntoView()}
let parentScope=null
function setScope(s){
 $('mode').value=s.mode
 if(s.versions.length)$('base').value=s.versions[0]
 if(s.versions.length===2)$('target').value=s.versions[1]
 for(const k of ['start','end','platform','topic','intent','view','release','flag'])$(k).value=s[k]??''
 const key=s.stars.join(',')
 if(![...$('stars').options].some(o=>o.value===key))$('stars').add(new Option(key+' 星',key))
 $('stars').value=key
}
function forgetParent(){parentScope=null;$('backScope').hidden=true}
async function drill(s,v,i){
 if(s.mode==='pair'){
  parentScope=s
  $('backScope').hidden=false
  s={...s,mode:'single',versions:[v]}
 }
 setScope({...s,stars:[i]})
 clear()
 await show()
}
$('backScope').onclick=()=>guard(async()=>{
 if(!parentScope)return
 setScope(parentScope)
 forgetParent()
 clear()
 await show()
})
async function show(){
 const n=++epoch,d=await post('/ratings?page='+page,scope())
 if(n!==epoch)return
 render(d)
}
function render(d){
 $('summary').textContent='范围 '+d.hash.slice(0,10)+' · '+d.label+' · 未知版本 '+d.unknown+' · 低分率差 '+(d.delta===null?'不可计算':d.delta+' 个百分点')
 table('stats',['版本','有评分','无星','1 星','2 星','3 星','4 星','5 星','低分','高分','均分','选中占比'],d.groups.map(g=>[g.version,g.rated,...g.bins.map((x,i)=>button(x+' · '+(g.shares[i]??'—')+'%',()=>drill(d.scope,g.version,i))),g.low,g.high,g.mean,g.share===null?'—':g.share+'%']))
 $('breakdown').textContent='主问题低分条数（按上表版本顺序） · '+Object.entries(d.issues).map(([k,v])=>k+' '+v.join(' → ')).join('，')
 $('coverage').textContent=d.semantic?('语义命中 '+d.semantic.C+' / 可判 '+d.semantic.D+' / 总体 '+d.semantic.H+' · 已执行成功 '+d.semantic.done+' · 未判断 '+d.semantic.unknown+' · 失败 '+d.semantic.failed+' · 已审核 '+d.semantic.reviewed+' · 判定样本命中率 '+(d.semantic.rate===null?'不可计算':d.semantic.rate+'%')):'星级以有评分为分母，无星以全部为分母。'
 $('count').textContent='修订明细 · '+d.count+' 条 · 第 '+page+' 页'
 table('rows',['修订','版本','星','平台','发布时间','脱敏正文','详情'],d.rows.map(r=>[r.id,r.version||'未知',r.rating||'无',r.platform||'未知',r.posted_at,r.text,button('查看',()=>inspect(r))]))
 $('prev').disabled=page<=1;$('next').disabled=d.count<=20*page
}
$('filters').onchange=e=>guard(async()=>{forgetParent();clear();if(e.target.id==='snap'){snap();await historyList(true)};await show()})
$('go').onclick=()=>guard(show)
for(const [id,step] of [['prev',-1],['next',1]])$(id).onclick=()=>guard(()=>{page+=step;return show()})
$('ask').onclick=()=>guard(async()=>{
 const n=++epoch
 const sid=session||(await post('/sessions',{})).session_id
 if(n!==epoch)return
 session=sid
 const r=await post('/sessions/'+sid+'/runs',{analysis:scope(),question:val('q')})
 if(n!==epoch)return
 if(r.kind==='ratings.v1'&&r.ratings){
  const data=r.ratings
  if(data.scope.snapshot_id!==+val('snap'))return
  if(val('mode')==='pair'&&data.scope.mode==='single'){parentScope=scope();$('backScope').hidden=false}
  setScope(data.scope)
  clear()
  session=sid
  render(data)
 }
 $('answer').textContent=r.answer
})
$('askStructured').onclick=()=>guard(async()=>{
 const n=++epoch
 const sid=session||(await post('/sessions',{})).session_id
 if(n!==epoch)return
 session=sid
 $('structured').hidden=true
 $('answer').textContent='正在验证计划…'
 const question=val('q')
 const qualityRun=/暂排|异常对照|质量对照/.test(question)?val('quality')||undefined:undefined
 const r=await post('/sessions/'+sid+'/runs',{analysis:scope(),question,contract:'a7.2',quality_run:qualityRun})
 if(n!==epoch)return
 $('answer').textContent=r.answer
 $('structuredData').textContent=JSON.stringify({model:r.model_trace,plan:r.tool_plan,tools:r.tools,results:r.tool_results},null,2)
 $('structured').hidden=false
})
for(let i=1;i<=5;i++)$('stars').add(new Option(i+' 星',i))
const topics=['播放','课程','付费','下载','登录','通知','稳定性','界面','未知']
setOptions('editTopic',topics.map(x=>[x,x]))
setOptions('editIntent',['投诉','建议','表扬','无体验','不确定'].map(x=>[x,x]))
for(const id of ['replaceOpinion','appendOpinion'])$(id).onclick=()=>guard(()=>{
 const quote=val('editQuote')
 if(!selected||!quote||!selected.text.includes(quote))throw Error('请选择原文内的连续片段')
 if(selected.text.indexOf(quote)!==selected.text.lastIndexOf(quote))throw Error('片段重复，请加入唯一上下文。')
 const existing=id==='appendOpinion'?JSON.parse(val('opinions')):[]
 $('opinions').value=JSON.stringify([...existing,{quote,topic:val('editTopic'),intent:val('editIntent')}],null,1)
})
setOptions('snap',catalog.map(d=>[d.id,d.app+' / '+d.channel+' #'+d.id]))

let selected=null,jobSeq=0,qualitySeq=0
const get=async url=>{const r=await fetch(url);const d=await r.json();if(!r.ok)throw Error(d.detail);return d}
const record=id=>get('/analysis/record/'+id+'?sid='+val('snap'))
const command=(action,owner='',opts={})=>post('/analysis/command/'+action,{scope:scope(),owner,...opts})
for(const item of topics)$('topic').add(new Option(item,item))
for(const item of ['高星投诉','低星表扬','无星投诉','混合','引流','情绪','激励','他人','其他应用','反讽','改口','错误码','无体验','符号'])$('flag').add(new Option(item,item))
async function progress(){
 const id=val('job')
 if(!id){$('progress').textContent='暂无任务';$('jobHistory').textContent='';return}
 const r=await record(id)
 if(val('job')!==id)return
 jobSeq=r.seq
 const p=r.progress
 $('progress').textContent=r.body.model+' · '+r.body.total+' 条 · 已完成 '+(p.done||0)+' · 运行中 '+(p.running||0)+' · 失败 '+(p.failed||0)+' · 已取消 '+(p.cancelled||0)+' · 排队 '+(p.waiting||0)+(p.waiting?'（请确保 Worker 已启动）':'')
 $('jobHistory').textContent=JSON.stringify([r.errors,r.history],null,2)
}
async function historyList(reset=false){
 const sid=val('snap')
 const rows=await get('/analysis/history/'+sid)
 if(sid!==val('snap'))return
 for(const [id,kind] of Object.entries({job:'semantic',release:'release',quality:'quality',frozen:'comparison'})){
  const v=val(id)
  const opts=rows.filter(r=>r.kind===kind).map(r=>[r.id,r.created.slice(0,19)+' '+r.id.slice(0,7)])
  if(id==='release')opts.unshift(['','不使用'])
  setOptions(id,opts)
  if(!reset&&opts.some(o=>o[0]===v))$(id).value=v
 }
 if(reset)for(const k of ['flag','intent','topic'])$(k).value=''
 await progress()
}
async function decide(owner,seq,ids,decision){
 const reason=prompt('填写复核理由（影响 '+ids.length+' 条）')
 if(!reason||!confirm('确认提交 '+ids.length+' 条决定？'))return
 const receipt=await command('decide',owner,{seq,key:crypto.randomUUID(),ids,decision,reason})
 $('msg').textContent='决定回执 #'+receipt
 await progress()
}
for(const [id,action] of [['startJob','start'],['cancel','cancel'],['retry','retry'],['publish','publish'],['detect','detect'],['freeze','freeze']]){
 $(id).onclick=()=>guard(async()=>{
  if(!confirm('确认'+$(id).textContent+'？'+(action==='publish'&&$('candidates').checked?' 包括未核实的模型候选。':'')))return
  const owner=action==='freeze'?val('quality'):['start','detect'].includes(action)?'':val('job')
  const key=await command(action,owner,{model:val('model'),partial:$('partial').checked,candidates:$('candidates').checked})
  await historyList()
  const link={start:'job',publish:'release',detect:'quality',freeze:'frozen'}[action]
  if(link)$(link).value=key
  $('msg').textContent='操作回执 '+key
  if(action==='publish'||action==='detect'){clear();await show()}
  if(action==='detect')await compare()
  await progress()
 })
}
$('refresh').onclick=()=>guard(historyList)
$('job').onchange=()=>guard(progress)
$('semanticFilters').onchange=()=>guard(()=>{clear();return show()})
for(const id of ['review','undo'])$(id).onclick=()=>guard(async()=>{
 if(!selected||!val('job'))throw Error('请选中修订和任务')
 await decide(val('job'),jobSeq,[selected.id],id==='undo'?'撤销':JSON.parse(val('opinions')))
})
async function compare(){
 const owner=val('quality')
 if(!owner)throw Error('请先检测异常组')
 const n=epoch
 const d=await post('/analysis/compare/'+owner+'?page='+page,scope())
 if(n!==epoch||val('quality')!==owner)return
 qualitySeq=d.cutoff
 $('log').textContent=JSON.stringify(d.history,null,2)
 const labels={original:'原始',scenario:'暂排疑似（假设）',human:'人工确认'}
 table('comparison',['口径','基础范围排除 / 当前命中排除','各版 低分/有评分 · 无星 · 均分','低分率差（百分点）','命中 / 可判 / 总数','明细'],Object.entries(d.columns).map(([k,col])=>[labels[k],col.removed+' / '+col.matched_removed,col.groups.map(g=>g.version+' '+g.low+'/'+g.rated+' · '+g.missing+' · '+(g.mean??'—')).join(' → '),col.delta,col.semantic?[col.semantic.C,col.semantic.D,col.semantic.H].join('/'):'—',button('查看本页与排名',()=>{$('log').textContent=JSON.stringify(col,null,2);$('log').parentElement.open=true})]))
 const root=$('groups');root.replaceChildren()
 for(const g of d.groups){
  const box=document.createElement('details'),title=document.createElement('summary')
  title.textContent=(g.suspect?'疑似':'提示')+' · '+g.representative+' · 当前 '+g.matching.length+' / 组 '+g.group_size+' · 极端星 '+g.extreme+'/'+g.rated
  const info=document.createElement('pre');info.textContent=JSON.stringify(g,null,2)
  box.append(title,info)
  const members=[]
  for(const i of g.members){
   const label=document.createElement('label'),input=document.createElement('input')
   input.type='checkbox';input.checked=g.matching.includes(i);members.push([i,input])
   label.append(input,button('#'+i,async()=>{const rev=await get('/analysis/revision/'+val('snap')+'/'+i);info.textContent=JSON.stringify([g,rev],null,2)}))
   box.append(label)
  }
  box.append(document.createElement('br'))
  for(const choice of ['保留','排除','暂缓','撤销'])box.append(button(choice,async()=>{
   await decide(owner,d.cutoff,members.filter(x=>x[1].checked).map(x=>x[0]),choice)
   await compare()
  }))
  root.append(box)
 }
 if(!d.groups.length)root.textContent='当前范围无匹配组。未知覆盖不能判定小时异常。'
}
$('frozen').onchange=()=>{$('export').hidden=true;$('log').textContent=''}
$('compare').onclick=$('quality').onchange=()=>guard(compare)
$('openRecord').onclick=()=>guard(async()=>{
 const r=await record(val('frozen'))
 $('log').textContent=JSON.stringify(r,null,2);$('log').parentElement.open=true
 $('export').hidden=!r.verified;$('export').href='/analysis/export/'+val('frozen')+'?sid='+val('snap')
})
setInterval(()=>{if(val('job'))guard(progress)},3000)
guard(async()=>{snap();await historyList(true);await show()})
