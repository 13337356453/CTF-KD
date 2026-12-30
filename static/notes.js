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
  const re = new RegExp("("+words.map(w=>w.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")).join("|")+")","ig");
  return text.split(re).map((part,i)=> i%2 ? "<mark>"+esc(part)+"</mark>" : esc(part)).join("");
}
function tagsHtml(tags) {
  return tags.map(tag=>`<button type="button" class="tag" data-tag="${esc(tag)}" title="按标签筛选：${esc(tag)}">${esc(tag)}</button>`).join("");
}
function starButton(doc) {
  const label = doc.starred ? "取消收藏" : "收藏";
  return `<button type="button" class="icon-btn star-btn ${doc.starred?"on":""}" data-star="${doc.id}" title="${label}" aria-label="${label}" aria-pressed="${!!doc.starred}">${icon("star",18,doc.starred)}</button>`;
}
function filterParams() {
  const p = new URLSearchParams();
  if (S.q) p.set("q",S.q);
  if (S.category) p.set("category",S.category);
  if (S.tag) p.set("tag",S.tag);
  if (S.sort) p.set("sort",S.sort);
  if (S.mine) p.set("mine","1");
  if (S.view==="favorites") p.set("starred","1");
  if (S.view==="review") p.set("stage","pending");
  return p;
}
function filterOptions() {
  if (!$("#filter-tags")) return;
  const items = S.stats.tags.map(([tag,n]) => [tag,tag+" ("+n+")"]);
  if (S.tag && !items.some(([tag])=>tag===S.tag)) items.unshift([S.tag,S.tag]);
  $("#filter-tags").innerHTML = options(items,S.tag,"全部标签");
  const opts = S.stats.categories.map(c=>[c,c+(S.view==="library"?" ("+(S.stats.counts[c]||0)+")":"")]);
  $("#filter-category").innerHTML = options(opts,S.category,"全部方向");
}
let queryTimer;
async function browse() {
  clearTimeout(queryTimer);
  const isReview = S.view==="review";
  const actions = `${isReview ? "" : `<button class="btn" id="bulk">${icon("upload",17)}导入</button>
      <button class="btn primary" id="new">${icon("plus",18)}新建知识</button>`}`;
  page.innerHTML = header(views[S.view][0]+' <span class="count" id="result-count"></span>', "",actions) +
    (isReview ? `<div class="banner">${icon("review",20)}<span>${S.user.admin?"只列出需要判断的内容。请核对来源、验证记录和相似条目后再发布。":"这里只显示你提交的待审内容。补齐验证信息并保存后会自动复审。"} 审核期间，原有版本仍可检索。</span></div>` : "") +
    `<div class="searchbox">${icon("search",23)}
      <input id="query" type="text" maxlength="512" placeholder="搜索关键词、代码片段、报错信息或 #编号…" aria-label="搜索知识" value="${esc(S.q)}" autocomplete="off" spellcheck="false">
      ${iconBtn("close","清空搜索",'id="clear-q"')}<kbd>${/Mac/.test(navigator.platform)?"⌘":"Ctrl"} K</kbd></div>
    <div class="filters">
      <div class="filter-group">
        <label class="filter">${icon("layers",16)}<select id="filter-category" aria-label="知识方向"></select>${icon("down",14)}</label>
        <label class="filter">${icon("tag",16)}<select id="filter-tags" aria-label="标签"></select>${icon("down",14)}</label>
        ${!isReview || S.user.admin ? `<button class="filter" id="mine" aria-pressed="${S.mine}">${icon("user",16)}我创建的</button>`:""}
      </div>
      <div class="filter-group second">
        <label class="filter unboxed">${icon("sort",17)}<select id="sort" aria-label="排序">
          <option value="">最近更新</option><option value="recent">最近更新</option></select>${icon("down",14)}</label>
        ${iconBtn("refresh","刷新知识库",'id="refresh"')}
      </div>
    </div>
    <div id="results" aria-live="polite"></div>`;
  filterOptions();
  $("#sort").value = S.sort;
  $("#new")?.addEventListener("click",()=>editNote());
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
      if (gen===S.generation && !modal.open && S.docs.length) viewNote(S.docs[0].id,S.docs[0].stage);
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
  $("#sort").options[0].textContent = S.q ? "相关度优先" : "最近更新";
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
    if (!result.total) {container.innerHTML=emptyState();return;}
    const rows = result.items.map(doc => `<article class="entry">
        ${catIcon(doc.category)}
        <div class="entry-text">
        <div class="titleline">
          <button class="entry-title" data-open="${doc.id}">${markMatches(doc.title)}</button>
          ${doc.has_pending && doc.has_live ? '<span class="badge amber">待审修订</span>':""}
        </div>
        <p class="summary">${markMatches(doc.summary)}</p>
        <div class="metadata"><span class="category">${esc(doc.category)}</span>
          ${doc.tags.length?'<span class="divider"></span>':""}
          ${tagsHtml(doc.tags.slice(0,5))}${doc.tags.length>5?"<small>+"+(doc.tags.length-5)+"</small>":""}
        </div>
        ${doc.stage==="pending"?`<p class="reasons">${icon("info",14)}${esc(doc.reasons.join(" · "))}</p>`:""}
        </div>
        <div class="entry-end">
          ${doc.stage==="live"?starButton(doc):'<span class="badge amber">待审核</span>'}
          <span title="${esc(doc.editor_name)} · ${dt(doc.updated,true)}">${ago(doc.updated)}</span>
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
  let name="search",title="没有匹配的知识",info="尝试缩短搜索词，或移除方向和标签筛选。",button="清除筛选",attr="data-reset";
  const blank = !S.q&&!S.category&&!S.tag&&!S.mine;
  if (blank && S.view==="review") {
    name="circle"; title="待审核列表为空";info="有需要核实的内容时，会显示在这里。";button="浏览知识库";attr="data-home";
  } else if (blank && S.view==="favorites") {
    name="star"; title="还没有收藏";info="点击条目右侧的星标，把常用知识放在这里。";button="浏览知识库";attr="data-home";
  } else if (blank) {
    return `<div class="surface empty fresh"><div class="empty-drawing"><img alt="" src="/sheets.svg"></div>
      <h2>创建你的第一条知识</h2><p>从一道题的复盘开始，或从 JSON / JSONL 文件导入已有笔记。</p>
      <div class="actions"><button class="btn" data-import>${icon("upload",17)}批量导入</button>
      <button class="btn primary" data-create>${icon("plus",17)}新建知识</button></div></div>`;
  }
  return `<div class="surface empty"><div class="empty-icon">${icon(name,30)}</div><h2>${title}</h2>
    <p>${info}</p><button class="btn" ${attr}>${button}</button></div>`;
}
function resultClick(e) {
  const btn=e.target.closest("button"); if(!btn) return;
  const d=btn.dataset;
  if (d.open) viewNote(+d.open,S.view==="review"?"pending":"live");
  if (d.tag) {S.tag=S.tag===d.tag?"":d.tag; S.offset=0;drawNav();filterOptions(); loadResults();}
  if (d.star) toggleStar(btn,S.docs.find(doc=>doc.id===+d.star));
  if ("reset" in d) go(S.view);
  if ("home" in d) go("library");
  if ("create" in d) editNote();
  if ("retry" in d) refreshList().catch(err=>notify(err.message,true));
  if ("import" in d) go("transfer");
  if ("offset" in d) { S.offset=+d.offset;loadResults();window.scrollTo(0,0); }
}
function toggleStar(button,doc) {
  if (!doc) return;
  busy(button, async()=>{
    const res=await api("items/"+doc.id+"/star",{starred:!doc.starred});
    doc.starred=res.starred;
    if(button.isConnected) {
      button.setAttribute("aria-pressed",String(doc.starred));
      button.classList.toggle("on",doc.starred);
      button.title=doc.starred?"取消收藏":"收藏";
      button.setAttribute("aria-label",button.title);
      button.innerHTML=icon("star",18,doc.starred);
    }
    await refreshList();
  });
}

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
    else if (/^#{1,5}\s/.test(line)) {flush();output.push("<h3>"+inline(line.replace(/^#+\s*/,""))+"</h3>");}
    else if (!line.trim()) flush();
    else plain.push(line.replace(/^[-*] /,"• "));
  }
  flush(); if(block!==null) flushCode();
  return output.join("");
}
let opening=0;
async function viewNote(id,stage="live") {
  const gen=S.generation, ticket=++opening;
  try {
    const doc=await api("items/"+id+"?stage="+stage);
    if(gen!==S.generation || ticket!==opening || S.editing) return;
    const pending=doc.stage==="pending";
    const extra=`${pending?"":starButton(doc)}
      ${iconBtn("copy","复制全文","data-copy-all")}
      ${doc.editable?iconBtn("edit","编辑知识","data-edit"):""}
      ${doc.editable&&!pending?iconBtn("trash","删除知识","data-delete","danger-text"):""}`;
    const compare=doc.has_pending && doc.has_live;
    const warning = pending ? `<div class="review-box"><b>需要核实 · 完整度 ${doc.score}/100</b>
       ${doc.reasons.map(reason=>`<p>${esc(reason)}</p>`).join("")}
       ${compare?'<button class="link" data-compare>查看已发布版本 →</button>':""}</div>`
       : compare ? '<div class="review-box">此条目有待审核的修订。 <button class="link" data-compare>查看修订 →</button></div>' : "";
    openModal(`${modalHead(`<span class="doc-no">#${doc.id}</span> ${pending?"待审核":"知识详情"}`,extra)}
      <article class="detail-scroll">
        <div class="detail-meta">${catIcon(doc.category)}<span>${esc(doc.category)}</span>·<span>${dt(doc.updated,true)}</span></div>
        <h2 class="doc-title">${esc(doc.title)}</h2>
        <div class="metadata">${tagsHtml(doc.tags)}</div>
        ${warning}
        ${doc.summary===doc.body.trim()?"":'<div class="abstract">'+esc(doc.summary)+'</div>'}
        <div class="prose">${renderBody(doc.body)}</div>
        <dl class="source-box">
          <dt>来源</dt><dd>${esc(doc.source||"未填写")}</dd>
          <dt>验证记录</dt><dd>${esc(doc.evidence||"未填写")}</dd>
          <dt>创建者</dt><dd>${esc(doc.author)} · ${dt(doc.created,true)}</dd>
          <dt>审核状态</dt><dd>${pending?"待审核":doc.reviewer?"人工通过 · "+esc(doc.reviewer):"自动通过"} · 完整度 ${doc.score}/100</dd>
        </dl>
      </article>
      ${pending?`<div class="modal-foot">${S.user.admin?
        '<button class="btn danger-text" data-reject>驳回</button><button class="btn primary" data-approve>'+icon("check")+'审核通过</button>':
        '<button class="btn danger-text" data-delete>删除条目</button><button class="btn primary" data-edit>补充信息</button>'}</div>`:""}`, "drawer");
    $(".detail-scroll",modal).onclick = e => {
      const b=e.target.closest("button");if(!b) return;
      if(b.dataset.tag) {closeModal();go("library",{tag:b.dataset.tag});}
      if("copyCode" in b.dataset) copyText($("pre code",b.closest(".snippet")).textContent);
      if("compare" in b.dataset) viewNote(id,pending?"live":"pending");
    };
    $("[data-copy-all]",modal).onclick=()=>copyText("# "+doc.title+"\n\n"+doc.summary+"\n\n"+doc.body+
      (doc.source?"\n\n来源："+doc.source:"")+(doc.evidence?"\n验证："+doc.evidence:""));
    $("[data-star]",modal)?.addEventListener("click",e=>toggleStar(e.currentTarget,doc));
    $$("[data-edit]",modal).forEach(btn=>btn.onclick=()=>busy(btn,async()=>{
      editNote(!pending && compare ? await api("items/"+id+"?stage=pending") : doc);
    }));
    $("[data-delete]",modal)?.addEventListener("click",e=>busy(e.currentTarget,async()=>{
      if(!await ask("删除这条知识？","将移除 #"+id+" 的全部版本与收藏记录。此操作不可撤销。","删除",true)) return;
      await api("items/"+id,{version:doc.version},"DELETE");
      closeModal();await refreshList();notify("已删除 #"+id);
    }));
    for(const action of ["approve","reject"]) {
      const btn=$("[data-"+action+"]",modal);if(!btn) continue;
      btn.onclick=()=>busy(btn,async()=>{
        const approve=action==="approve";
        if (!await ask(approve?"确认通过审核？":"驳回这份内容？",
            approve?"请确认内容和验证记录可信。通过后，团队和 Harness 均可检索。":
            (doc.has_live?"只丢弃修订，保留原版。":"将移除该待审条目。"),approve?"通过并发布":"驳回",!approve)) return;
        await api("items/"+id+"/review",{action,version:doc.version});
        closeModal();await refreshList();notify(approve?"审核通过，已发布":"已驳回待审内容");
      });
    }
  } catch(e){notify(e.message,true);}
}
function editNote(doc=null) {
  const d=doc||{category:S.category||"通用",tags:S.tag?[S.tag]:[]};
  const field=(name,placeholder,max,fields="")=>`<input name="${name}" value="${esc(d[name])}" maxlength="${max}" placeholder="${esc(placeholder)}" ${fields}>`;
  openModal(modalHead(doc?"编辑知识 · #"+doc.id:"新建知识")+
    `<form id="editor">
      <div class="form-grid editor-body">
        <div class="field-row top-fields">
          <label><span>标题 <em>*</em></span>${field("title","用现象和关键结论概括",100,"required minlength=2 autofocus")}</label>
          <label>方向<select name="category">${options(S.stats.categories,d.category)}</select></label>
        </div>
        <label>摘要${field("summary","优先返回给 Harness 的一句话；留空自动提取",240)}</label>
        <label>标签${field("tags","用逗号分隔，如 Python, 编码, UTF-8",350)}</label>
        <label><span>正文 <em>*</em> <small>支持 Markdown 标题、行内代码和三反引号代码块</small></span>
          <textarea name="body" required minlength="8" maxlength="32768" rows="8" spellcheck="false" placeholder="适用条件、操作步骤、代码片段和常见误区…">${esc(d.body)}</textarea></label>
        <label>来源${field("source","题名、环境版本或资料出处",200)}</label>
        <label>验证记录<textarea name="evidence" rows="2" maxlength="600" placeholder="写下实际输入、输出和观察结果，便于自动审核">${esc(d.evidence)}</textarea></label>
        <div class="hint">${icon("shield",16)}保存时自动检查格式、重复和可信线索。信息不足将进入待审核；请先移除凭据和真实 Flag。</div>
        <p class="form-error" hidden></p>
      </div>
      <div class="modal-foot"><button type="button" class="btn" data-close>取消</button>
        <button type="submit" class="btn primary" id="save-note">${icon("check",16)}保存知识</button>
      </div>
    </form>`, "editor");
  const form=$("#editor");
  form.elements.tags.value=d.tags.join(", ");
  form.oninput=()=>form.dataset.dirty="1";
  form.onsubmit=e=>{
    e.preventDefault();
    const data=Object.fromEntries(new FormData(form));
    data.tags=data.tags.split(/[,，]/).map(t=>t.trim()).filter(Boolean);
    if(doc) data.version=doc.version;
    const error=$(".form-error",form);
    errorBox(error);
    busy($("#save-note"),async()=>{
      try {
        const result=await api(doc?"items/"+doc.id:"items",data,doc?"PUT":"POST");
        if(result.status==="duplicate") throw Error(result.message+(result.id?" 见 #"+result.id:""));
        closeModal();
        const status=result.stage||result.status;
        if (result.status==="unchanged") { notify(result.message);return; }
        if (status==="pending") {
          await refreshStats();await go("review");await viewNote(result.id,"pending");
          notify("已保存，需核实后发布");
        } else {
          await refreshStats();await go("library");notify("已保存并发布 #"+result.id);
        }
      } catch(err) {
        if (form.isConnected) {
          errorBox(error,err.message);error.scrollIntoView({block:"nearest"});
        } else notify(err.message,true);
      }
    });
  };
}
