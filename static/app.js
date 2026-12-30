"use strict";

// Shared UI primitives. Never interpolate unescaped note contents into markup.
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
const esc = value => String(value ?? "").replace(/[&<>"']/g, c =>
  ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"})[c]);
const paths = {
  user:'M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2 M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
  users:'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0 M17 4a4 4 0 0 1 0 7.5 M18 15a5 5 0 0 1 4 5v1',
  lock:'M5 10h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1 M8 10V7a4 4 0 1 1 8 0v3 M12 14v3',
  eye:'M2 12S5 5 12 5s10 7 10 7-3 7-10 7S2 12 2 12 M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  hide:'M3 3l18 18 M10 5.2Q17 4 22 12q-1 2.3-3 4 M6 6.8Q3 9 2 12q4 9 14 6 M10 10a3 3 0 0 0 4 4',
  right:'M4 12h16 M14 6l6 6-6 6', chev:'m9 6 6 6-6 6', down:'m6 9 6 6 6-6',
  left:'M20 12H4m6-6-6 6 6 6',
  terminal:'M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2 M6 9l3 3-3 3 M12 15h5',
  panel:'M5 3.5h14Q21.5 3.5 21.5 6v12q0 2.5-2.5 2.5H5q-2.5 0-2.5-2.5V6q0-2.5 2.5-2.5 M9 4v16',
  keyboard:'M4 5h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7q0-2 2-2 M5.5 9H6m3.5 0h.5m4 0h.5m3.5 0h.5 M6 12h.5m3 0h.5m4 0h.5m3.5 0h.5 M9 15.5h6',
  library:'M4 4h5v16H4z M9 4h4v16H9z M14.7 5l4-1 3.2 15-4.1 1z M4 8h5 M9 16h4',
  star:'m12 2.5 3 6.2 6.8 1-4.9 4.8 1.2 6.8-6.1-3.2-6.1 3.2 1.2-6.8-4.9-4.8 6.8-1z',
  review:'M9 4H6a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-3 M9 2h6v4H9z M8 13l3 3 5-6',
  plug:'m14 6 4-4 M18 10l4-4 M11 5l8 8 M12 6l-5 5q-3 3 0 6t6 0l5-5 M7 17l-5 5',
  transfer:'M8 3v17M3 8l5-5 5 5 M16 21V4 M11 16l5 5 5-5',
  gear:'M10 2h4l.6 2.4 2.1.9 2.2-1.2 2.7 2.8-1.1 2.1.8 2.1 1.2.4V14l-2 1-.8 2 1 2-2.5 2.2-2.2-1-2 .8-.5 1h-3l-.6-1.9-2-.8-2.2 1-2.6-2.6 1-2.1-.9-2.1-1.6-.6V10l2-.6.9-2-1-2.1 2.5-2.4 2.2 1L10 3z M15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0',
  refresh:'M21 4v6h-6 M3 20v-6h6 M20 9A8.5 8.5 0 0 0 4 8 M4 15a8.5 8.5 0 0 0 16 1',
  logout:'M10 3H5q-2 0-2 2v14q0 2 2 2h5 M9 12h12m-5-5 5 5-5 5',
  plus:'M12 5v14 M5 12h14', close:'M6 6l12 12M6 18 18 6',
  search:'M17.5 10.5a7 7 0 1 1-14 0 7 7 0 0 1 14 0 M15.5 15.5 21 21',
  upload:'M4 15v4q0 2 2 2h12q2 0 2-2v-4 M7 8l5-5 5 5 M12 3v12',
  download:'M4 15v4q0 2 2 2h12q2 0 2-2v-4 M7 10l5 5 5-5 M12 3v12',
  check:'m4 12 5 5L20 6', circle:'M22 12A10 10 0 1 1 2 12a10 10 0 1 1 20 0 M7.5 12l3 3 6-6',
  info:'M22 12A10 10 0 1 1 2 12a10 10 0 1 1 20 0 M12 11v6 M12 7v.1',
  trash:'M3 6h18M10 10v7m4-7v7M5 6l1 14q0 1 1 1h10q1 0 1-1l1-14 M9 6V3h6v3',
  copy:'M9 9h12v12H9z M15 6V3H3v12h3',
  edit:'m4 16-1 5 5-1L21 7l-4-4z M14 6l4 4',
  tag:'M3 4h9l10 10-8 8L3 11z M8 8.5h.2',
  layers:'m2 8 10-5 10 5-10 5z M2 12l10 5 10-5 M2 16l10 5 10-5',
  sort:'M4 6h11M4 11h8M4 16h5 M18 5v14m-3-3 3 3 3-3',
  file:'M5 3h9l5 5v13H5z M14 3v6h5 M9 13h6m-6 4h4',
  code:'m7 7-5 5 5 5 M17 7l5 5-5 5 M14 4l-4 16',
  globe:'M22 12A10 10 0 1 1 2 12a10 10 0 1 1 20 0 M2 12h20M12 2C6 8 6 16 12 22 18 16 18 8 12 2',
  box:'m12 2 9 5v10l-9 5-9-5V7z M3 7l9 5 9-5M12 12v10 M7.5 4.5l9 5',
  cpu:'M5 5h14v14H5z M9 9h6v6H9z M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3',
  key:'M14 15a6 6 0 1 0-5-5l-7 7v5h5v-3h3v-3l1.5-1.5z M16 8h.1',
  shield:'M12 2 4 5v7c0 6 8 10 8 10s8-4 8-10V5z M8 12l3 3 5-6',
  hash:'M10 3 6 21M18 3l-4 18M3 9h18M2 15h18',
  arrowout:'M6 18 18 6m-9 0h9v9',
  book:'M12 6Q8 3 2 4v15q6-1 10 2 4-3 10-2V4Q16 3 12 6v15'
};
function icon(name, size=18, fill=false) {
  return `<svg class="ico" aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="${fill ? "currentColor" : "none"}"><path d="${paths[name] || paths.file}"/></svg>`;
}
const iconBtn = (name, label, fields="", extra="") =>
  `<button type="button" class="icon-btn ${extra}" title="${esc(label)}" aria-label="${esc(label)}" ${fields}>${icon(name)}</button>`;
const page = $("#page"), modal = $("#modal"), confirmBox = $("#confirm"), toast = $("#toast");
const S = {user:null, stats:null, view:"library", q:"", tag:"", category:"", mine:false, sort:"",
           offset:0, docs:[], selected:-1, seq:0, generation:0, editing:false};
const views = {
  library:["全部知识","library"], favorites:["我的收藏","star"], review:["待审核","review"],
  bridge:["Harness 接入","plug"], transfer:["导入导出","transfer"], team:["团队管理","users"]
};
const browseViews = ["library","favorites","review"];
const canBrowse = () => browseViews.includes(S.view);
const mobile = () => matchMedia("(max-width: 820px)").matches;
const dt = (ts, time=false) => {
  const date = new Date(ts*1000);
  const part = n => String(n).padStart(2,"0");
  return `${date.getFullYear()}-${part(date.getMonth()+1)}-${part(date.getDate())}` +
    (time ? ` ${part(date.getHours())}:${part(date.getMinutes())}` : "");
};
const ago = ts => {
  const mins = Math.floor((Date.now()/1000 - ts) / 60);
  if (mins < -1) return dt(ts);
  if (mins < 1) return "刚刚";
  if (mins < 60) return mins+" 分钟前";
  if (mins < 1440) return Math.floor(mins/60)+" 小时前";
  if (mins < 10080) return Math.floor(mins/1440)+" 天前";
  return dt(ts);
};
function connected(value) {
  const element = $("#connection");
  element.classList.toggle("offline", !value);
  element.innerHTML = "<i></i>" + (value ? "已连接" : "连接中断");
}
async function api(path, data=undefined, method=data === undefined ? "GET" : "POST") {
  const opts = {method, headers:{"X-KD":"1"}, cache:"no-store"};
  if (data !== undefined) {
    opts.body = JSON.stringify(data);
    opts.headers["Content-Type"] = "application/json";
  }
  let res;
  try { res = await fetch("/api/"+path, opts); }
  catch (_) { connected(false); throw Error("无法连接本地服务，请检查地址和运行状态。"); }
  connected(true);
  if (res.status === 401 && path !== "login" && S.user) showLogin("登录已失效，请重新登录。");
  const value = await res.json().catch(() => null);
  if (!res.ok || !value) throw Error(value?.error || "请求失败，HTTP "+res.status);
  return value;
}

let toastTimer;
function notify(text, error=false) {
  clearTimeout(toastTimer);
  (confirmBox.open ? confirmBox : modal.open ? modal : document.body).append(toast);
  toast.innerHTML = icon(error ? "info" : "circle") + "<span>"+esc(text)+"</span>";
  toast.className = error ? "negative" : "";
  toast.hidden = false;
  toastTimer = setTimeout(() => { toast.hidden = true; }, error ? 5500 : 3000);
}
function errorBox(node, message="") {
  node.textContent = message;
  node.hidden = !message;
}
async function busy(button, job, error=null) {
  if (button?.disabled) return;
  if (button) { button.disabled = true; button.setAttribute("aria-busy","true"); }
  try { await job(); }
  catch (e) { if (error) errorBox(error, e.message); else notify(e.message, true); }
  finally { if (button) { button.disabled = false; button.removeAttribute("aria-busy"); } }
}
async function copyText(value) {
  try {
    if (!navigator.clipboard) throw Error();
    await navigator.clipboard.writeText(value);
  } catch (_) {
    const tmp = document.createElement("textarea");
    tmp.className = "copy-helper";
    tmp.value = value;
    (modal.open ? modal : document.body).append(tmp);
    tmp.select();
    const ok = document.execCommand("copy");
    tmp.remove();
    if (!ok) { notify("请选择内容后手动复制。", true); return; }
  }
  notify("已复制到剪贴板");
}
function header(title, description, actions="") {
  return `<div class="heading"><div><h1>${title}</h1>${description ? "<p>"+esc(description)+"</p>" : ""}</div><div class="actions">${actions}</div></div>`;
}
function modalHead(title, extra="") {
  return `<div class="modal-head"><h2 id="modal-title">${title}</h2><div class="actions">${extra}${iconBtn("close","关闭","data-close")}</div></div>`;
}
function openModal(content, type="small") {
  if (toast.parentNode === modal) document.body.append(toast);
  S.editing = type === "editor";
  modal.className = type;
  modal.innerHTML = content;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
  const focus = $("[autofocus]", modal) || $(".modal-head button[data-close]", modal);
  if (focus) focus.focus({preventScroll:true});
}
function closeModal() {
  S.editing = false;
  if (toast.parentNode === modal) document.body.append(toast);
  modal.close();
  modal.replaceChildren();
}
function ask(title, desc, action="确认", danger=false) {
  if (confirmBox.open) return Promise.resolve(false);
  confirmBox.innerHTML = `<form method="dialog" class="pad">
    <h2 id="confirm-title">${esc(title)}</h2><p class="muted spaced">${esc(desc)}</p>
    <div class="actions end"><button value="no" class="btn" autofocus>取消</button>
    <button class="btn ${danger?"danger":"primary"}" value="yes">${esc(action)}</button></div></form>`;
  confirmBox.returnValue = "no";
  confirmBox.showModal();
  return new Promise(resolve => confirmBox.addEventListener("close", () =>
    resolve(confirmBox.returnValue === "yes"), {once:true}));
}
async function dismiss() {
  if (!S.editing || !$("#editor")?.dataset.dirty ||
      await ask("放弃修改？","尚未保存的内容将丢失。","放弃",true)) closeModal();
}
function showLogin(message="") {
  S.user = S.stats = null;
  S.seq++; S.generation++;
  S.docs = [];
  if (confirmBox.open) confirmBox.close();
  closeModal();
  page.replaceChildren();
  $("#navigation").replaceChildren();
  $("#account").replaceChildren();
  $("#workspace").hidden = true;
  $("#login").hidden = false;
  $("#login-password").value = "";
  setPeek(false);
  errorBox($("#login-error"), message);
  document.title = "登录 · 栈笺 CTF-KD";
  $("#login-name").focus();
}
function setPeek(enabled) {
  $("#login-password").type = enabled ? "text" : "password";
  const button = $("#peek");
  button.innerHTML = icon(enabled ? "hide" : "eye");
  button.title = enabled ? "隐藏密码" : "显示密码";
  button.setAttribute("aria-label",button.title);
}
async function enter(user) {
  S.user = user;
  $("#login-form").reset();
  $("#login").hidden = true;
  $("#workspace").hidden = false;
  document.body.classList.remove("nav-open");
  $("#account").innerHTML = `<span class="avatar">${esc(Array.from(user.name)[0].toUpperCase())}</span>
    <span><b>${esc(user.name)}</b><small>${user.admin?"管理员":"队员"}</small></span>${icon("gear",17)}`;
  try { await refreshStats(); await go(location.hash.slice(1) || "library"); }
  catch(e) { if (S.user) { drawNav(); failPage(e); } }
}
function failPage(e) {
  page.innerHTML = `<div class="surface empty">${icon("info",34)}<h2>${esc(e.message)}</h2><button class="btn" id="retry">重新加载</button></div>`;
  $("#retry").onclick = () => location.reload();
}
async function refreshStats() {
  const result = await api("stats");
  if (!S.user) return;
  S.stats = result;
  drawNav();
}
function drawNav() {
  if (!S.user) return;
  const d = S.stats || {};
  const line = (id, n) => `<button class="nav-link ${id===S.view?"active":""}" data-view="${id}"
    ${id===S.view?'aria-current="page"':""}>${icon(views[id][1],19)}${views[id][0]}
    ${n == null?"":`<span class="nav-count ${id==="review" && n?"attention":""}">${n}</span>`}</button>`;
  const tags = (d.tags || []).slice(0,8);
  $("#navigation").innerHTML = `<div class="nav-group"><h3>知识管理</h3>
    ${line("library",d.total)}${line("favorites",d.starred)}${line("review",d.pending)}</div>
    <div class="nav-group"><h3>协作工具</h3>${line("bridge")}${line("transfer")}${S.user.admin?line("team"):""}</div>
    ${tags.length ? `<div class="nav-group tag-block"><h3>常用标签</h3><div class="side-tags">
      ${tags.map(([tag,n]) => `<button data-side-tag="${esc(tag)}" title="${esc(tag)} · ${n} 条" class="${tag===S.tag&&canBrowse()?"active":""}"># ${esc(tag)}</button>`).join("")}
      </div></div>` : ""}`;
}
async function go(id, preset={}) {
  if (!S.user) return;
  if (!Object.hasOwn(views,id) || (id === "team" && !S.user.admin)) id = "library";
  if (modal.open) closeModal();
  S.seq++;
  const generation = ++S.generation;
  Object.assign(S, {view:id,q:"",tag:"",category:"",mine:false,sort:"",offset:0,docs:[],selected:-1}, preset);
  history.replaceState(null, "", "#"+id);
  document.body.classList.remove("nav-open");
  document.title = views[id][0]+" · 栈笺 CTF-KD";
  $("#crumb").textContent = views[id][0];
  drawNav();
  window.scrollTo(0,0);
  try {
    if (!S.stats) await refreshStats();
    if (generation !== S.generation) return;
    if (canBrowse()) return await browse();
    if (id === "bridge") return await bridgePage();
    if (id === "transfer") return transferPage();
    if (id === "team") return await teamPage();
  } catch(e) { if (generation === S.generation && S.user) failPage(e); }
}
function shortcuts() {
  const rows = [["聚焦搜索框","Ctrl / ⌘ + K"], ["快速搜索","/"], ["移动选择","↑  ↓"],
    ["打开选中知识","Enter"],["新建知识","N"],["保存正在编辑的知识","Ctrl / ⌘ + Enter"],["关闭弹窗或清空搜索","Esc"]];
  openModal(modalHead("键盘快捷键") + `<div class="pad key-list">${rows.map(([s,k]) =>
    `<div>${s}<kbd>${k}</kbd></div>`).join("")}</div>`);
}
function account() {
  openModal(modalHead("账号设置") + `<form class="pad form-grid" id="password-form">
    <div class="account-line"><span class="avatar">${esc(Array.from(S.user.name)[0].toUpperCase())}</span>
    <strong>${esc(S.user.name)}</strong><span class="muted">${S.user.admin?"管理员":"队员"}</span>
    <button type="button" class="btn slim plain danger-text" id="logout">${icon("logout",16)}退出登录</button></div>
    <label>当前密码<input type="password" name="old" autocomplete="current-password" required maxlength="256"></label>
    <label>新密码<input type="password" name="password" required minlength="12" maxlength="256" autocomplete="new-password" placeholder="至少 12 位，包含 6 种不同字符"></label>
    <label>确认新密码<input type="password" name="repeat" required minlength="12" maxlength="256" autocomplete="new-password"></label>
    <div class="hint">修改密码将注销本账号的所有会话，并撤销全部接入凭据。</div>
    <p class="form-error" hidden></p><button class="btn primary" type="submit">修改密码</button></form>`);
  $("#logout").onclick = e => busy(e.currentTarget, async () => {
    await api("logout",{}); showLogin(); history.replaceState(null,"",location.pathname);
  });
  $("#password-form").onsubmit = e => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target));
    busy(e.submitter,async () => {
      if (data.password !== data.repeat) throw Error("两次输入的新密码不一致。");
      await api("password",{old:data.old,password:data.password});
      showLogin(); notify("密码已更新，请重新登录");
    },$(".form-error",e.target));
  };
}
function keyHandler(e) {
  if (!S.user || e.isComposing || confirmBox.open) return;
  if (modal.open) {
    if (S.editing && (e.ctrlKey || e.metaKey) && e.key==="Enter") {
      e.preventDefault();
      $("#save-note")?.click();
    }
    return;
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase()==="k") {
    e.preventDefault();
    if (!canBrowse()) go("library");
    $("#query")?.focus(); $("#query")?.select(); return;
  }
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key==="Escape") document.body.classList.remove("nav-open");
  const typing = ["INPUT","TEXTAREA","SELECT"].includes(e.target.tagName);
  if (typing && e.target.id!=="query") return;
  if (!typing && e.key==="/") {
    e.preventDefault();
    if (!canBrowse()) go("library");
    $("#query")?.focus();return;
  }
  if (!canBrowse()) return;
  if (!typing && e.key.toLowerCase()==="n") { e.preventDefault();editNote();return; }
  if (e.key==="Escape" && $("#query")) {
    if (S.q) { e.preventDefault();$("#query").value=""; $("#query").dispatchEvent(new Event("input")); }
    else $("#query").blur();
  }
  if (["ArrowDown","ArrowUp"].includes(e.key) && S.docs.length) {
    e.preventDefault();
    S.selected = Math.min(S.docs.length-1, Math.max(0,S.selected+(e.key==="ArrowDown"?1:-1)));
    $$(".entry").forEach((node,i)=>node.classList.toggle("chosen", i===S.selected));
    $(".chosen")?.scrollIntoView({block:"nearest"});return;
  }
  if (e.key==="Enter" && !e.target.closest("button,a") && S.docs.length) {
    e.preventDefault();
    const doc = S.docs[Math.max(0,S.selected)];
    viewNote(doc.id,doc.stage);
  }
}

