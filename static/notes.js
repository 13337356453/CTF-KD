"use strict";

const categories = {
  Web:["globe","blue"], Pwn:["cpu","rose"], Reverse:["code","violet"],
  Crypto:["key","gold"], Misc:["box","teal"], Forensics:["search","blue"],
  AWDP:["shield","teal"], "综合":["layers","violet"], "环境":["terminal","orange"], "通用":["book","teal"]
};
function catIcon(name) {
  const [glyph,color] = categories[name] || ["book","teal"];
  return `<span class="cat-icon ${color}">${icon(glyph,21)}</span>`;
}
function options(items, current, first="") {
  return (first?`<option value="">${esc(first)}</option>`:"") + items.map(value => {
    const [key,name] = Array.isArray(value) ? value : [value,value];
    return `<option value="${esc(key)}" ${key===current?"selected":""}>${esc(name)}</option>`;
  }).join("");
}
function markMatches(text) {
  if (!S.q) return esc(text);
  const words = S.q.split(/\s+/).filter(Boolean).slice(0,12).sort((a,b)=>b.length-a.length);
  if (!words.length) return esc(text);
  const patterns = words.map(w => w.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")
    .replace(/[a-zA-Z0-9](?=\p{Script=Han})|\p{Script=Han}(?=[a-zA-Z0-9])/gu, "$& ?"));
  const re = new RegExp("("+patterns.join("|")+")","igu");
  return text.split(re).map((part,i)=> i%2 ? "<mark>"+esc(part)+"</mark>" : esc(part)).join("");
}
function tagsHtml(tags) {
  return tags.map(tag=>`<button type="button" class="tag" data-tag="${esc(tag)}" title="按标签筛选：${esc(tag)}">${esc(tag)}</button>`).join("");
}
function filterParams() {
  const p = new URLSearchParams();
  if (S.q) p.set("q",S.q);
  if (S.category) p.set("category",S.category);
  if (S.tag) p.set("tag",S.tag);
  if (S.sort) p.set("sort",S.sort);
  if (S.mine) p.set("mine","1");
  return p;
}
function filterOptions() {
  if (!$("#filter-tags")) return;
  const items = S.stats.tags.map(([tag,n]) => [tag,tag+" ("+n+")"]);
  if (S.tag && !items.some(([tag])=>tag===S.tag)) items.unshift([S.tag,S.tag]);
  $("#filter-tags").innerHTML = options(items,S.tag,"全部标签");
  const opts = S.stats.categories.map(c=>[c,c+" ("+(S.stats.counts[c]||0)+")"]);
  $("#filter-category").innerHTML = options(opts,S.category,"全部方向");
}
let queryTimer;
async function browse() {
  clearTimeout(queryTimer);
  const actions = `<button id="bulk" aria-label="导入导出" class="btn">${icon("transfer",17)}导入导出</button>
    <button class="btn primary" id="link-ai">${icon("plug",17)}接入 AI</button>`;
  page.innerHTML = header('知识库 <span class="count" id="result-count"></span>', "",actions) +
    `<div class="searchbox">${icon("search",23)}
      <input id="query" type="text" maxlength="512" placeholder="搜索关键词、代码片段、报错信息或 #编号…" aria-label="搜索知识" value="${esc(S.q)}" autocomplete="off" spellcheck="false">
      ${iconBtn("close","清空搜索",'id="clear-q"')}<kbd>${/Mac/.test(navigator.platform)?"⌘":"Ctrl"} K</kbd></div>
    <div class="filters">
      <div class="filter-group">
        <label class="filter">${icon("layers",16)}<select id="filter-category" aria-label="知识方向"></select>${icon("down",14)}</label>
        <label class="filter">${icon("tag",16)}<select id="filter-tags" aria-label="标签"></select>${icon("down",14)}</label>
        <button class="filter" id="mine" title="仅看我的账号写入或导入的知识" aria-label="我的知识" aria-pressed="${S.mine}">${icon("user",16)}我的知识</button>
      </div>
      <div class="filter-group second">
        <label class="filter unboxed">${icon("sort",17)}<select id="sort" aria-label="排序">
          <option value="">最近入库</option><option value="recent">最近入库</option></select>${icon("down",14)}</label>
        ${iconBtn("refresh","刷新知识库",'id="refresh"')}
      </div>
    </div>
    <div id="results" aria-live="polite"></div>`;
  filterOptions();
  $("#sort").value = S.sort;
  $("#link-ai").onclick=()=>go("bridge");
  $("#bulk")?.addEventListener("click",()=>go("transfer"));
  const input = $("#query");
  function update() {
    clearTimeout(queryTimer);
    S.offset=0; S.docs=[]; S.seq++; S.selected=-1;
    $("#results").classList.add("loading");
    $("#clear-q").hidden = !input.value;
    queryTimer = setTimeout(loadResults, 145);
  }
  input.oninput = e => {
    if (!e.isComposing) { S.q=input.value.trim();update(); }
  };
  input.addEventListener("compositionend",()=>{S.q=input.value.trim();update();});
  $("#clear-q").onclick = () => {input.value=""; S.q=""; input.focus(); update();};
  $("#filter-category").onchange = e=>{S.category=e.target.value;update();};
  $("#filter-tags").onchange = e=>{S.tag=e.target.value;drawNav();update();};
  $("#sort").onchange=e=>{S.sort=e.target.value;update();};
  $("#mine")?.addEventListener("click",e=>{
    S.mine=!S.mine; e.currentTarget.setAttribute("aria-pressed",String(S.mine));update();
  });
  $("#refresh").onclick = e=>busy(e.currentTarget,refreshList);
  input.onkeydown = e=>{
    if (e.isComposing || e.key!=="Enter" || !$("#results").classList.contains("loading")) return;
    e.stopPropagation();e.preventDefault();clearTimeout(queryTimer);
    const gen=S.generation;
    loadResults().then(()=>{
      if (gen===S.generation && !modal.open && S.docs.length) viewNote(S.docs[0].id);
    });
  };
  $("#results").onclick = resultClick;
  await loadResults();
}
async function refreshList() {
  const gen=S.generation;
  await refreshStats();
  if (gen!==S.generation || !canBrowse()) return;
  filterOptions();
  await loadResults();
}
async function loadResults() {
  if (!canBrowse() || !$("#results")) return;
  const seq=++S.seq;
  const params=filterParams();
  params.set("offset",S.offset);
  const container=$("#results");
  S.selected=-1;
  $("#clear-q").hidden=!$("#query").value;
  $("#sort").options[0].textContent = S.q ? "相关度优先" : "最近入库";
  $("#sort").options[1].hidden = !S.q;
  if (!S.q) {S.sort="";$("#sort").value="";}
  $("#filter-category").parentElement.classList.toggle("selected",!!S.category);
  $("#filter-tags").parentElement.classList.toggle("selected",!!S.tag);
  try {
    const result=await api("search?"+params);
    if(seq!==S.seq) return;
    if (!result.items.length && S.offset>0) {
      S.offset=Math.max(0,Math.floor((result.total-1)/result.limit)*result.limit);
      return loadResults();
    }
    S.docs=result.items;
    container.classList.remove("loading");
    $("#result-count").textContent = result.total;
    $(".heading .actions").hidden=!result.total&&!S.q&&!S.tag&&!S.category&&!S.mine;
    if (!result.total) {container.innerHTML=emptyState();return;}
    const rows = result.items.map(doc => `<article class="entry">
        ${catIcon(doc.category)}
        <div class="entry-text">
        <div class="titleline">
          <button class="entry-title" data-open="${doc.id}">${markMatches(doc.title)}</button>
        </div>
        <p class="summary">${markMatches(doc.summary)}</p>
        <div class="metadata"><span class="category">${esc(doc.category)}</span>
          ${doc.tags.length?'<span class="divider"></span>':""}
          ${tagsHtml(doc.tags.slice(0,5))}${doc.tags.length>5?"<small>+"+(doc.tags.length-5)+"</small>":""}
        </div>
        </div>
        <div class="entry-end">
          <span title="${esc(doc.author)} · ${dt(doc.updated,true)}">${ago(doc.updated)}</span>
          <small>#${doc.id}</small>
        </div>
      </article>`).join("");
    const pages = Math.ceil(result.total/result.limit);
    const current = Math.floor(S.offset/result.limit)+1;
    container.innerHTML = `<div class="surface entries">${rows}</div>
      <div class="list-foot"><span>共 ${result.total} 条${S.q||S.tag||S.mine||S.category?' · <button class="link" data-reset>清除筛选</button>':""}</span>
      ${pages>1?`<div class="actions"><button class="btn slim" data-offset="${S.offset-result.limit}" ${current<=1?"disabled":""}>上一页</button>
      <span>${current} / ${pages}</span><button class="btn slim" data-offset="${S.offset+result.limit}" ${current===pages?"disabled":""}>下一页</button></div>`:""}</div>`;
  } catch(e) {
    if (seq===S.seq) {
      container.classList.remove("loading");
      container.innerHTML=`<div class="surface empty"><p>${esc(e.message)}</p><button class="btn" data-retry>重试</button></div>`;
    }
  }
}
function emptyState() {
  if (S.q || S.category || S.tag || S.mine) {
    return `<div class="surface empty"><div class="empty-icon">${icon("search",30)}</div>
      <h2>没有匹配的知识</h2><p>换一个短词，或取消方向和标签筛选。</p>
      <button class="btn" data-reset>清除筛选</button></div>`;
  }
  return `<div class="surface empty fresh"><div class="empty-drawing"><img alt="" src="/sheets.svg"></div>
    <h2>准备好接收 AI 的第一条总结</h2>
    <p>生成刷题总结话术，粘贴到项目的 AGENTS.md。<br>AI 写入后，知识会自动出现在这里。</p>
    <div class="actions"><button class="btn" data-import>${icon("upload",17)}导入已有知识</button>
      <button class="btn primary" data-bridge>${icon("plug",17)}接入 AI</button></div></div>`;
}
function resultClick(e) {
  const btn=e.target.closest("button"); if(!btn) return;
  const d=btn.dataset;
  if (d.open) viewNote(+d.open);
  if (d.tag) {S.tag=S.tag===d.tag?"":d.tag; S.offset=0;drawNav();filterOptions(); loadResults();}
  if ("reset" in d) go(S.view);
  if ("bridge" in d) go("bridge",{purpose:"submit"});
  if ("retry" in d) refreshList().catch(err=>notify(err.message,true));
  if ("import" in d) go("transfer");
  if ("offset" in d) { S.offset=+d.offset;loadResults();window.scrollTo(0,0); }
}
// Watch the cheap revision, not the whole tag index. Never disturb a reader's selection.
let checking=false;
async function checkChanges() {
  if (checking || document.hidden || !S.user || !S.stats || !canBrowse() || modal.open ||
      confirmBox.open || S.selected>=0 || !$("#results") || $("#results").classList.contains("loading")) return;
  const seq=S.seq;
  checking=true;
  try {
    const current=await api("changes");
    if(seq===S.seq && !modal.open && S.selected<0 && current.revision!==S.stats?.revision) await refreshList();
  } catch (_) { /* api() shows lost connections and expired logins. */ }
  finally { checking=false; }
}
setInterval(checkChanges, 8000);
document.addEventListener("visibilitychange",checkChanges);

