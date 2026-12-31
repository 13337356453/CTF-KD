"use strict";

const subs = (iconName,label) => `<h2 class="subhead">${icon(iconName,20)}${label}</h2>`;
function table(headings,rows,empty) {
  return rows.length ? `<div class="table-wrap"><table><thead><tr>${headings.map(t=>"<th>"+t+"</th>").join("")}</tr></thead>
    <tbody>${rows.join("")}</tbody></table></div>` : `<div class="nothing">${esc(empty)}</div>`;
}
async function bridgePage() {
  const defaultTool=/Win/.test(navigator.platform) ? "python" : "python3";
  const clients=[["python","Python · python"],["python3","Python · python3"],["py -3","Python · py -3"],
                 ["curl","curl · Linux"],["curl.exe","curl.exe · Windows"],["api","仅生成 API Token"]];
  const team=S.user.admin?`<button class="btn" id="team">${icon("users",17)}队员账号</button>`:"";
  page.innerHTML = header("AI 接入","选择用途，生成一段粘贴到 AGENTS.md 的话术。",team) +
    `<section class="surface pad">
      <form id="bridge-form" class="form-grid">
        <div class="choices">
          <label class="choice"><input name="scope" type="radio" value="read" checked>
            <span class="choice-body"><span class="choice-icon">${icon("search",22)}</span>
            <span><strong>比赛检索</strong><small>只读，先返回 3 条摘要，再按 ID 分段读取。</small></span>${icon("circle")}</span>
          </label>
          <label class="choice"><input name="scope" type="radio" value="submit">
            <span class="choice-body"><span class="choice-icon">${icon("book",21)}</span>
            <span><strong>刷题总结</strong><small>提炼原子技术卡，包含适用信号、最小验证和判定分支。</small></span>${icon("circle")}</span>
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
  $("#team")?.addEventListener("click",()=>go("team"));
  const form=$("#bridge-form");
  form.elements.scope.value=S.purpose;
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
  page.innerHTML=header("队员账号","每位队员使用独立账号与接入凭据。",'<button class="btn" id="back-bridge">返回接入</button>')+
    `<section class="surface pad">
      ${subs("users","创建队员账号")}
      <form id="create-member">
        <div class="row-form"><input name="name" required minlength="2" maxlength="32" placeholder="账号名称，2–32 位" aria-label="新账号名称" autocomplete="off">
          <button class="btn primary">${icon("plus",16)}创建账号</button></div>
        <p class="form-error" hidden></p>
      </form>
      <div class="hint">队员可检索、导入导出和接入 AI，只能删除自己账号写入或导入的知识。</div>
    </section>
    <section class="surface section-gap"><div class="panel-head">${subs("user","成员列表")}${iconBtn("refresh","刷新成员列表",'id="refresh-users"')}</div>
      <div id="member-list"></div></section>`;
  $("#back-bridge").onclick=()=>go("bridge");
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
  node.innerHTML=table(["账号","角色","状态","入库数量","加入日期","操作"],rows,"暂无队员");
  $$("[data-uid]",node).forEach(btn=>btn.onclick=()=>busy(btn,async()=>{
    const {uid,action}=btn.dataset;
    const name=items.find(u=>u.id===+uid).name;
    const verb={enable:"启用",disable:"停用",reset:"重置密码"}[action];
    if(!await ask(verb+" · "+name+"？",action==="enable"?"恢复账号登录权限，不恢复旧 Token。":
      "该队员的所有会话和接入凭据将失效，已入库的知识会保留。",verb,action!=="enable")) return;
    const result=await api("users/"+uid,{action});
    if(result.password) credentialDialog(result);else notify("账号已"+verb);
    await teamList();
  }));
}

// JSONL is the native portable format: bound memory even for large team libraries.
// Also accept legacy JSON arrays and objects exported by older versions.
async function* readRecords(file) {
  const decode=new TextDecoder("utf-8",{fatal:true});
  if (/\.json$/i.test(file.name)) {
    if(file.size>128*1024*1024) throw Error("旧版 JSON 超过 128 MiB，请使用逐行的 JSONL 文件。");
    let value;
    try { value=JSON.parse(decode.decode(await file.arrayBuffer())); }
    catch (_) { throw Error("文件不是有效的 UTF-8 JSON。"); }
    const list=Array.isArray(value)?value:value?.items;
    if(!Array.isArray(list)) throw Error("请选择导出的知识库文件。");
    for(let i=0;i<list.length;i++) yield [i+1,list[i]];
    return;
  }
  let rest="", number=0;
  const block=256*1024;
  for(let start=0;start<file.size;start+=block) {
    const bytes=await file.slice(start,start+block).arrayBuffer();
    const more=start+block<file.size;
    try { rest+=decode.decode(bytes,{stream:more}); }
    catch (_) { throw Error("文件不是 UTF-8 编码。"); }
    const lines=rest.split("\n");
    rest=more?lines.pop():"";
    if(rest.length>512*1024) throw Error("第 "+(number+1)+" 行过长，请确认文件是逐行 JSONL。");
    for(const line of lines) {
      number++;
      if(!line.trim()) continue;
      let value, parseError="";
      try { value=JSON.parse(line); } catch (error) { parseError="JSON 语法错误："+error.message; }
      yield [number,value,parseError];
    }
  }
}

async function mergeFile(file,progress) {
  const counts={live:0,duplicate:0,invalid:0},errors=[];
  const encoder=new TextEncoder();
  let items=[],lines=[],bytes=0,done=0,added=0;
  async function send() {
    if(!items.length) return;
    if(!progress.isConnected) throw Error("已停止导入。");
    progress.textContent="已处理 "+done+" 条，正在合并下一批…";
    const part=await api("import",{items});
    added+=part.observations_added || 0;
    for(const key in counts) counts[key]+=part.counts[key];
    for(const err of part.errors) {
      if(errors.length<50) errors.push({line:lines[err.line-1],message:err.message});
    }
    done+=items.length;
    items=[];lines=[];bytes=0;
  }
  try {
    for await (const [line,value,parseError] of readRecords(file)) {
      if(parseError) {
        counts.invalid++;done++;
        if(errors.length<50) errors.push({line,message:parseError});
        continue;
      }
      const size=encoder.encode(JSON.stringify(value)).length+1;
      if(size>512*1024) throw Error("第 "+line+" 条记录过大。");
      if(items.length>=250||bytes+size>4*1024*1024) await send();
      items.push(value);lines.push(line);bytes+=size;
    }
    await send();
    if(!done) throw Error("文件中没有知识。");
    return {counts,errors,done,added};
  } catch(e) {
    throw Error((done?"已处理 "+done+" 条。":"")+e.message+" 可重新选择同一文件继续，重复项会自动跳过。");
  }
}

function importReport(node,result) {
  const {counts,errors,done,added}=result;
  const rows=errors.map(e=>`<tr><td>${e.line}</td><td class="wide">${esc(e.message)}</td></tr>`);
  node.innerHTML=`<div class="panel-head">${subs("circle","导入完成")}<span class="muted">共 ${done} 条</span></div>
    <div class="counts"><div><strong>${counts.live}</strong>已入库</div><div><strong>${counts.duplicate}</strong>正文重复</div>
      <div><strong>${counts.invalid}</strong>格式错误</div></div>
    ${added?`<p class="hint">已保存 ${added} 条补充验证记录。</p>`:""}
    ${rows.length?table(["文件序号","跳过原因"],rows,""):""}
    <div class="report-bottom"><span class="hint">${counts.invalid>50?"仅显示前 50 条错误。":"正文与归属未被覆盖。"}</span>
      <button class="btn" id="go-home">查看知识库</button></div>`;
  node.hidden=false;
  $("#go-home").onclick=()=>go("library");
  node.scrollIntoView({block:"nearest"});
}

async function clearDialog() {
  const state=await api("changes");
  if(!S.user||S.view!=="transfer"||S.importing) return;
  if(!state.total) {await refreshStats(); if(S.view==="transfer" && S.user) transferPage();return;}
  const expected="清空 "+state.total;
  openModal(modalHead("清空团队知识库？")+`<form id="clear-form" class="pad form-grid">
    <p>全部 <strong>${state.total}</strong> 条知识都会被删除，操作无法撤销。账号、密码和 AI 接入凭据将保留。</p>
    <label>输入「${expected}」确认（中间有一个空格）
      <input autocomplete="off" name="confirm" required autofocus></label>
    <p class="form-error" hidden></p>
    <div class="actions end"><button type="button" class="btn" data-close>取消</button>
      <button type="submit" class="btn danger" disabled>永久删除</button></div>
    </form>`);
  const form=$("#clear-form"), submit=$("[type=submit]",form);
  form.oninput=()=>{submit.disabled=form.elements.confirm.value!==expected;};
  form.onsubmit=e=>{
    e.preventDefault();
    if(form.elements.confirm.value!==expected) return;
    busy(submit,async()=>{
      const result=await api("items",{confirm:expected,revision:state.revision},"DELETE");
      closeModal();
      await refreshStats();
      await go("library");
      notify("已删除 "+result.deleted+" 条知识");
    },$(".form-error",form));
  };
}

function transferPage() {
  page.innerHTML=header("导入导出","把知识库带到另一台设备。文件只包含知识，不包含账号、密码或接入凭据。")+
    `<div class="transfer-grid">
      <section class="surface pad move-card">
        ${subs("download","导出知识库")}
        <div class="move-body"><div class="move-total"><strong id="export-total">${S.stats.total}</strong> 条知识</div>
          <p class="muted">下载一个 JSONL 文件，换台设备直接导入。</p></div>
        <button class="btn primary" id="export">${icon("download",17)}导出全部知识</button>
      </section>
      <section class="surface pad move-card">
        ${subs("upload","导入知识库")}
        <label class="dropzone" id="dropzone">
          <input type="file" id="file" accept=".jsonl,.ndjson,.json">
          ${icon("upload",25)}<strong id="file-name">选择文件，或拖放到这里</strong>
          <span>JSONL / JSON · 跳过重复正文，合并补充记录并升级验证</span>
        </label>
        <button type="button" class="btn" id="merge" disabled>${icon("upload",17)}合并导入</button>
        <p class="hint" id="progress" aria-live="polite"></p><p class="form-error" id="import-error" hidden></p>
      </section>
    </div>
    <section class="surface section-gap" id="report" hidden></section>
    ${S.user.admin?`<section class="surface pad section-gap clear-zone" id="clear-zone">
      <div><h2>清空知识库</h2><p class="muted">删除全队的所有知识。建议先导出备份。</p></div>
      <button class="btn danger-text" id="clear-library">${icon("trash",16)}清空知识库</button></section>`:""}`;
  const input=$("#file"),report=$("#report"),drop=$("#dropzone"),merge=$("#merge");
  const progress=$("#progress"),err=$("#import-error"),exp=$("#export");
  const clear=$("#clear-library");
  let chosen=null;
  function sync() {
    $("#export-total").textContent=S.stats.total;
    exp.disabled=!S.stats.total||S.importing;
    if(clear) {
      clear.disabled=S.importing;
      $("#clear-zone").hidden=!S.stats.total;
    }
    input.disabled=S.importing;
    merge.disabled=!chosen||S.importing;
  }
  function choose(f) {
    if(!f||S.importing) return;
    errorBox(err);report.hidden=true;input.value="";chosen=null;
    $("#file-name").textContent=f.name;
    if(!/\.(json|jsonl|ndjson)$/i.test(f.name)) errorBox(err,"请选择 JSONL 或 JSON 文件。");
    else chosen=f;
    sync();
  }
  input.onchange=()=>choose(input.files[0]);
  drop.ondragover=e=>{e.preventDefault();drop.classList.add("drag");};
  drop.ondragleave=()=>drop.classList.remove("drag");
  drop.ondrop=e=>{
    e.preventDefault();drop.classList.remove("drag");
    if(e.dataTransfer.files.length!==1) {errorBox(err,"每次请选择一个知识库文件。");return;}
    choose(e.dataTransfer.files[0]);
  };
  merge.onclick=async()=>{
    if(!chosen||S.importing) return;
    S.importing=true;sync();errorBox(err);report.hidden=true;
    progress.textContent="正在读取文件…";
    try {
      const result=await mergeFile(chosen,progress);
      if(!report.isConnected) return;
      importReport(report,result);
      chosen=null;
      $("#file-name").textContent="选择文件，或拖放到这里";
    } catch(e) {errorBox(err,e.message);}
    finally {
      S.importing=false;
      progress.textContent="";
      if(report.isConnected) {
        try {await refreshStats();} catch(e) {notify(e.message,true);}
        if(report.isConnected) sync();
      }
    }
  };
  exp.onclick=()=>busy(exp,async()=>{
    // Native browser download; never buffer the library in the page.
    await api("changes");
    const a=document.createElement("a");
    a.href="/api/export?format=jsonl";
    a.download="ctf-kd.jsonl";
    document.body.append(a);a.click();a.remove();
  });
  if(clear) clear.onclick=()=>busy(clear,clearDialog);
  sync();
}
