"use strict";

const subs = (iconName,label) => `<h2 class="subhead">${icon(iconName,20)}${label}</h2>`;
function table(headings,rows,empty) {
  return rows.length ? `<div class="table-wrap"><table><thead><tr>${headings.map(t=>"<th>"+t+"</th>").join("")}</tr></thead>
    <tbody>${rows.join("")}</tbody></table></div>` : `<div class="nothing">${esc(empty)}</div>`;
}
function download(blob,filename) {
  const url=URL.createObjectURL(blob);
  const a=document.createElement("a");
  a.href=url;a.download=filename;
  document.body.append(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),3000);
}

async function bridgePage() {
  const defaultTool=/Win/.test(navigator.platform) ? "python" : "python3";
  const clients=[["python","Python · python"],["python3","Python · python3"],["py -3","Python · py -3"],
                 ["curl","curl · Linux"],["curl.exe","curl.exe · Windows"],["api","仅生成 API Token"]];
  page.innerHTML = header("Harness 接入","选择用途，为每台设备生成一段独立的 AGENTS.md 话术。") +
    `<section class="surface pad">
      <form id="bridge-form" class="form-grid">
        <div class="choices">
          <label class="choice"><input name="scope" type="radio" value="read" checked>
            <span class="choice-body"><span class="choice-icon">${icon("search",22)}</span>
            <span><strong>比赛检索</strong><small>只读，先返回 3 条摘要，再按 ID 分段读取。</small></span>${icon("circle")}</span>
          </label>
          <label class="choice"><input name="scope" type="radio" value="submit">
            <span class="choice-body"><span class="choice-icon">${icon("edit",21)}</span>
            <span><strong>刷题总结</strong><small>允许检索和新增知识，不能修改、删除或审核。</small></span>${icon("circle")}</span>
          </label>
        </div>
        <div class="field-row">
          <label>知识库地址<input name="url" type="url" required value="${esc(location.origin)}" placeholder="http://192.168.1.10:8765" spellcheck="false"></label>
          <label>命令环境<select name="tool">${options(clients,defaultTool)}</select></label>
        </div>
        <div class="field-row">
          <label>凭据名称<input name="label" placeholder="如：比赛笔记本 · 本地模型" maxlength="50"></label>
          <label>有效期<select name="days">${options([["1","1 天"],["7","7 天"],["30","30 天"],["90","90 天"],["365","365 天"]],"30")}</select></label>
        </div>
        <div id="bridge-tip" class="banner"></div>
        <p class="form-error" hidden></p>
        <div class="actions end"><button class="btn primary" type="submit" id="generate"></button></div>
      </form>
    </section>
    <section class="surface section-gap">
      <div class="panel-head">${subs("key",S.user.admin?"团队接入凭据":"我的接入凭据")}${iconBtn("refresh","刷新凭据列表",'id="refresh-keys"')}</div>
      <div id="key-list"></div>
    </section>`;
  const form=$("#bridge-form");
  function hints() {
    const tool=form.elements.tool.value;
    const apiOnly=tool==="api", python=tool.startsWith("py");
    const tip=$("#bridge-tip");
    tip.classList.toggle("caution",!python);
    tip.innerHTML=icon("info",18)+`<span>${python?"把话术粘贴到 AGENTS.md，24 小时内首次配对。Token 默认存入用户目录；受限沙箱可能存入项目内的 .ctf-kd/，请勿共享。":apiOnly?"Token 仅显示一次，请存入环境变量 KD_TOKEN；KD_URL 填上方地址。":"curl 话术包含明文 Token，请勿提交到版本库。推荐改用 Python 一次性配对。"}
        <br>跨设备使用时，把回环地址换成队友可访问的局域网 IP。</span>`;
    $("#generate").innerHTML=icon(apiOnly?"key":"plug",17)+(apiOnly?"生成 Token":"生成接入话术");
  }
  form.elements.tool.onchange=hints;
  hints();
  form.onsubmit=e=>{
    e.preventDefault();
    const data=Object.fromEntries(new FormData(form));
    data.days=+data.days;data.url=data.url.trim();
    data.label=data.label.trim()||((data.scope==="read"?"比赛检索":"刷题总结")+" · "+data.tool);
    const err=$(".form-error",form);
    errorBox(err);
    busy(e.submitter,async()=>{
      const result=await api("keys",data);
      if(!form.isConnected) return;
      const tokenOnly=!result.prompt;
      const value=result.prompt||result.token;
      let msg=result.claim_until ? "复制到项目根目录的 AGENTS.md。首次配对需在 "+dt(result.claim_until,true)+" 前完成，成功后配对码作废。每台机器单独生成。" :
        tokenOnly ? "此 Token 仅显示一次。请求头使用 Authorization: Bearer 加空格和下方值。" :
        "此话术内含明文 Token，仅用于私有 AGENTS.md。不要提交到版本库。";
      openModal(modalHead(tokenOnly?"API Token":"接入话术已生成")+
        `<div class="form-grid pad">
          <div class="banner ${result.claim_until?"":"caution"}">${icon("info")}<span>${esc(msg)}</span></div>
          <label>${tokenOnly?"Token":"AGENTS.md"}<textarea class="mono generated" rows="${tokenOnly?2:12}" readonly spellcheck="false" id="prompt-text"></textarea></label>
          <div class="hint">${esc(data.label)} · ${result.scope==="read"?"只读":"检索和新增"} · 有效至 ${dt(result.expires,true)}</div>
          <div class="actions end"><button class="btn" data-close>完成</button>
            <button class="btn primary" id="copy-prompt">${icon("copy",16)}复制${tokenOnly?" Token":"话术"}</button></div>
        </div>`,"medium");
      $("#prompt-text").value=value;
      $("#prompt-text").onfocus=e=>e.target.select();
      $("#copy-prompt").onclick=()=>copyText(value);
      await keyList();
    },err);
  };
  $("#refresh-keys").onclick=e=>busy(e.currentTarget,keyList);
  await keyList();
}
async function keyList() {
  const node=$("#key-list");if(!node) return;
  const {items}=await api("keys");
  if(!node.isConnected) return;
  const rows=items.map(k=>{
    const expired=(k.pairing?k.claim_until:k.expires)*1000<=Date.now();
    return `<tr><td class="wide"><strong>${esc(k.label)}</strong><small>${esc(k.owner)}</small></td>
      <td>${k.scope==="read"?"比赛检索":"刷题总结"}</td>
      <td><span class="badge ${expired?"gray":k.pairing?"amber":"green"}">${expired?"已过期":k.pairing?"待配对":"有效"}</span></td>
      <td>${dt(k.pairing?k.claim_until:k.expires,true)}${k.pairing?"<small>配对截止</small>":""}</td>
      <td><button class="link danger-text" data-key="${k.id}">撤销</button></td></tr>`;
  });
  node.innerHTML=table(["名称 / 创建者","用途","状态","截止时间","操作"],rows,"尚未生成接入凭据");
  $$("[data-key]",node).forEach(btn=>btn.onclick=()=>busy(btn,async()=>{
    if(!await ask("撤销接入凭据？","对应的 Token 或配对码将立即失效。","撤销",true)) return;
    await api("keys/"+btn.dataset.key,{},"DELETE");
    await keyList();notify("已撤销接入凭据");
  }));
}