document.addEventListener("DOMContentLoaded", async () => {
  $$("[data-icon]").forEach(node=>node.innerHTML = icon(node.dataset.icon));
  $("#peek").onclick = () => setPeek($("#login-password").type==="password");
  $("#login-form").onsubmit = event => {
    event.preventDefault();
    errorBox($("#login-error"));
    const fields = Object.fromEntries(new FormData(event.target));
    busy(event.submitter, async () => enter(await api("login",fields)), $("#login-error"));
  };
  $("#nav-toggle").onclick = () => document.body.classList.toggle(mobile()?"nav-open":"collapsed");
  $("#shade").onclick = () => document.body.classList.remove("nav-open");
  $("#navigation").onclick = e => {
    const item = e.target.closest("button");
    if (!item) return;
    if (item.dataset.view) go(item.dataset.view);
    else if (item.dataset.sideTag) go("library",{tag:S.tag===item.dataset.sideTag?"":item.dataset.sideTag});
  };
  $("#account").onclick = account;
  $("#shortcuts").onclick = shortcuts;
  modal.addEventListener("cancel",e=>{e.preventDefault();dismiss();});
  modal.addEventListener("click",e=>{
    if (e.target.closest("[data-close]")) dismiss();
    else if (e.target===modal) {
      const r=modal.getBoundingClientRect();
      if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom) dismiss();
    }
  });
  document.addEventListener("keydown",keyHandler);
  window.addEventListener("beforeunload", e => {
    if(S.editing && $("#editor")?.dataset.dirty) { e.preventDefault();e.returnValue=""; }
  });
  window.addEventListener("hashchange", () => {
    if (S.user && !modal.open) go(location.hash.slice(1));
  });
  try { await enter(await api("me")); }
  catch(e) { showLogin(e.message === "请先登录。" ? "" : e.message); }
});