// Markdown subset: text, headings, lists, inline code and fenced code. No HTML, no URL loads.
function inline(text) {
  return text.split(/(\x60[^\x60\n]+\x60|\*\*[^*\n]+\*\*)/g).map((part,i)=>{
    if(!(i%2)) return esc(part);
    if(part[0]==="*") return "<strong>"+esc(part.slice(2,-2))+"</strong>";
    return "<code>"+esc(part.slice(1,-1))+"</code>";
  }).join("");
}
function renderBody(text) {
  const output=[];
  let block=null, language="", plain=[];
  function flush(){
    if (plain.length) { output.push("<p>"+inline(plain.join("\n"))+"</p>"); plain=[]; }
  }
  function flushCode(){
    output.push(`<div class="snippet"><div><span>${esc(language || "代码")}</span>${iconBtn("copy","复制代码","data-copy-code")}</div>
      <pre><code>${esc(block.join("\n"))}</code></pre></div>`);
    block=null;language="";
  }
  for(const line of text.split("\n")){
    if (/^\s*\x60{3}/.test(line)) {
      flush();
      if(block!==null) flushCode();else{block=[];language=line.trim().slice(3,45).trim();}
    } else if (block!==null) block.push(line);
    else if (/^【(适用信号|最小验证|判定与分支|易错点|边界)】/.test(line)) {
      flush();
      const end=line.indexOf("】");
      output.push('<h3 class="section-label">'+esc(line.slice(1,end))+"</h3>");
      const body=line.slice(end+1).replace(/^\s*[：:]?\s*/,"");
      if(body) plain.push(body);
    }
    else if (/^#{1,5}\s/.test(line)) {flush();output.push("<h3>"+inline(line.replace(/^#+\s*/,""))+"</h3>");}
    else if (!line.trim()) flush();
    else plain.push(line.replace(/^[-*] /,"• "));
  }
  flush(); if(block!==null) flushCode();
  return output.join("");
}
let opening=0;
async function viewNote(id) {
  const gen=S.generation, ticket=++opening;
  try {
    const doc=await api("items/"+id);
    if(gen!==S.generation || ticket!==opening || modal.open) return;
    const extra=iconBtn("copy","复制全文","data-copy-all")+
      (doc.deletable?iconBtn("trash","删除知识","data-delete","danger-text"):"");
    const showSummary=doc.summary!==doc.body.trim();
    const extraProof=doc.observations || [];
    const warnings=doc.warnings || [];
    const validation=doc.validation || {};
    const validationLabels={platform_accepted:"平台接受",local_reproduced:"本地复现",
      authoritative_doc:"权威文档",external_writeup:"外部题解（未复现）",hypothesis:"假设（未验证）"};
    openModal(`${modalHead('<span class="doc-no">#'+doc.id+'</span> 知识详情',extra)}
      <article class="detail-scroll">
        <div class="detail-meta">${catIcon(doc.category)}<span>${esc(doc.category)}</span>·<span>${dt(doc.updated,true)}</span></div>
        <h2 class="doc-title">${markMatches(doc.title)}</h2>
        <div class="metadata">${tagsHtml(doc.tags)}</div>
        ${warnings.length?'<div class="quality-note">'+icon("info",16)+'<span>'+warnings.map(esc).join(" ")+'</span></div>':""}
        ${showSummary?'<div class="abstract">'+markMatches(doc.summary)+'</div>':""}
        <div class="prose">${renderBody(doc.body)}</div>
        <dl class="source-box">
          ${validation.status?"<dt>验证级别</dt><dd>"+esc(validationLabels[validation.status]||validation.status)+"</dd>":""}
          ${validation.answer_contract?"<dt>答案契约</dt><dd>"+markMatches(validation.answer_contract)+"</dd>":""}
          ${validation.url?"<dt>验证来源</dt><dd>"+esc(validation.url)+"</dd>":""}
          ${doc.source?"<dt>来源</dt><dd>"+markMatches(doc.source)+"</dd>":""}
          ${doc.evidence?"<dt>验证记录</dt><dd>"+markMatches(doc.evidence)+"</dd>":""}
          <dt>入库账号</dt><dd>${esc(doc.author)}</dd>
        </dl>
        ${extraProof.length?`<section class="observations">
          <h3>补充验证 <span class="count">${extraProof.length}</span></h3>
          ${extraProof.map(item=>`<div class="observation">
            <div class="observation-head"><small>${esc(item.author)} · ${dt(item.created,true)}</small>
              ${item.deletable?`<button class="link danger-text" data-remove-observation="${item.id}">移除</button>`:""}
            </div>
            <p>${markMatches(item.evidence)}</p>
            ${item.source?"<small>来源 "+markMatches(item.source)+"</small>":""}
          </div>`).join("")}
        </section>`:""}
      </article>`,"drawer");
    $(".detail-scroll",modal).onclick=e=>{
      const b=e.target.closest("button");if(!b) return;
      if(b.dataset.tag) {closeModal();go("library",{tag:b.dataset.tag});}
      if("copyCode" in b.dataset) copyText($("pre code",b.closest(".snippet")).textContent);
      if(b.dataset.removeObservation) busy(b,async()=>{
        if(!await ask("移除这条补充记录？","原始知识和其他验证记录会保留。","移除",true)) return;
        await api("items/"+id+"/observations/"+b.dataset.removeObservation,{version:doc.version},"DELETE");
        if(gen!==S.generation || ticket!==opening || !modal.open) return;
        closeModal();
        await Promise.all([refreshList(),viewNote(id)]);
        notify("补充记录已移除");
      });
    };
    $("[data-copy-all]",modal).onclick=()=>copyText("# "+doc.title+"\n\n"+
      (showSummary?doc.summary+"\n\n":"")+doc.body+
      (validation.status?"\n\n验证级别："+(validationLabels[validation.status]||validation.status):"")+
      (validation.answer_contract?"\n答案契约："+validation.answer_contract:"")+
      (validation.url?"\n验证来源："+validation.url:"")+
      (doc.source?"\n\n来源："+doc.source:"")+(doc.evidence?"\n验证："+doc.evidence:"")+
      extraProof.map(item=>"\n\n补充验证："+item.evidence+(item.source?"\n来源："+item.source:"")).join(""));
    $("[data-delete]",modal)?.addEventListener("click",e=>busy(e.currentTarget,async()=>{
      if(!await ask("删除这条知识？","#"+id+" "+doc.title+" 将从团队知识库移除，删除后无法撤销。","删除",true)) return;
      await api("items/"+id,{version:doc.version},"DELETE");
      closeModal();await refreshList();notify("已删除 #"+id);
    }));
  } catch(e){notify(e.message,true);}
}