function credentialDialog(value) {
  openModal(modalHead("队员登录信息")+
    `<div class="pad form-grid">
    <div class="banner">${icon("shield")}密码仅显示这一次，请私下交给队员并提醒修改。</div>
    <label>账号<input readonly value="${esc(value.name)}"></label>
    <label>随机密码<input readonly class="mono" value="${esc(value.password)}"></label>
    <div class="actions end"><button class="btn" data-close>完成</button>
      <button class="btn primary" id="copy-login">${icon("copy",16)}复制登录信息</button></div></div>`);
  $("#copy-login").onclick=()=>copyText("账号："+value.name+"\n密码："+value.password);
}
async function teamPage() {
  page.innerHTML=header("团队管理","每位队员使用独立账号，方便管理笔记和访问凭据。")+
    `<section class="surface pad">
      ${subs("users","创建队员账号")}
      <form id="create-member">
        <div class="row-form"><input name="name" required minlength="2" maxlength="32" placeholder="账号名称，2–32 位" aria-label="新账号名称" autocomplete="off">
          <button class="btn primary">${icon("plus",16)}创建账号</button></div>
        <p class="form-error" hidden></p>
      </form>
      <div class="hint">队员可浏览已发布知识、导入导出、管理自己的条目及接入凭据。只有管理员可以审核和管理全队内容。</div>
    </section>
    <section class="surface section-gap"><div class="panel-head">${subs("user","成员列表")}${iconBtn("refresh","刷新成员列表",'id="refresh-users"')}</div>
      <div id="member-list"></div></section>`;
  const form=$("#create-member");
  form.onsubmit=e=>{
    e.preventDefault();
    const error=$(".form-error",form);
    errorBox(error);
    busy(e.submitter,async()=>{
      const user=await api("users",{name:form.elements.name.value.trim()});
      if(!form.isConnected) return;
      form.reset();credentialDialog(user);await teamList();
    },error);
  };
  $("#refresh-users").onclick=e=>busy(e.currentTarget,teamList);
  await teamList();
}
async function teamList() {
  const node=$("#member-list");if(!node) return;
  const {items}=await api("users");
  if(!node.isConnected) return;
  const rows=items.map(u=>`<tr>
    <td class="wide"><strong>${esc(u.name)}</strong>${u.id===S.user.id?" · 我":""}</td>
    <td>${u.admin?"管理员":"队员"}</td>
    <td><span class="badge ${u.active?"green":"gray"}">${u.active?"正常":"已停用"}</span></td>
    <td>${u.notes} 条</td><td>${dt(u.created)}</td>
    <td>${u.admin?"—":`<div class="actions"><button class="link" data-uid="${u.id}" data-action="reset">重置密码</button>
      <button class="link ${u.active?"danger-text":""}" data-uid="${u.id}" data-action="${u.active?"disable":"enable"}">${u.active?"停用":"启用"}</button></div>`}</td></tr>`);
  node.innerHTML=table(["账号","角色","状态","创建知识","加入日期","操作"],rows,"暂无队员");
  $$("[data-uid]",node).forEach(btn=>btn.onclick=()=>busy(btn,async()=>{
    const {uid,action}=btn.dataset;
    const name=items.find(u=>u.id===+uid).name;
    const verb={enable:"启用",disable:"停用",reset:"重置密码"}[action];
    if(!await ask(verb+" · "+name+"？",action==="enable"?"恢复账号登录权限，不恢复旧 Token。":
      "该队员的所有会话和接入凭据将失效，已创建的条目会保留。",verb,action!=="enable")) return;
    const result=await api("users/"+uid,{action});
    if(result.password) credentialDialog(result);else notify("账号已"+verb);
    await teamList();
  }));
}

// Split large files on record boundaries. Each part is previewed under a savepoint.
function splitImport(source,format) {
  const input=source.replace(/^\uFEFF/,"").trim();
  if (!input) throw Error("请先选择文件或粘贴内容。");
  let rows,fmt=format;
  if (format!=="jsonl") {
    try {
      const value=JSON.parse(input);
      const list=Array.isArray(value)?value:Array.isArray(value?.items)?value.items:[value];
      rows=list.map(obj=>JSON.stringify(obj));
      fmt="jsonl";
    } catch (_) {
      if (format==="json"||input.startsWith("[")) throw Error("JSON 格式错误，请检查引号、逗号和换行。");
    }
  }
  if (!rows) {rows=input.split("\n");fmt="jsonl";}
  const parts=[];
  const enc=new TextEncoder();
  let lines=[],size=0,offset=0;
  function flush() {
    if (lines.some(line=>line.trim())) parts.push({text:lines.join("\n"),format:fmt,offset});
    offset+=lines.length;lines=[];size=0;
  }
  for (const line of rows) {
    const bytes=enc.encode(JSON.stringify(line)).length+2;
    if (bytes>8*1024*1024) throw Error("单条记录过大，请检查文件格式。");
    if (lines.length>=1000||size+bytes>8*1024*1024) flush();
    lines.push(line);size+=bytes;
  }
  flush();
  if (!parts.length) throw Error("没有可导入的条目。");
  return parts;
}
async function importParts(parts,preview,status) {
  const all={counts:{live:0,pending:0,duplicate:0,invalid:0},items:[],preview};
  for (let i=0;i<parts.length;i++){
    if (!status.isConnected) throw Error("导入页面已关闭。");
    const part=parts[i];
    status.textContent=(preview?"正在预检":"正在写入")+" · 第 "+(i+1)+" / "+parts.length+" 批";
    const result=await api("import",{text:part.text,format:part.format,preview});
    for(const key in all.counts) all.counts[key]+=result.counts[key];
    result.items.forEach(item=>{item.line+=part.offset;all.items.push(item);});
  }
  status.textContent="";
  return all;
}
function importReport(target,result,nParts) {
  const names={live:"自动发布",pending:"待审核",duplicate:"重复跳过",invalid:"格式错误"};
  const colors={live:"green",pending:"amber",duplicate:"gray",invalid:"red"};
  const {items,counts,preview}=result;
  const problems=items.filter(item=>item.status!=="live");
  const rows=problems.slice(0,100).map(item=>`<tr><td>${item.line}</td>
    <td class="wide">${esc(item.title||"—")}</td><td><span class="badge ${colors[item.status]}">${names[item.status]}</span></td>
    <td class="wide">${esc(item.message||item.reasons?.join("；")||"")}</td></tr>`);
  target.innerHTML=`<div class="panel-head">${subs(preview?"review":"circle",preview?"预检结果 · 尚未写入":"导入完成")}
      <span class="muted">共 ${items.length} 条</span></div>
    <div class="counts">${Object.keys(names).map(k=>`<div><strong>${counts[k]}</strong>${names[k]}</div>`).join("")}</div>
    ${rows.length?table(["序号","标题","处理","原因"],rows,""):""}
    <div class="report-bottom"><p class="hint">${problems.length>100?"仅展开前 100 条异常。":""}${preview?
      "确认时将重新查重，仅写入新条目。"+(nParts>1?"共 "+nParts+" 批，逐批提交；预检不含跨批重复。":""):"已跳过重复和错误条目。"}</p>
      ${preview?`<button class="btn primary" id="commit" ${!(counts.live+counts.pending)?"disabled":""}>确认导入 ${counts.live+counts.pending} 条</button>`:
       '<button class="btn" id="go-home">查看知识库</button>'}</div>`;
  target.hidden=false;
  target.scrollIntoView({block:"nearest"});
}
function transferPage() {
  page.innerHTML=header("导入导出","用 UTF-8 JSON 或 JSONL 在离线设备间迁移知识。")+
    `<div class="transfer-grid">
      <section class="surface pad">
        ${subs("upload","批量导入")}
        <form id="import-form" class="form-grid">
          <label class="dropzone" id="dropzone">
            <input type="file" id="file" accept=".json,.jsonl,.ndjson,.txt">
            ${icon("upload",24)}<strong id="file-name">选择文件或拖放到此处</strong>
            <span>JSON 数组 / 每行一个 JSON 对象</span>
          </label>
          <label>或粘贴文本<textarea rows="6" id="import-text" class="mono" spellcheck="false" placeholder='[{"title":"标题","body":"写下可复用的具体步骤…"}]'></textarea></label>
          <div class="actions apart"><button type="button" class="link" id="use-template">填入空白模板</button>
            <button type="submit" class="btn primary" id="preview">${icon("review",17)}开始预检</button></div>
          <p class="hint" id="progress" aria-live="polite"></p><p class="form-error" hidden></p>
        </form>
      </section>
      <section class="surface pad">
        ${subs("download","导出知识")}
        <form id="export-form" class="form-grid">
          <label>范围<select name="range"><option value="live">全部已发布（${S.stats.total}）</option>
            <option value="mine">我创建的已发布知识</option>
            <option value="starred">我的收藏</option><option value="pending">可见的待审核知识</option></select></label>
          <label>方向<select name="category">${options(S.stats.categories,"","全部方向")}</select></label>
          <label>格式<select name="format"><option value="json">JSON 数组</option><option value="jsonl">JSONL · 每行一条</option></select></label>
          <div class="hint">导出正文及相关字段，不含账号、Token、收藏状态和审核决定。重新导入时会再次审核。</div>
          <button type="submit" class="btn">${icon("download",17)}下载知识文件</button>
        </form>
      </section>
    </div>
    <div class="surface section-gap" id="report" hidden></div>
    <section class="surface pad section-gap format-info">${subs("file","数据格式")}
      <p><code>title</code> 标题和 <code>body</code> 正文必填。建议同时提供 <code>summary</code> 摘要、<code>source</code> 来源、<code>evidence</code> 验证记录、<code>category</code> 方向与 <code>tags</code> 标签数组。</p>
      <button type="button" class="link" id="get-template">${icon("download",15)}下载 JSON 模板</button>
    </section>`;
  const input=$("#import-text"),file=$("#file"),report=$("#report"),drop=$("#dropzone");
  const progress=$("#progress"), err=$(".form-error",$("#import-form"));
  let format="auto", parts=null;
  function reset(){
    parts=null;report.hidden=true;progress.textContent="";errorBox(err);format="auto";
    file.value="";$("#file-name").textContent="选择文件或拖放到此处";
  }
  async function setFile(f){
    if(!f) return;
    reset();input.value="";
    if(f.size>64*1024*1024) {errorBox(err,"请将文件拆到 64 MiB 以内再导入。");return;}
    try{
      input.value=new TextDecoder("utf-8",{fatal:true}).decode(await f.arrayBuffer());
      format=/\.(jsonl|ndjson)$/i.test(f.name)?"jsonl":/\.json$/i.test(f.name)?"json":"auto";
      $("#file-name").textContent=f.name;
    }catch(_){errorBox(err,"读取失败，请检查文件是否为 UTF-8 编码。");}
  }
  file.onchange=()=>setFile(file.files[0]);
  input.oninput=reset;
  drop.ondragover=e=>{e.preventDefault();drop.classList.add("drag");};
  drop.ondragleave=()=>drop.classList.remove("drag");
  drop.ondrop=e=>{e.preventDefault();drop.classList.remove("drag");setFile(e.dataTransfer.files[0]);};
  const template=JSON.stringify([{title:"",category:"通用",summary:"",body:"",tags:[],source:"",evidence:""}],null,2);
  $("#get-template").onclick=()=>download(new Blob([template+"\n"],{type:"application/json"}),"ctf-kd-template.json");
  $("#use-template").onclick=async()=>{
    if(input.value.trim() && !await ask("替换当前内容？","已粘贴或选择的内容将被空白模板替换。","替换"))return;
    reset();input.value=template;input.focus();
    const pos=template.indexOf('""')+1;input.setSelectionRange(pos,pos);
  };
  function perform(preview,btn) {
    busy(btn,async()=>{
      errorBox(err);
      if (preview) {report.hidden=true;parts=splitImport(input.value,format);}
      if (!parts) throw Error("请重新预检。");
      const frozen=parts;
      file.disabled=input.disabled=$("#use-template").disabled=true;
      try {
        const result=await importParts(frozen,preview,progress);
        if(frozen!==parts || !report.isConnected) return;
        importReport(report,result,frozen.length);
        if(preview) $("#commit").onclick=e=>perform(false,e.currentTarget);
        else {
          parts=null;$("#go-home").onclick=()=>go("library");
          await refreshStats();
          if ($("#export-form")) $("#export-form").elements.range.options[0].textContent="全部已发布（"+S.stats.total+"）";
          notify("导入完成");
        }
      } finally {
        file.disabled=input.disabled=$("#use-template").disabled=false;
        progress.textContent="";
      }
    },err);
  }
  $("#import-form").onsubmit=e=>{e.preventDefault();perform(true,e.submitter);};
  $("#export-form").onsubmit=e=>{
    e.preventDefault();
    const data=Object.fromEntries(new FormData(e.target));
    busy(e.submitter,async()=>{
      const params=new URLSearchParams({format:data.format,category:data.category});
      if(data.range==="pending") params.set("stage","pending");
      if(["mine","starred"].includes(data.range)) params.set(data.range,"1");
      const res=await fetch("/api/export?"+params);
      if(res.status===401){showLogin("登录已过期。");return;}
      if(!res.ok) throw Error("导出未完成，请重试。");
      download(await res.blob(),"ctf-kd-"+dt(Date.now()/1000)+"."+data.format);
    });
  };
}
