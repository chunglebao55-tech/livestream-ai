"use strict";
// ---------- thanh bên theo nhóm: đưa từng thẻ về trang của nó ----------
(function arrangePages() {
  const byH2 = (p) => [...document.querySelectorAll(".card")].find((c) => ((c.querySelector("h2") || {}).textContent || "").trim().startsWith(p));
  const plan = {
    policy: ["#cardPolicy"],
    license: [() => byH2("Giấy phép")],
  };
  for (const [pg, items] of Object.entries(plan)) {
    const sec = document.getElementById("page-" + pg);
    for (const it of items) {
      const el = typeof it === "function" ? it() : document.querySelector(it);
      if (el && sec) sec.appendChild(el);
    }
  }
})();

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];  // mảng thật (dùng được filter/map)
let settings = {};
let api = null;

// ---------- helpers ----------
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), 2200);
}
function fmt(n) { return Number(n || 0).toLocaleString("vi-VN"); }
function now() { return new Date().toLocaleTimeString("vi-VN", { hour12: false }); }

function pushFeed(el, html, cls) {
  const empty = el.querySelector(".empty");
  if (empty) empty.remove();
  const stick = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  const div = document.createElement("div");
  div.className = "msg " + (cls || "");
  div.innerHTML = html;
  el.appendChild(div);
  while (el.children.length > 300) el.firstChild.remove();
  if (stick) el.scrollTop = el.scrollHeight;
}
function log(message, level = "info", time = now()) {
  for (const el of [document.getElementById("log"), document.getElementById("log2")]) {
    if (!el) continue;
    const d = document.createElement("div");
    d.className = level;
    d.textContent = `[${time}] ${message}`;
    const stick = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    el.appendChild(d);
    while (el.children.length > 200) el.firstChild.remove();
    if (stick || el.id === "log") el.scrollTop = el.scrollHeight;
  }
}

// ---------- navigation ----------
// thanh bên gọn: mỗi mục chính gom vài trang, các trang con thành tab ở đầu trang
const NAV_GROUP = { script: ["script", "program"], voice: ["voice", "avatar"], live: ["live", "sources"],
  history: ["history", "customers"], settings: ["settings", "ai", "policy", "license"] };
const NAV_PARENT = {};
Object.entries(NAV_GROUP).forEach(([k, v]) => v.forEach((p) => (NAV_PARENT[p] = k)));
function goPage(name) {
  const parent = NAV_PARENT[name] || name;
  $$(".nav-item").forEach((x) => x.classList.toggle("active", x.dataset.page === parent));
  $$(".page").forEach((p) => p.classList.toggle("active", p.id === "page-" + name));
  $$(".subnav-btn").forEach((b) => b.classList.toggle("on", b.dataset.subGo === name));
  tpPlace();
}
(function buildSubnav() {
  const navBtn = (p) => $(`.nav-item[data-page="${p}"]`);
  Object.values(NAV_GROUP).forEach((pages) => {
    const html = pages.map((p) => {
      const b = navBtn(p);
      const label = (b && (b.dataset.sub || b.querySelector(".nav-txt").textContent)) || p;
      const ico = (b && b.querySelector(".ico").textContent) || "";
      return `<button class="subnav-btn" type="button" data-sub-go="${p}">${ico} ${esc(label)}<span class="nav-dot" data-dot-mirror="${p}"></span></button>`;
    }).join("");
    pages.forEach((p) => {
      const pg = $("#page-" + p);
      if (!pg) return;
      const bar = document.createElement("div");
      bar.className = "subnav";
      bar.innerHTML = html;
      pg.insertBefore(bar, pg.firstChild);
    });
  });
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-sub-go]");
    if (b) { const n = navBtn(b.dataset.subGo); if (n) n.click(); }
  });
})();
function navDotsMerge() {  // chấm của trang con hiện ở tab con, mục chính lấy chấm xấu nhất trong nhóm
  const rank = { bad: 4, warn: 3, run: 2, ok: 1 };
  const stOf = (p) => { const d = $(`.nav-item[data-page="${p}"] .nav-dot`); return d ? (d.className.split(" ")[1] || "") : ""; };
  $$("[data-dot-mirror]").forEach((d) => { const v = stOf(d.dataset.dotMirror); d.className = "nav-dot" + (v ? " " + v : ""); });
  Object.entries(NAV_GROUP).forEach(([k, pages]) => {
    const dot = $(`.nav-item[data-page="${k}"] .nav-dot`);
    if (!dot) return;
    const worst = pages.map(stOf).filter(Boolean).sort((a, b) => (rank[b] || 0) - (rank[a] || 0))[0] || "";
    dot.className = "nav-dot" + (worst ? " " + worst : "");
  });
}
// ---------- dải trạng thái đầu trang (hiện ở mọi trang) ----------
function tpPlace() {
  return;  // dải trạng thái nằm cố định ở thanh bên
  const head = $(".page.active .page-head"), box = $("#topPills");
  if (!head || !box) return;
  const save = head.querySelector(".save-btn");
  if (box.parentElement !== head || box.nextElementSibling !== save) head.insertBefore(box, save || null);
}
const TP = { lic: null, items: {} };
const PLAT_FULL = { tiktok: "TikTok Shop", shopee: "Shopee", facebook: "Facebook" };
function tpVoiceName() {
  const o = ($("#voiceSelect") || {}).selectedOptions;
  const t = o && o[0] ? o[0].textContent : "";
  return t.replace(/[\u{1F300}-\u{1FAFF}\u2600-\u27BF\uFE0F]/gu, "").replace(/\(.*?\)/g, "").split(" — ")[0].trim();
}
function tpRender() {
  const set = (id, cls, txt) => { const el = $("#" + id); if (!el) return; el.className = "tpill " + cls; const b = el.querySelector("b"); if (b) b.textContent = txt; else el.textContent = txt; };
  set("tpPlat", "t-plat", `Sàn: ${PLAT_FULL[(settings && settings.live_platform) || "tiktok"] || "—"}`);
  const L = TP.lic;
  if (L) set("tpLic", L.state === "locked" ? "t-bad" : (!L.forever && L.days_left <= 7) ? "t-warn" : "t-plain",
    L.state === "locked" ? "Giấy phép: chưa kích hoạt" : L.state === "trial" ? `Dùng thử: còn ${L.days_left} ngày` : L.forever ? "Giấy phép: vĩnh viễn" : `Giấy phép: còn ${L.days_left} ngày`);
  const av = TP.items.avatar, vn = tpVoiceName();
  const real = settings && settings.avatar_real_enabled;
  const avTxt = !real ? "Người dẫn 2D" : !av ? "Người dẫn: —" : av.state === "ok" ? "Người dẫn: sẵn sàng" : av.state === "run" ? "Người dẫn: đang mở" : av.state === "warn" ? "Người dẫn: thiếu camera ảo" : "Người dẫn: chưa mở";
  const avCls = !real ? "t-ok" : !av ? "t-plain" : av.state === "ok" ? "t-ok" : av.state === "run" || av.state === "warn" ? "t-warn" : "t-bad";
  set("tpAvatar", avCls, avTxt + (vn ? ` · giọng ${vn}` : ""));
  set("tpBot", autoOn ? "t-ok" : "t-off", autoOn ? "Bot: đang chạy" : "Bot: đang tắt");
}
$$(".nav-item").forEach((b) => b.addEventListener("click", () => goPage(b.dataset.page)));
function goTarget(t) {
  const [pg, id] = String(t).split("#");
  const el = id && document.getElementById(id);
  const home = el && el.closest(".page");  // thẻ đã chuyển sang trang khác -> mở đúng trang chứa nó
  goPage(home ? home.id.replace("page-", "") : pg);
  const tab = el && el.closest("[data-ptab]");
  if (tab && !tab.classList.contains("on")) ptabGo(tab.dataset.ptab);
  if (el) {
    el.scrollIntoView({ behavior: "smooth", block: "start" });
    el.classList.add("flash");
    setTimeout(() => el.classList.remove("flash"), 1700);
  }
}
document.addEventListener("click", (e) => { const g = e.target.closest("[data-goto]"); if (g) goTarget(g.dataset.goto); });
function ptabGo(name) {  // chỉ đổi tab trong trang chứa tab đó (mỗi trang giữ tab riêng)
  const tab = $(`[data-ptab="${name}"]`);
  const root = (tab && tab.closest(".page")) || document;
  root.querySelectorAll("[data-ptab]").forEach((x) => x.classList.toggle("on", x.dataset.ptab === name));
  root.querySelectorAll("[data-ptab-go]").forEach((x) => x.classList.toggle("on", x.dataset.ptabGo === name));
}
document.addEventListener("click", (e) => { const b = e.target.closest("[data-ptab-go]"); if (b) ptabGo(b.dataset.ptabGo); });

// ---------- nguồn bình luận ----------
const PLAT_LABEL = { tiktok: "TikTok", facebook: "FB", shopee: "Shopee", youtube: "YouTube", lazada: "Lazada", web: "Web", test: "Thử" };
function setSource(d) {
  const chip = $(`.chip[data-src="${d.platform}"]`);
  if (chip) chip.className = "chip " + d.state;
  const dot = $(`[data-src-dot="${d.platform}"]`);
  if (dot) dot.className = "dot-status " + d.state;
}
$("#fbConnect").addEventListener("click", async () => {
  const r = await api.connect_facebook($("#fbToken").value, $("#fbLive").value);
  if (!r.ok) toast(r.error);
});
$("#fbDisconnect").addEventListener("click", () => api.disconnect_facebook());

async function refreshTabs(selectUrlPart) {
  const r = await api.web_tabs();
  const sel = $("#webTab");
  const prev = sel.value;
  sel.innerHTML = r.tabs.length
    ? r.tabs.map((t) => `<option value="${esc(t.id)}">${esc(t.title)} — ${esc(t.url.slice(0, 60))}</option>`).join("")
    : `<option value="">(chưa có tab: bấm Mở trình duyệt)</option>`;
  const match = r.tabs.find((t) => t.id === prev) || r.tabs.find((t) => selectUrlPart && t.url.includes(selectUrlPart));
  if (match) sel.value = match.id;
  if (!r.ok && r.error) toast(r.error);
}
function renderTaught() {
  const hosts = Object.keys(settings.web_selectors || {});
  $("#webTaught").innerHTML = hosts.length
    ? "Đã dạy: " + hosts.map((h) => `<b>${esc(h)}</b> <a href="#" data-forget="${esc(h)}" title="Quên, dạy lại">✕</a>`).join(", ")
    : "Chưa dạy trang nào.";
}
$("#webTaught").addEventListener("click", async (e) => {
  const f = e.target.closest("[data-forget]");
  if (!f) return;
  e.preventDefault();
  settings = await api.web_forget(f.dataset.forget);
  renderTaught();
});
$("#webOpen").addEventListener("click", async () => {
  const b = $("#webOpen");
  b.disabled = true;
  const r = await api.web_open($("#webUrl").value);
  b.disabled = false;
  if (!r.ok) { toast(r.error); return; }
  toast("Đã mở trình duyệt. Đăng nhập và mở trang live, rồi chọn tab.");
  setTimeout(() => refreshTabs($("#webUrl").value.replace(/^https?:\/\//, "").split("/")[0]), 1500);
});
$("#webRefresh").addEventListener("click", () => refreshTabs());
$("#webTeach").addEventListener("click", async () => {
  const tab = $("#webTab").value;
  if (!tab) { toast("Chọn tab trước"); return; }
  const b = $("#webTeach");
  b.disabled = true;
  b.textContent = "Đang chờ bạn bấm trên trình duyệt...";
  const r = await api.web_teach(tab);
  b.disabled = false;
  b.textContent = "🎯 Dạy app nhận bình luận";
  if (!r.ok) { toast(r.error); return; }
  settings = r.settings;
  renderTaught();
  const c = r.cfg;
  log(`Đã học trang ${c.host}: thấy ${c.count} bình luận. Mẫu: "${c.sample.name}: ${c.sample.text}"`, "success");
  toast(`Đã học! Thấy ${c.count} bình luận. Mẫu: ${c.sample.name}: ${c.sample.text}`);
});
$("#webStart").addEventListener("click", async () => {
  const r = await api.web_start($("#webTab").value);
  if (!r.ok) toast(r.error);
});
$("#webStop").addEventListener("click", () => api.web_stop());

// ---------- âm thanh (phát bằng Python, chọn được thiết bị) ----------
$("#btnSkip").addEventListener("click", () => api.skip_speech());
$("#sfxStop").addEventListener("click", () => api.stop_sfx());

let sfxList = [];
function renderSfx(list) {
  sfxList = list || sfxList;
  $("#soundboard").innerHTML = sfxList
    .map((s) => `<button class="btn" data-sfx="${esc(s.id)}">${esc(s.label)}</button>`).join("");
  const opts = `<option value="">(không phát)</option>` +
    sfxList.map((s) => `<option value="${esc(s.id)}">${esc(s.label)}</option>`).join("");
  $$(".sfx-select").forEach((sel) => { const v = sel.value || settings[sel.dataset.key]; sel.innerHTML = opts; sel.value = v ?? ""; });
  const custom = sfxList.filter((s) => s.custom);
  $("#sfxList").innerHTML = custom.length
    ? custom.map((s) => `<span class="sfx-chip">${esc(s.label)}<button data-play="${esc(s.id)}" title="Nghe">▶</button><button data-del="${esc(s.id)}" title="Xóa">✕</button></span>`).join("")
    : `<span class="hint">Chưa có. Thêm file .mp3/.wav của bạn để dùng trong bảng hiệu ứng.</span>`;
}
$("#soundboard").addEventListener("click", (e) => { const b = e.target.closest("[data-sfx]"); if (b) api.play_sfx(b.dataset.sfx); });
$("#sfxList").addEventListener("click", async (e) => {
  const p = e.target.closest("[data-play]"); if (p) api.play_sfx(p.dataset.play);
  const d = e.target.closest("[data-del]"); if (d) renderSfx(await api.remove_sfx(d.dataset.del));
});
$("#addSfx").addEventListener("click", async () => {
  const r = await api.add_sfx();
  renderSfx(r.sfx);
  if (!r.ok) toast(r.error); else if (r.added.length) toast(`Đã thêm ${r.added.length} âm thanh`);
});

function renderDevices(devices, cable) {
  const keep = {};
  $$(".dev-select").forEach((sel) => (keep[sel.dataset.key] = sel.value || settings[sel.dataset.key] || ""));
  const opts = (first) => `<option value="">${first}</option>` + devices.map((d) => `<option value="${esc(d)}">${esc(d)}</option>`).join("");
  $("[data-key=output_main]").innerHTML = opts("Mặc định của Windows");
  $("[data-key=output_monitor]").innerHTML = opts("(không phát thêm)");
  $$(".dev-select").forEach((sel) => (sel.value = keep[sel.dataset.key]));
  const st = $("#cableStatus");
  st.className = "cable-status " + (cable ? "ok" : "missing");
  st.textContent = cable
    ? `✓ Đã có cáp âm thanh ảo: ${cable}` + (settings.output_main === cable ? " (đang dùng để phát vào live)" : "")
    : "Chưa có VB-Cable: giọng AI chỉ phát ra loa. Xem hướng dẫn bên dưới để đưa tiếng vào live.";
}
$("#refreshDevices").addEventListener("click", async () => { const r = await api.audio_devices(); renderDevices(r.devices, r.cable); toast("Đã làm mới"); });
$("#useCable").addEventListener("click", async () => {
  const r = await api.use_cable();
  if (!r.ok) { toast(r.error); return; }
  settings = r.settings;
  $("[data-key=output_main]").value = settings.output_main;
  const d = await api.audio_devices();
  renderDevices(d.devices, d.cable);
  toast("Giọng AI sẽ phát vào VB-Cable. Chọn loa của bạn ở ô bên cạnh để cùng nghe.");
});

// ---------- backend events ----------
const STAT_IDS = { viewers: "stViewers", comments: "stComments", replies: "stReplies", likes: "stLikes", gifts: "stGifts", follows: "stFollows", orders: "stOrders", pins: "stPins" };
const EVENT_ICON = { gift: "🎁", follow: "➕", order: "🛒" };
function renderStats(s) { for (const [k, id] of Object.entries(STAT_IDS)) $("#" + id).textContent = fmt(s[k]); }

function setStatus(state, username) {
  const pill = $("#statusPill");
  pill.className = "status-pill " + state;
  $("#statusText").textContent = state === "connected" ? `Đang live ${username || ""}` : state === "connecting" ? "Đang kết nối..." : "Chưa kết nối";
  const on = state !== "disconnected";
  $("#btnConnect").classList.toggle("hidden", on);
  $("#btnDisconnect").classList.toggle("hidden", !on);
  $("#username").disabled = on;
}

window.onBackend = ({ type, data }) => {
  switch (type) {
    case "log": log(data.message, data.level, data.time); break;
    case "status": setStatus(data.state, data.username); break;
    case "stats": renderStats(data); break;
    case "queue": $("#qSize").textContent = data.size; break;
    case "comment":
      pushFeed($("#commentFeed"), `<span class="t">${esc(data.time)}</span><span class="plat ${esc(data.platform)}">${esc(PLAT_LABEL[data.platform] || data.platform)}</span>${data.tag === "bom" ? '<span class="badge-bom" title="Khách từng bom hàng">bom</span>' : data.tag === "vip" ? '<span class="badge-vip">VIP</span>' : ""}${data.regular ? `<span class="badge-regular"${data.bought ? ` title="Đã chốt ${data.bought} đơn ở các buổi trước"` : ""}>${data.bought ? "đã mua" : "quen"}</span>` : ""}<span class="who">${esc(data.name)}</span>${esc(data.text)}`);
      break;
    case "source": setSource(data); rdSoon(); break;
    case "event":
      pushFeed($("#commentFeed"), `<span class="t">${now()}</span><span class="who">${EVENT_ICON[data.type] || "•"} ${esc(data.name)}</span>${esc(data.text)}`, data.type);
      break;
    case "reply": {
      if (data.kind === "script") {
        pushFeed($("#replyFeed"), `<span class="t">${esc(data.time)}</span><span class="tag">📢 kịch bản</span>${esc(data.text)}`, "script");
        break;
      }
      const q = data.question ? `<div class="q">↪ ${esc(data.name)}: ${esc(data.question)}</div>` : "";
      pushFeed($("#replyFeed"), `<span class="t">${esc(data.time)}</span>${q}${esc(data.text)}`, "reply");
      if (data.kind !== "script" && data.question) cmPush(data);
      break;
    }
    case "speaking": $("#speaking").classList.toggle("hidden", !data.on); break;
    case "auto": setAuto(data.on); rdSoon(); break;
    case "pipe": renderPipe(data); break;
    case "pinned": setPinned(data); break;
    case "giveaway": onGiveaway(data); break;
    case "engage": egRender(data); break;
    case "stock": onStock(data); break;
    case "alert": onAlert(data); break;
    case "update_progress": onUpdateProgress(data); break;
    case "update_error":
      $("#btnUpdate").disabled = false;
      $("#btnUpdate").textContent = "Thử lại";
      $("#ubProgress").classList.add("hidden");
      $("#ubStatus").textContent = "";
      log(data.message, "error");
      toast(data.message);
      break;
  }
};

// ---------- cập nhật ----------
async function checkUpdate(manual) {
  const r = await api.check_update();
  if (r.available) {
    $("#ubVersion").textContent = "v" + r.latest;
    $("#ubNotes").textContent = r.notes || "";
    $("#updateBanner").classList.remove("hidden");
    $("#updateMsg").textContent = `Có bản mới v${r.latest}.`;
  } else if (r.error) {
    $("#updateMsg").textContent = r.error;
    if (manual) toast(r.error);
  } else {
    $("#updateMsg").textContent = "Bạn đang dùng bản mới nhất.";
    if (manual) toast("Bạn đang dùng bản mới nhất");
  }
}
function onUpdateProgress(d) {
  if (d.stage === "install") {
    $("#ubStatus").textContent = "Đang cài, app sẽ tự mở lại...";
    $("#ubBar").style.width = "100%";
    return;
  }
  $("#ubProgress").classList.remove("hidden");
  const pct = d.total ? Math.round((d.done / d.total) * 100) : 0;
  $("#ubBar").style.width = pct + "%";
  $("#ubStatus").textContent = d.total ? pct + "%" : (d.done / 1048576).toFixed(1) + " MB";
}
$("#btnUpdate").addEventListener("click", async () => {
  const b = $("#btnUpdate");
  b.disabled = true;
  b.textContent = "Đang tải...";
  const r = await api.start_update();
  if (!r.ok) { b.disabled = false; b.textContent = "Cập nhật ngay"; toast(r.error); }
});
$("#btnUpdateLater").addEventListener("click", () => $("#updateBanner").classList.add("hidden"));
$("#btnCheckUpdate").addEventListener("click", () => checkUpdate(true));

// ---------- live tự động + ghim ----------
let autoOn = false;
let pinState = null;
let pinDeadline = 0;
function setAuto(on) {
  autoOn = on;
  tpRender();
  suRender();
  const b = $("#btnAuto");
  b.classList.toggle("on", on);
  b.textContent = on ? "■ Dừng live tự động" : "▶ Bật live tự động";
  $("#autobar").classList.toggle("running", on);
  renderPinTimer();
}
// ---------- flash sale ----------
let flashState = null;  // {name, price, old, until}
function flashRender() {
  const bar = $("#flashBar");
  if (!flashState || !(flashState.until * 1000 > Date.now())) { bar.classList.add("hidden"); $("#flashOpen").classList.remove("on"); return; }
  bar.classList.remove("hidden");
  $("#flashOpen").classList.add("on");
  $("#fbName").textContent = flashState.name;
  $("#fbPrice").textContent = flashState.price;
  $("#fbOld").textContent = flashState.old || "";
  $("#fbOrders").textContent = flashState.orders ? `· đã chốt ${flashState.orders}` : "";
  const s = Math.max(0, Math.round(flashState.until - Date.now() / 1000));
  const el = $("#fbCount");
  el.textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  el.classList.toggle("urgent", s <= 60);
}
setInterval(flashRender, 1000);
async function flashRefresh() {
  if (!api) return;
  const f = await api.flash_state();
  flashState = f || null;
  flashRender();
}
$("#flashOpen").addEventListener("click", () => {
  const prods = (settings.products || []).filter((p) => (p.name || "").trim());
  if (!prods.length) { toast("Chưa có sản phẩm. Thêm ở trang Sản phẩm trước."); return; }
  $("#flashProd").innerHTML = prods.map((p, i) => `<option value="${i}"${p.stock === 0 ? " disabled" : ""}>${i + 1}. ${esc(p.name)}${p.price ? " · " + esc(p.price) : ""}${p.stock === 0 ? " (hết hàng)" : ""}</option>`).join("");
  if (pinState && prods[pinState.index] && prods[pinState.index].stock !== 0) $("#flashProd").value = String(pinState.index);
  $("#flashNote").textContent = flashState ? `Đang có flash sale ${flashState.name}. Bắt đầu cái mới sẽ thay cái đang chạy.` : "";
  $("#flashModal").classList.remove("hidden");
  $("#flashPrice").focus();
});
$("#flashClose").addEventListener("click", () => $("#flashModal").classList.add("hidden"));
$("#flashModal").addEventListener("click", (e) => { if (e.target.id === "flashModal") $("#flashModal").classList.add("hidden"); });
$("#flashGo").addEventListener("click", async () => {
  const r = await api.flash_start(Number($("#flashProd").value), $("#flashPrice").value, Number($("#flashMin").value), $("#flashSay").checked);
  if (!r.ok) { toast(r.error); return; }
  $("#flashModal").classList.add("hidden");
  setTimeout(flashRefresh, 300);
});
$("#flashPrice").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#flashGo").click(); });
$("#flashStop").addEventListener("click", async () => {
  if (!confirm("Dừng flash sale ngay? Giá về giá gốc.")) return;
  await api.flash_stop();
  setTimeout(flashRefresh, 300);
});

// ---------- minigame quay số ----------
let giftState = null;  // {phase: open|draw|drawn|cancelled, prize, keyword, until, count, winners}
const mmss = (s) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
function giftRender() {
  const bar = $("#giftBar"), g = giftState;
  const open = g && g.phase === "open" && g.until * 1000 > Date.now() - 3000;
  const done = g && (g.phase === "draw" || g.phase === "drawn") && Date.now() / 1000 - (g.at || 0) < 600;
  $("#giftOpen").classList.toggle("on", !!open);
  if (!open && !done) { bar.classList.add("hidden"); return; }
  bar.classList.remove("hidden");
  bar.classList.toggle("done", !open);
  $("#giftDraw").classList.toggle("hidden", !open);
  $("#giftCancel").classList.toggle("hidden", !open);
  $("#giftHide").classList.toggle("hidden", !!open);
  if (open) {
    const how = g.keyword ? `bình luận <b>${esc(g.keyword)}</b>` : "bình luận bất kỳ";
    $("#gbText").innerHTML = `<b>${esc(g.prize)}</b> <span class="hint">· ${how} · ${g.winners} người trúng ·</span> <b>${fmt(g.count || 0)}</b> <span class="hint">người tham gia</span>`;
    const s = Math.max(0, Math.round(g.until - Date.now() / 1000));
    $("#gbCount").textContent = mmss(s);
    $("#gbCount").classList.toggle("urgent", s <= 30);
  } else {
    const w = g.winners || [];
    $("#gbText").innerHTML = w.length ? `🏆 Trúng <b>${esc(g.prize)}</b>: <b class="gb-win">${w.map(esc).join(", ")}</b> <span class="hint">(trong ${fmt(g.count || 0)} người tham gia)</span>`
      : `<b>${esc(g.prize)}</b> <span class="hint">· không có ai tham gia</span>`;
    $("#gbCount").textContent = "";
  }
}
setInterval(giftRender, 1000);
function onGiveaway(d) {
  if (d.phase === "cancelled" || d.phase === "replaced") giftState = null;
  else if (d.phase === "draw") { giftState = { ...(giftState || {}), ...d }; if ((d.winners || []).length) toast(`🏆 Trúng ${d.prize}: ${d.winners.join(", ")}`); }
  else giftState = { ...(giftState || {}), ...d };
  giftRender();
}
async function giftRefresh() {
  if (!api) return;
  giftState = (await api.giveaway_state()) || null;
  giftRender();
}
$("#giftOpen").addEventListener("click", () => {
  const p = pinState && pinState.name;
  if (!$("#giftPrize").value && p) $("#giftPrize").placeholder = `VD: 1 ${p}`;
  $("#giftNote").textContent = giftState && giftState.phase === "open" ? `Đang có minigame ${giftState.prize}. Bắt đầu cái mới sẽ thay cái đang chạy (không quay cái cũ).` : "";
  $("#giftModal").classList.remove("hidden");
  $("#giftPrize").focus();
});
$("#giftClose").addEventListener("click", () => $("#giftModal").classList.add("hidden"));
$("#giftModal").addEventListener("click", (e) => { if (e.target.id === "giftModal") $("#giftModal").classList.add("hidden"); });
$("#giftGo").addEventListener("click", async () => {
  const r = await api.giveaway_start($("#giftPrize").value, $("#giftKw").value, Number($("#giftMin").value), Number($("#giftN").value),
    $("#giftSay").checked, $("#giftBom").checked);
  if (!r.ok) { toast(r.error); return; }
  $("#giftModal").classList.add("hidden");
  setTimeout(giftRefresh, 300);
});
$("#giftPrize").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#giftGo").click(); });
$("#giftDraw").addEventListener("click", async () => {
  if (!confirm("Quay số ngay bây giờ? Ai chưa kịp bình luận sẽ không được tính.")) return;
  await api.giveaway_draw();
});
$("#giftCancel").addEventListener("click", async () => {
  if (!confirm("Hủy minigame này? Không quay số.")) return;
  await api.giveaway_cancel();
});
$("#giftHide").addEventListener("click", () => { giftState = null; giftRender(); });

function setPinned(d) {
  pinState = d.name ? d : null;
  if (d.name !== undefined) { if (d.flash) { flashState = { ...(flashState || {}), name: d.name, ...d.flash }; } else if (flashState && (!d.name || flashState.name === d.name)) { flashState = null; } flashRender(); }
  if (!pinState) {
    $("#pinName").textContent = "Chưa có sản phẩm. Thêm ở mục Sản phẩm.";
    $("#pinPos").textContent = "";
    $("#pinTimer").textContent = "";
    markPinnedRow(-1);
    return;
  }
  $("#pinName").innerHTML = esc(d.name) + (d.flash ? `<span class="price">⚡ ${esc(d.flash.price)}</span> <s class="hint">${esc(d.price || "")}</s>`
    : d.price ? `<span class="price">${esc(d.price)}</span>` : "") + stockBadge(d.stock, d.stock_low ?? 3);
  $("#pinPos").textContent = `(${d.index + 1}/${d.total})`;
  pinDeadline = Date.now() + d.remaining * 1000;
  markPinnedRow(d.index);
  renderPinTimer();
}
// Kho vừa bị trừ do khách chốt đơn: cập nhật ô trong form (để bấm Lưu không ghi đè số cũ)
function onStock(d) {
  (settings.products || []).forEach((p) => { if (p.name === d.name) p.stock = d.stock; });
  const row = [...$$("#productList .row.product")].find((r) => r.querySelector(".p-name").value.trim() === d.name);
  if (row) { row.querySelector(".p-stock").value = d.stock; prSum(row); }
  if (d.stock === 0) toast(`📦 ${d.name} đã hết hàng`);
}
function markPinnedRow(i) {
  [...$$("#productList .row")].forEach((r, idx) => r.classList.toggle("pinned", idx === i));
}
function renderPinTimer() {
  const el = $("#pinTimer");
  if (!pinState || !autoOn || !pinState.rotation || pinState.total < 2) { el.textContent = ""; return; }
  const s = Math.max(0, Math.round((pinDeadline - Date.now()) / 1000));
  el.textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}
setInterval(renderPinTimer, 1000);
$("#btnAuto").addEventListener("click", async () => {
  if (!autoOn) { try { await psAutoNick(); } catch (e) { /* vẫn bật live */ } }
  const r = await api.set_auto(!autoOn);
  if (r && !r.ok) toast(r.error);
});

// ---------- bản quyền ----------
function renderLicense(st) {
  TP.lic = st; setTimeout(tpRender, 0);
  $$(".machineCode").forEach((el) => (el.textContent = st.machine));
  $$(".contact").forEach((el) => (el.textContent = st.contact ? "Liên hệ người bán: " + st.contact : ""));
  const box = $("#licStatus");
  box.className = "lic-status " + st.state;
  box.textContent = st.state === "active"
    ? `✓ Đã kích hoạt${st.name ? " cho " + st.name : ""}: ` + (st.forever ? "vĩnh viễn" : `đến ${st.expires} (còn ${st.days_left} ngày)`)
    : st.state === "trial" ? `Đang dùng thử: còn ${st.days_left} ngày` : "Chưa kích hoạt: app đang bị khóa";
  const pill = $("#trialPill");
  const soon = st.state === "active" && !st.forever && st.days_left <= 7;
  pill.classList.toggle("hidden", !(st.state === "trial" || soon));
  pill.textContent = st.state === "trial" ? `Dùng thử: còn ${st.days_left} ngày` : `Giấy phép còn ${st.days_left} ngày`;
  $("#lockScreen").classList.toggle("hidden", st.state !== "locked");
  if (st.state === "locked" && st.error) $("#lockReason").textContent = st.error;
}
async function activate(key) {
  if (!key.trim()) { toast("Dán key vào trước"); return; }
  const r = await api.activate(key);
  if (!r.ok) { toast(r.error); return; }
  renderLicense(r.status);
  toast(`Kích hoạt thành công${r.name ? " cho " + r.name : ""}!`);
}
$("#lockActivate").addEventListener("click", () => activate($("#lockKey").value));
$("#licActivate").addEventListener("click", () => activate($("#licKey").value));
$$(".copyMachine").forEach((b) => b.addEventListener("click", async () => {
  const code = $(".machineCode").textContent;
  try { await navigator.clipboard.writeText(code); toast("Đã copy mã máy"); }
  catch { toast("Mã máy: " + code); }
}));
setInterval(async () => { if (api) renderLicense(await api.license_status()); }, 60 * 60 * 1000);
$("#pinPrev").addEventListener("click", () => api.move_pin(-1, null));
$("#pinNext").addEventListener("click", () => api.move_pin(1, null));

const SAMPLE_GENERAL = [
  "Bạn nào mới vào live thì thả tim và follow shop để không bỏ lỡ ưu đãi nha.",
  "Sản phẩm đang ghim là {product}, bạn bấm vào giỏ hàng góc trái màn hình để đặt nha.",
  "Bạn cần tư vấn size hay màu thì cứ bình luận, shop trả lời liền.",
  "Cảm ơn cả nhà đã ở lại live với shop hôm nay nha.",
  "Bạn nào đã đặt hàng rồi thì bình luận chữ đã đặt để shop kiểm tra đơn nha.",
];
$("#sampleGeneral").addEventListener("click", () => {
  const ta = $("#generalLines");
  ta.value = (ta.value.trim() ? ta.value.trim() + "\n" : "") + SAMPLE_GENERAL.join("\n");
});

// ---------- live controls ----------
$("#btnConnect").addEventListener("click", async () => {
  const r = await api.connect($("#username").value.replace(/^@/, ""));
  if (!r.ok) toast(r.error);
});
$("#username").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#btnConnect").click(); });
$("#btnDisconnect").addEventListener("click", () => api.disconnect());
$("#pauseAi").addEventListener("change", (e) => api.set_paused(e.target.checked));
$("#btnClearQ").addEventListener("click", () => api.clear_queue());
$("#simForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const t = $("#simText").value.trim();
  if (!t) return;
  api.simulate_comment($("#simName").value.trim(), t);
  $("#simText").value = "";
});
$("#speakForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const t = $("#speakText").value.trim();
  if (!t) return;
  api.speak(t);
  $("#speakText").value = "";
});

// ---------- settings form ----------
function fillForm() {
  $$("[data-key]").forEach((el) => {
    const v = settings[el.dataset.key];
    if (el.type === "checkbox") el.checked = !!v;
    else el.value = v ?? "";
  });
  $("#rateVal").textContent = settings.rate;
  $$(".rateVal2").forEach((x) => (x.textContent = settings.rate));
  pgModeRender();
  $("#volVal").textContent = settings.volume;
  $("#sfxVolVal").textContent = settings.sfx_volume;
  $("#bounceVal").textContent = settings.avatar_bounce;
  $("#username").value = settings.tiktok_username || "";
  $("#generalLines").value = (settings.general_lines || []).join("\n");
  $("#engageLines").value = (settings.engage_lines || []).join("\n");
  spRender(settings.shop_posts || []);
  psSets = JSON.parse(JSON.stringify(settings.product_sets || []));
  psIdx = settings.product_set_idx || 0;
  psRender();
  renderProducts();
  renderRules();
  repList = JSON.parse(JSON.stringify(settings.tts_replacements || []));
  repRender();
  vdList = JSON.parse(JSON.stringify(settings.voice_designs || []));
  vdRender();
  vdLabels();
  vmNowRender();
  avModeRender();
  tpRender();
  zeroSync();
  suRender();
  banRender(settings.banned_terms || []);
  tierRender(settings.ai_tiers || []);
  qaGenRender(settings.qa_general || []);
  cmPostRender();
  pqaFill();
}
function readForm() {
  const out = {};
  $$("[data-key]").forEach((el) => {
    const k = el.dataset.key;
    if (el.type === "checkbox") out[k] = el.checked;
    else if (el.type === "number" || el.type === "range") out[k] = Number(el.value);
    else out[k] = el.value;
  });
  out.products = [...$$("#productList .row")].map(readProductRow).filter((p) => p.name);
  psEnsure();
  psSets[psIdx].products = out.products;
  out.product_sets = psSets;
  out.product_set_idx = psIdx;
  out.tts_replacements = repList;
  out.voice_designs = vdList;
  out.banned_terms = banRead();
  out.ai_tiers = tierRead();
  out.ai_fallback = true;  // các tầng đã tích là nguồn duy nhất; tầng đầu tiên dùng được = nhà cung cấp chính
  const firstOn = out.ai_tiers.find((t) => t.on && (tierInfo[t.p] || {}).ready) || out.ai_tiers.find((t) => t.on);
  out.ai_provider = firstOn ? firstOn.p : "builtin";
  out.qa_general = qaGenRead();
  out.general_lines = $("#generalLines").value.split("\n").map((s) => s.trim()).filter(Boolean);
  out.engage_lines = $("#engageLines").value.split("\n").map((s) => s.trim()).filter(Boolean);
  out.shop_posts = spRead();
  out.rules = [...$$("#ruleList .row")].map((r) => ({
    keywords: r.querySelector(".r-keys").value.trim(),
    answer: r.querySelector(".r-ans").value.trim(),
  })).filter((x) => x.keywords && x.answer);
  return out;
}
async function save() {
  settings = await api.save_settings(readForm());
  renderOverlay(await api.overlay_info());
  toast("Đã lưu");
}

// ---------- overlay ----------
const OL_LABEL = { all: "Tất cả", product: "Sản phẩm", subtitle: "Phụ đề AI", alerts: "Thông báo", avatar: "Avatar", clock: "Đồng hồ", video: "Video sản phẩm (đặt trên avatar)", giveaway: "Minigame quay số", avatarlive: "Avatar người thật (thay camera ảo)" };
function renderOverlay(info) {
  const box = $("#overlayLinks");
  const u = (info && info.urls) || {};
  for (const [id, k] of [["avLiveLink", "avatarlive"], ["avVideoLink", "video"], ["avClockLink", "clock"]]) { const el = document.getElementById(id); if (el) el.value = u[k] || ""; }
  if (!info.running) { box.innerHTML = `<span class="hint">Overlay đang tắt.</span>`; return; }
  box.innerHTML = Object.entries(info.urls).map(([k, u]) =>
    `<div class="ol-row"><span>${OL_LABEL[k]}</span><code>${esc(u)}</code><button class="btn sm" data-copy="${esc(u)}">Copy</button></div>`).join("");
}
$("#overlayLinks").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-copy]");
  if (!b) return;
  try { await navigator.clipboard.writeText(b.dataset.copy); toast("Đã copy link"); } catch { toast(b.dataset.copy); }
});
$("#overlayTest").addEventListener("click", () => { api.overlay_test(); toast("Đã gửi mẫu lên overlay"); });
$$(".save-btn").forEach((b) => b.addEventListener("click", save));
document.addEventListener("keydown", (e) => { if (e.ctrlKey && e.key === "s") { e.preventDefault(); save(); } });
$("[data-key=rate]").addEventListener("input", (e) => ($("#rateVal").textContent = e.target.value));
$("[data-key=volume]").addEventListener("input", (e) => ($("#volVal").textContent = e.target.value));
$("[data-key=sfx_volume]").addEventListener("input", (e) => ($("#sfxVolVal").textContent = e.target.value));
$("#testVoice").addEventListener("click", async () => { await save(); api.test_voice(($("#vmText") || {}).value ? $("#vmText").value.trim() : ""); toast("Đang đọc thử…"); });
const AI_PRESETS = {deepseek: "DeepSeek", groq: "Groq", openrouter: "OpenRouter", xai: "Grok (xAI)", mistral: "Mistral", qwen: "Qwen (Alibaba)", kimi: "Kimi (Moonshot)"};
const PROVIDER_NAME = { builtin: "AI có sẵn", gemini: "Gemini", openai: "ChatGPT", claude: "Claude", compat: "AI tương thích OpenAI", ...AI_PRESETS };
const COMPAT_MODEL = { ollama: "qwen3:4b-instruct-2507-q4_K_M", deepseek: "deepseek-chat", openrouter: "", groq: "llama-3.3-70b-versatile" };
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-compat]");
  if (!b) return;
  const [url, kind] = b.dataset.compat.split("|");
  $('[data-key="compat_base_url"]').value = url;
  if (COMPAT_MODEL[kind] !== undefined) $('[data-key="compat_model"]').value = COMPAT_MODEL[kind];
  if (kind === "ollama") $('[data-key="compat_api_key"]').value = "";
  toast(kind === "ollama" ? "Đã điền Ollama — nhớ cài Ollama và tải model qwen3:4b-instruct-2507-q4_K_M" : "Đã điền địa chỉ — dán API key của hãng rồi bấm Kiểm tra");
});
function emptyRow(list, text) {
  if (!list.children.length) list.innerHTML = `<div class="empty">${text}</div>`;
}
function stockVal(v) {
  v = String(v ?? "").trim();
  if (v === "") return null;
  const n = parseInt(v, 10);
  return Number.isFinite(n) ? Math.max(0, n) : null;
}
function stockBadge(stock, low) {
  if (stock == null) return "";
  if (stock === 0) return `<span class="tagx no stock-b">hết hàng</span>`;
  return `<span class="tagx ${stock <= low ? "warn" : "ok"} stock-b">còn ${fmt(stock)}</span>`;
}
function readProductRow(r) {
  const minutes = parseFloat(r.querySelector(".p-min").value);
  return {
    name: r.querySelector(".p-name").value.trim(),
    product_id: r.querySelector(".p-pid").value.trim(),
    price: r.querySelector(".p-price").value.trim(),
    pin_minutes: Number.isFinite(minutes) && minutes > 0 ? minutes : null,
    stock: stockVal(r.querySelector(".p-stock").value),
    desc: r.querySelector(".p-desc").value.trim(),
    script: r.querySelector(".p-script").value.trim(),
    image: r.querySelector(".p-img").value.trim(),
    platform_name: r.querySelector(".p-plat").value.trim(),
    codes: r.querySelector(".p-codes").value.trim(),
    offers: r.querySelector(".p-offers").value.trim(),
    styles: r.querySelector(".p-styles").value.trim(),
    qa: qaParse(r.querySelector(".p-qa").value),
    video: r.querySelector(".p-video").value.trim(),
    video_after_min: Number(r.querySelector(".p-vafter").value) || 1,
    video_times: Number(r.querySelector(".p-vtimes").value) || 1,
  };
}
function prSum(row) {
  const name = row.querySelector(".p-name").value.trim(), pid = row.querySelector(".p-pid").value.trim();
  const plat = row.querySelector(".p-plat").value.trim();
  row.querySelector(".ps-name").textContent = name || "(chưa có tên)";
  row.querySelector(".ps-sub").textContent = [pid ? "ID " + pid : "", plat && plat !== name ? "trên sàn: " + plat : ""].filter(Boolean).join(" · ");
  row.querySelector(".ps-price").innerHTML = esc(row.querySelector(".p-price").value.trim() || "—")
    + stockBadge(stockVal(row.querySelector(".p-stock").value), Number(settings.stock_low ?? 3));
  row.classList.toggle("sold-out", stockVal(row.querySelector(".p-stock").value) === 0);
  const has = !!row.querySelector(".p-desc").value.trim();
  const inf = row.querySelector(".ps-info");
  inf.textContent = has ? "đã có" : "chưa có";
  inf.className = "ps-info tagx " + (has ? "ok" : "no");
  const n = qaParse(row.querySelector(".p-qa").value).length;
  row.querySelector(".ps-qa").textContent = n ? `${n} câu` : "—";
  row.querySelector(".p-qn").textContent = n;
  const img = row.querySelector(".p-img").value.trim(), th = row.querySelector(".ps-thumb");
  th.style.backgroundImage = /^(https?:|file:|data:)/.test(img) ? `url("${img.replace(/"/g, "%22")}")` : "";
  th.classList.toggle("empty-th", !th.style.backgroundImage);
}
function prRenumber() {
  const rows = [...$$("#productList .row.product")];
  rows.forEach((r, i) => (r.querySelector(".ps-idx").textContent = i + 1));
  const need = rows.filter((r) => r.querySelector(".p-name").value.trim()
    && (!r.querySelector(".p-desc").value.trim() || !qaParse(r.querySelector(".p-qa").value).length)).length;
  const n = $("#prKitN"); if (n) n.textContent = need;
  const c = $("#prCount"); if (c) c.textContent = rows.length ? `· ${rows.length} sản phẩm` : "";
  const sel = rows.filter((r) => r.querySelector(".ps-chk").checked).length;
  const d = $("#prDelSel"); if (d) d.textContent = sel ? `🗑 Xóa ${sel} đã chọn` : "🗑 Xóa tất cả";
  const all = $("#prAll"); if (all) { all.checked = rows.length > 0 && sel === rows.length; all.indeterminate = sel > 0 && sel < rows.length; }
}
function kitApply(row, r) {
  if (r.desc) row.querySelector(".p-desc").value = r.desc;
  if (r.offers && r.offers.length && !row.querySelector(".p-offers").value.trim()) row.querySelector(".p-offers").value = r.offers.join("\n");
  const qa = qaParse(row.querySelector(".p-qa").value);
  const have = new Set(qa.map((x) => x.q.toLowerCase()));
  (r.qa || []).forEach((x) => { if (!have.has(x.q.toLowerCase())) qa.push(x); });
  row.querySelector(".p-qa").value = qaText(qa);
  prSum(row); prRenumber();
}
function addProductRow(p = {}) {
  const list = $("#productList");
  list.querySelector(".empty")?.remove();
  const row = document.createElement("div");
  row.className = "row product";
  row.innerHTML = `<div class="p-sum">
      <input type="checkbox" class="ps-chk">
      <span class="ps-idx"></span>
      <span class="ps-move"><button class="btn sm ghost p-up" type="button" title="Đưa lên trên">▲</button><button class="btn sm ghost p-down" type="button" title="Đưa xuống dưới">▼</button></span>
      <span class="ps-main"><span class="ps-thumb"></span><span><b class="ps-name"></b><span class="ps-sub hint"></span></span></span>
      <span class="ps-price"></span>
      <span><span class="ps-info tagx"></span></span>
      <span class="ps-qa"></span>
      <span class="ps-act"><button class="btn sm ghost p-pin" type="button" title="Ghim sản phẩm này ngay">📌</button><button class="btn sm p-edit-btn" type="button">Sửa</button><button class="btn sm danger del" type="button">Xóa</button></span>
    </div>
    <div class="p-edit hidden">
    <input class="p-pid" type="hidden" value="${esc(p.product_id || "")}">
    <label class="mini">Tên sản phẩm<input class="p-name" value="${esc(p.name)}"></label>
    <label class="mini">Giá<input class="p-price" value="${esc(p.price)}"></label>
    <label class="mini">Ghim (phút)<input class="p-min" type="number" min="0.5" step="0.5" placeholder="mặc định" value="${esc(p.pin_minutes ?? "")}"></label>
    <label class="mini">📦 Còn (cái)<input class="p-stock" type="number" min="0" step="1" placeholder="không theo dõi" value="${esc(p.stock ?? "")}"></label>
    <div class="mini">&nbsp;<span style="display:flex;gap:6px"><button class="btn sm p-ai" type="button">✨ AI viết kịch bản</button></span></div>
    <textarea class="p-desc" rows="2" placeholder="Mô tả / thông tin: chất liệu, size, màu, ưu điểm...">${esc(p.desc)}</textarea>
    <div class="p-extra"><input class="p-img" placeholder="Ảnh: link ảnh, hoặc bấm Chọn ảnh" value="${esc(p.image)}"><button class="btn sm p-pick" type="button">🖼 Chọn ảnh</button>
      <input class="p-plat" placeholder="Tên trên sàn (nếu khác, để tự Ghim đúng)" value="${esc(p.platform_name)}"></div>
    <textarea class="p-script" rows="5" placeholder="Kịch bản: mỗi dòng một câu, app đọc lần lượt khi sản phẩm đang ghim. {name}, {price} = tên, giá.&#10;VD: Mẫu {name} này đang hot lắm nha cả nhà.&#10;Giá chỉ {price} thôi, bình luận size để shop tư vấn nha.">${esc(p.script)}</textarea>
    <details class="p-more"><summary>➕ Mã khách gõ · Ưu đãi · Kịch bản mẫu · Hỏi–đáp (<span class="p-qn">${(p.qa || []).length}</span>) · Video sản phẩm</summary>
      <div class="p-more-grid">
        <div class="inline" style="flex-wrap:wrap;gap:6px">
          <button class="btn sm primary p-kit" type="button">🤖 AI viết thông tin &amp; 15 hỏi–đáp</button>
          <button class="btn sm ghost p-doc" type="button">📄 Đọc file mô tả &amp; tự điền</button>
          <button class="btn sm ghost p-qafile" type="button">📥 Nạp hỏi–đáp từ file</button>
        </div>
        <label class="mini">Mã khách gõ (cách nhau dấu phẩy; tự có sẵn "mã N", "spN" theo thứ tự)<input class="p-codes" placeholder="vd: áo trắng, a1" value="${esc(p.codes || "")}"></label>
        <label class="mini">🔥 Ưu đãi / FOMO riêng (mỗi dòng một câu, chỉ ghi ưu đãi có thật)<textarea class="p-offers" rows="3">${esc(p.offers || "")}</textarea></label>
        <label class="mini">📜 Kịch bản mẫu để AI học phong cách (nhiều mẫu thì ngăn bằng dòng ---)<textarea class="p-styles" rows="3" placeholder="Dán kịch bản live bạn thích — AI chỉ học giọng văn, không lấy dữ kiện">${esc(p.styles || "")}</textarea></label>
        <label class="mini">❓ Hỏi–đáp riêng sản phẩm (mỗi dòng: câu hỏi | câu trả lời; {ten} = tên khách)<textarea class="p-qa" rows="5" placeholder="Áo có size XL không | Dạ có đủ size S tới XL nha {ten}">${esc(qaText(p.qa))}</textarea></label>
        <div class="inline" style="flex-wrap:wrap;gap:8px;align-items:center">🎬 Video sản phẩm (che avatar khi tới lượt)
          <input class="p-video" placeholder="Đường dẫn video .mp4" value="${esc(p.video || "")}" style="flex:1;min-width:200px"><button class="btn sm p-vpick" type="button">Chọn video</button>
          <label class="inline" style="gap:4px">chiếu sau <input class="p-vafter" type="number" min="0" step="0.5" value="${esc(p.video_after_min ?? 1)}" style="width:60px"> phút</label>
          <label class="inline" style="gap:4px">số lần <input class="p-vtimes" type="number" min="1" max="10" value="${esc(p.video_times ?? 1)}" style="width:56px"></label>
        </div>
      </div>
    </details>
    </div>`;
  row.querySelector(".del").onclick = () => {
    const nm = row.querySelector(".p-name").value.trim();
    if (nm && !confirm(`Xóa sản phẩm "${nm}"?`)) return;
    row.remove(); emptyRow(list, "Chưa có sản phẩm."); prRenumber(); psRender();
  };
  row.querySelector(".p-edit-btn").onclick = (e) => {
    const ed = row.querySelector(".p-edit"), open = ed.classList.toggle("hidden") === false;
    e.currentTarget.textContent = open ? "Xong" : "Sửa";
    row.classList.toggle("editing", open);
    if (open) row.querySelector(".p-name").focus();
  };
  row.addEventListener("input", () => { prSum(row); prRenumber(); });
  row.querySelector(".ps-chk").addEventListener("change", prRenumber);
  row.querySelector(".p-pick").onclick = async () => {
    const r = await api.pick_image();
    if (r && r.ok) { row.querySelector(".p-img").value = r.value; prSum(row); toast("Đã chọn ảnh. Nhớ bấm Lưu."); }
    else if (r && r.error) toast(r.error);
  };
  row.querySelector(".p-pin").onclick = async () => {
    await save();
    const idx = [...$$("#productList .row")].filter((r) => r.querySelector(".p-name").value.trim()).indexOf(row);
    if (idx >= 0) api.move_pin(0, idx);
  };
  row.querySelector(".p-up").onclick = () => { const prev = row.previousElementSibling; if (prev) { row.parentNode.insertBefore(row, prev); prRenumber(); psRender(); } };
  row.querySelector(".p-down").onclick = () => { const next = row.nextElementSibling; if (next) { row.parentNode.insertBefore(next, row); prRenumber(); psRender(); } };
  row.querySelector(".p-vpick").onclick = async () => {
    const r = await api.pick_file("video");
    if (r && r.ok) { row.querySelector(".p-video").value = r.value; toast("Đã chọn video. Nhớ bấm Lưu."); }
  };
  row.querySelector(".p-kit").onclick = async (e) => {
    const btn = e.currentTarget, prod = readProductRow(row);
    if (!prod.name) { toast("Nhập tên sản phẩm trước"); return; }
    btn.disabled = true; btn.textContent = "AI đang viết (~20 giây)...";
    const r = await api.product_kit(prod);
    btn.disabled = false; btn.textContent = "🤖 AI viết thông tin & 15 hỏi–đáp";
    if (!r.ok) { toast(r.error); log(r.error, "error"); return; }
    kitApply(row, r);
    toast(`AI đã viết thông tin + ${(r.qa || []).length} hỏi–đáp. Xem lại rồi bấm Lưu.`);
  };
  row.querySelector(".p-doc").onclick = async (e) => {
    const r = await api.read_document("info");
    if (!r || !r.ok) { if (r && r.error) toast(r.error); return; }
    const btn = e.currentTarget; btn.disabled = true; btn.textContent = "AI đang đọc file...";
    const x = await api.product_from("", r.text);
    btn.disabled = false; btn.textContent = "📄 Đọc file mô tả & tự điền";
    if (!x.ok) { toast(x.error); return; }
    const p2 = x.product;
    if (p2.name && !row.querySelector(".p-name").value.trim()) row.querySelector(".p-name").value = p2.name;
    if (p2.price && !row.querySelector(".p-price").value.trim()) row.querySelector(".p-price").value = p2.price;
    if (p2.desc) row.querySelector(".p-desc").value = p2.desc;
    if ((p2.script || []).length && !row.querySelector(".p-script").value.trim()) row.querySelector(".p-script").value = p2.script.join("\n");
    prSum(row); prRenumber();
    toast("Đã điền từ file. Xem lại rồi bấm Lưu.");
  };
  row.querySelector(".p-qafile").onclick = async () => {
    const r = await api.read_document("qa");
    if (!r || !r.ok) { if (r && r.error) toast(r.error); return; }
    const qa = qaParse(row.querySelector(".p-qa").value).concat(r.qa);
    row.querySelector(".p-qa").value = qaText(qa);
    prSum(row); prRenumber();
    toast(`Đã nạp ${r.qa.length} hỏi–đáp. Nhớ bấm Lưu.`);
  };
  row.querySelector(".p-ai").onclick = async (e) => {
    const btn = e.currentTarget;
    const prod = readProductRow(row);
    if (!prod.name) { toast("Nhập tên sản phẩm trước"); return; }
    btn.disabled = true;
    btn.textContent = "Đang viết...";
    const r = await api.generate_script(prod);
    btn.disabled = false;
    btn.textContent = "✨ AI viết kịch bản";
    if (!r.ok) { toast(r.error); log(r.error, "error"); return; }
    const ta = row.querySelector(".p-script");
    ta.value = (ta.value.trim() ? ta.value.trim() + "\n" : "") + r.lines.join("\n");
    toast("Đã thêm kịch bản. Nhớ bấm Lưu.");
  };
  list.appendChild(row);
  prSum(row);
  prRenumber();
  if (!p.name) row.querySelector(".p-edit-btn").click();  // sản phẩm mới: mở ngay ô sửa
  return row;
}
function addRuleRow(r = {}) {
  const list = $("#ruleList");
  list.querySelector(".empty")?.remove();
  const row = document.createElement("div");
  row.className = "row rule";
  row.innerHTML = `<input class="r-keys" placeholder="Từ khóa: ship, giao hàng" value="${esc(r.keywords)}">
    <textarea class="r-ans" rows="1" placeholder="Câu trả lời">${esc(r.answer)}</textarea>
    <button class="del" title="Xóa">✕</button>`;
  row.querySelector(".del").onclick = () => { row.remove(); emptyRow(list, "Chưa có quy tắc."); };
  list.appendChild(row);
}
function renderProducts() {
  $("#productList").innerHTML = "";
  (settings.products || []).forEach((p) => addProductRow(p));
  emptyRow($("#productList"), "Chưa có sản phẩm.");
  prRenumber();
  if (pinState) markPinnedRow(pinState.index);
}
function renderRules() {
  $("#ruleList").innerHTML = "";
  (settings.rules || []).forEach(addRuleRow);
  emptyRow($("#ruleList"), "Chưa có quy tắc.");
}
$("#addProduct").addEventListener("click", () => addProductRow());
$("#addRule").addEventListener("click", () => addRuleRow());

// ---------- sản phẩm từ link ----------
$("#toggleFromLink").addEventListener("click", () => $("#fromLinkCard").classList.toggle("hidden"));
$("#plGo").addEventListener("click", async () => {
  const url = $("#plUrl").value.trim(), text = $("#plText").value.trim();
  if (!url && !text) { toast("Nhập link hoặc dán mô tả"); return; }
  const b = $("#plGo");
  b.disabled = true;
  b.textContent = "AI đang đọc trang...";
  const r = await api.product_from(url, text);
  b.disabled = false;
  b.textContent = "✨ AI đọc và thêm sản phẩm";
  if (!r.ok) { toast(r.error); log(r.error, "error"); return; }
  const p = r.product;
  addProductRow({ name: p.name, price: p.price, desc: p.desc, script: (p.script || []).join("\n"), image: p.image || "" });
  await save();
  $("#plUrl").value = "";
  $("#plText").value = "";
  toast(`Đã thêm: ${p.name}`);
  $("#productList").lastElementChild.scrollIntoView({ behavior: "smooth", block: "center" });
});

// ---------- câu hỏi hay gặp ----------
$("#faqGo").addEventListener("click", async () => {
  const b = $("#faqGo");
  b.disabled = true;
  b.textContent = "AI đang tổng hợp...";
  const r = await api.faq();
  b.disabled = false;
  b.textContent = "🤖 AI tổng hợp từ bình luận 7 ngày qua";
  const list = $("#faqList");
  if (!r.ok) { toast(r.error); return; }
  if (!r.groups.length) { list.innerHTML = `<div class="empty">Chưa có câu hỏi nào được lưu. Live thêm rồi quay lại nhé.</div>`; return; }
  list.innerHTML = `<div class="hint">Từ ${r.total} câu hỏi:</div>` + r.groups.map((g, i) => `
    <div class="faq">
      <div class="q">${esc(g.question)}</div><div class="n">${g.count} lần</div>
      <div class="k">Từ khóa: <b>${esc(g.keywords)}</b></div>
      <div class="a">Trả lời gợi ý: <b>${esc(g.answer || "(thiếu thông tin, bạn tự điền)")}</b></div>
      <div><button class="btn sm" data-faq="${i}">+ Thêm thành quy tắc</button></div>
    </div>`).join("");
  list.onclick = async (e) => {
    const btn = e.target.closest("[data-faq]");
    if (!btn) return;
    const g = r.groups[+btn.dataset.faq];
    addRuleRow({ keywords: g.keywords, answer: g.answer });
    await save();
    btn.disabled = true;
    btn.textContent = "✓ Đã thêm";
    toast(g.answer ? "Đã thêm quy tắc" : "Đã thêm, nhớ điền câu trả lời ở danh sách Quy tắc");
  };
});

// ---------- boot ----------
window.addEventListener("pywebviewready", async () => {
  api = window.pywebview.api;
  const init = await api.init();
  settings = init.settings;
  $("#version").textContent = "v" + init.version;
  $("#curVersion").textContent = "v" + init.version;
  setTimeout(() => checkUpdate(false), 1500);
  setTimeout(hwShow, 300);
  setTimeout(() => api.vcam_status().then(vcamShow).catch(() => {}), 500);
  renderVoices(init.voices);
  $("#foreignVoice").innerHTML = init.foreign_voices.map((v) => `<option value="${esc(v.id)}">${esc(v.label)}</option>`).join("");
  renderSfx(init.sfx);
  renderDevices(init.devices, init.cable);
  $("#fbToken").value = settings.fb_page_token || "";
  $("#fbLive").value = settings.fb_live || "";
  $("#webUrl").value = settings.web_url || "";
  renderTaught();
  renderPinTaught();
  fillForm();
  renderLicense(init.license);
  tierInfoLoad();
  renderOverlay(await api.overlay_info());
  renderDevices(init.devices, init.cable);
  renderStats(init.stats);
  setTimeout(() => psAutoNick().catch(() => {}), 1200);  // nick đang đăng nhập đã gắn bộ nào thì dùng bộ đó
  api.move_pin(0, 0, false); // hiện sản phẩm đầu tiên trên thanh ghim (không bấm ghim trên sàn)
  flashRefresh();
  giftRefresh();
  log("Sẵn sàng. Chọn sàn đang live, kết nối rồi bật Live tự động, hoặc gửi bình luận thử.", "success");
});


// ---------- biểu đồ nhỏ (SVG, không cần thư viện) ----------
function niceMax(v) {
  if (v <= 4) return Math.max(1, Math.ceil(v));
  const p = Math.pow(10, Math.floor(Math.log10(v))), f = v / p;
  return (f <= 2 ? 2 : f <= 5 ? 5 : 10) * p;
}
// Cột: vals[], labels[] (chuỗi rỗng = không ghi), tips[] (chú thích khi rê chuột), marks[] (số đơn: chấm xanh trên cột)
function svgBars({ vals, labels, tips, color = "var(--accent)", marks = null, markTips = null, line = false, h = 150, W = 640 }) {
  const L = 38, R = 8, T = marks ? 18 : 10, B = 22, n = vals.length;
  if (!n) return "";
  const pw = W - L - R, ph = h - T - B, top = niceMax(Math.max(...vals, 0));
  const y = (v) => T + ph - (v / top) * ph, slot = pw / n, x = (i) => L + slot * i;
  let g = "";
  for (const v of [0, top / 2, top]) {
    g += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" class="ch-grid"/>`
      + `<text x="${L - 6}" y="${y(v) + 4}" text-anchor="end" class="ch-ax">${fmt(Math.round(v))}</text>`;
  }
  labels.forEach((t, i) => { if (t) g += `<text x="${x(i) + slot / 2}" y="${h - 6}" text-anchor="middle" class="ch-ax">${esc(t)}</text>`; });
  if (line) {
    const pts = vals.map((v, i) => `${(x(i) + slot / 2).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
    g += `<polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
  } else {
    const bw = Math.min(56, Math.max(1, slot - 2)), rr = Math.min(4, bw / 2);
    vals.forEach((v, i) => {
      if (!v) return;
      const x0 = x(i) + (slot - bw) / 2, y0 = y(v), hh = T + ph - y0, r2 = Math.min(rr, hh);
      g += `<path d="M${x0},${T + ph}V${y0 + r2}Q${x0},${y0} ${x0 + r2},${y0}H${x0 + bw - r2}Q${x0 + bw},${y0} ${x0 + bw},${y0 + r2}V${T + ph}Z" fill="${color}"/>`;
    });
  }
  if (marks) marks.forEach((m, i) => {
    if (m) g += `<circle cx="${x(i) + slot / 2}" cy="${Math.max(6, y(vals[i]) - 8)}" r="4" class="ch-mark"><title>${esc(markTips[i])}</title></circle>`;
  });
  // vùng rê chuột: rộng hơn cột cho dễ trúng
  vals.forEach((v, i) => { g += `<rect x="${x(i)}" y="${T}" width="${slot}" height="${ph}" class="ch-hit"><title>${esc(tips[i])}</title></rect>`; });
  return `<svg class="ch" viewBox="0 0 ${W} ${h}" role="img">${g}</svg>`;
}
function clockAt(ts, m) { const d = new Date((ts + m * 60) * 1000); return `${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`; }
function timelineHtml(r) {
  const tl = r.timeline || [];
  if (tl.length < 2) return "";
  const step = tl.length > 120 ? 5 : tl.length > 60 ? 2 : 1, bins = [];
  for (let i = 0; i < tl.length; i += step) {
    const g = tl.slice(i, i + step);
    bins.push({ m: i, c: g.reduce((a, x) => a + x.c, 0), o: g.reduce((a, x) => a + x.o, 0), v: Math.max(...g.map((x) => x.v)) });
  }
  const when = (b) => (r.ts ? clockAt(r.ts, b.m) : `phút ${b.m}`) + (step > 1 ? ` (${step} phút)` : "");
  const every = Math.max(1, Math.ceil(bins.length / 7));
  const labels = bins.map((b, i) => (i % every ? "" : r.ts ? clockAt(r.ts, b.m) : `${b.m}'`));
  const unit = step > 1 ? `${step} phút` : "phút";
  let out = `<div class="rp-sec"><h3>💬 Bình luận mỗi ${unit} <span class="ch-legend"><i class="ch-dot"></i> có chốt đơn</span></h3>`
    + svgBars({ vals: bins.map((b) => b.c), labels, tips: bins.map((b) => `${when(b)}: ${b.c} bình luận`),
      marks: bins.map((b) => b.o), markTips: bins.map((b) => `${when(b)}: ${b.o} đơn chốt`) }) + `</div>`;
  if (bins.some((b) => b.v)) {
    out += `<div class="rp-sec"><h3>👀 Người xem</h3>`
      + svgBars({ vals: bins.map((b) => b.v), labels, tips: bins.map((b) => `${when(b)}: ${fmt(b.v)} người xem`), color: "var(--accent2)", line: true, h: 120 }) + `</div>`;
  }
  return out;
}

// ---------- báo cáo buổi live ----------
let lastReport = null, lastReview = "", reportSid = "";  // reportSid: "" = buổi đang chạy, khác = buổi trong lịch sử
function reportHtml(r, review) {
  const st = r.stats;
  const conv = st.comments ? ((st.orders / st.comments) * 100).toFixed(1) : "0";
  const tile = (label, v) => `<div class="stat"><div class="stat-label">${label}</div><div class="stat-val">${v}</div></div>`;
  const list = (items, fn, empty) => items.length ? `<ol>${items.map(fn).join("")}</ol>` : `<p class="hint">${empty}</p>`;
  return `
    <div class="hint">Bắt đầu ${esc(r.started)} · ${r.duration_min} phút</div>
    <div class="rp-grid">
      ${tile("Bình luận", fmt(st.comments))}${tile("Người bình luận", fmt(r.unique_commenters))}
      ${tile("Chốt đơn", fmt(st.orders))}${tile("Tỷ lệ chốt / bình luận", conv + "%")}
      ${tile("AI đã trả lời", fmt(st.replies))}${tile("Người xem cao nhất", fmt(r.peak_viewers))}
      ${tile("Quà", fmt(st.gifts))}${tile("Follow mới", fmt(st.follows))}
    </div>
    ${timelineHtml(r)}
    <div class="rp-cols">
      <div class="rp-sec"><h3>🛒 Chốt đơn (${r.orders.length})</h3>${list(r.orders, (o) => `<li>${esc(o.time)} · <b>${esc(o.name)}</b>${o.product ? " · " + esc(o.product) : ""}${(o.qty || 1) > 1 ? ` <b>x${o.qty}</b>` : ""}</li>`, "Chưa có đơn.")}</div>
      <div class="rp-sec"><h3>🔥 Sản phẩm được chốt nhiều</h3>${list(r.orders_by_product, ([n, c]) => `<li>${esc(n)}: <b>${c}</b> sản phẩm</li>`, "Chưa có dữ liệu (khách chưa gõ mã, và chưa bật Live tự động để biết món đang ghim).")}</div>
      <div class="rp-sec"><h3>💬 Khách tương tác nhiều nhất</h3>${list(r.top_commenters, ([n, c]) => `<li>${esc(n)}: ${c} bình luận</li>`, "Chưa có.")}</div>
      <div class="rp-sec"><h3>🎁 Khách tặng quà</h3>${list(r.top_gifters, ([n, d]) => `<li>${esc(n)}: ${d} kim cương</li>`, "Chưa có.")}</div>
      ${(r.engage || []).length ? `<div class="rp-sec"><h3>📣 Seeding (${r.engage.length} lần)</h3><p class="hint">${r.engage.slice(-8).map((x) => `${esc(x.t)} · ${esc(x.text)}`).join("<br>")}</p></div>` : ""}
      ${(r.giveaways || []).length ? `<div class="rp-sec"><h3>🎁 Minigame quay số (${r.giveaways.length})</h3><ol>${r.giveaways.map((g) => `<li>${esc(g.start)} · <b>${esc(g.prize)}</b>${g.keyword ? ` · từ khóa "${esc(g.keyword)}"` : ""} · ${g.count} người tham gia · ${g.why === "drawn" ? (g.winners.length ? `trúng: <b>${g.winners.map(esc).join(", ")}</b>` : "không có ai") : "đã hủy"}</li>`).join("")}</ol></div>` : ""}
      ${(r.flashes || []).length ? `<div class="rp-sec"><h3>⚡ Flash sale (${r.flashes.length})</h3><ol>${r.flashes.map((f) => `<li>${esc(f.start)} · <b>${esc(f.name)}</b> giá ${esc(f.price)}${f.old ? ` (gốc ${esc(f.old)})` : ""} · ${f.minutes} phút · chốt <b>${f.orders}</b></li>`).join("")}</ol></div>` : ""}
      <div class="rp-sec"><h3>⭐ Khách quen quay lại (${r.returning.length})</h3><p>${r.returning.map(esc).join(", ") || '<span class="hint">Chưa có.</span>'}</p></div>
      <div class="rp-sec"><h3>❓ Câu hỏi trong buổi (${r.questions.length})</h3>${list(r.questions.slice(-15), (q) => `<li>${esc(q)}</li>`, "Chưa có.")}</div>
    </div>
    ${review ? `<div class="rp-sec"><h3>🤖 AI nhận xét</h3><div class="rp-ai">${esc(review)}</div></div>` : ""}`;
}
async function openReport(sid) {
  if (typeof sid !== "string") sid = "";
  if (sid !== reportSid) lastReview = "";
  reportSid = sid;
  if (sid) {
    const r = await api.session_get(sid);
    if (!r.ok) { toast(r.error); return; }
    lastReport = r.report;
    lastReview = r.report.review || lastReview;
  } else {
    lastReport = await api.session_report();
  }
  $("#reportTitle").textContent = sid ? `📚 Buổi live ${lastReport.started}` : "📊 Báo cáo buổi live";
  $("#reportNew").classList.toggle("hidden", !!sid);
  $("#reportBody").innerHTML = reportHtml(lastReport, lastReview);
  $("#reportModal").classList.remove("hidden");
}
$("#btnReport").addEventListener("click", () => openReport(""));
$("#reportClose").addEventListener("click", () => $("#reportModal").classList.add("hidden"));
$("#reportModal").addEventListener("click", (e) => { if (e.target.id === "reportModal") $("#reportModal").classList.add("hidden"); });
$("#reportAi").addEventListener("click", async () => {
  const b = $("#reportAi");
  b.disabled = true; b.textContent = "AI đang phân tích...";
  const r = await api.review_session(reportSid);
  b.disabled = false; b.textContent = "🤖 AI nhận xét & gợi ý";
  if (!r.ok) { toast(r.error); return; }
  lastReview = r.text;
  await openReport(reportSid);
});
$("#reportSave").addEventListener("click", async () => {
  const css = [...document.styleSheets].map((sh) => { try { return [...sh.cssRules].map((c) => c.cssText).join("\n"); } catch { return ""; } }).join("\n");
  const doc = `<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>Báo cáo live ${esc(lastReport.started)}</title>
    <style>${css} body{overflow:auto;height:auto;padding:24px;max-width:960px;margin:auto} .modal-body{overflow:visible}</style></head>
    <body><h1>📊 Báo cáo buổi live</h1><div class="modal-body">${reportHtml(lastReport, lastReview)}</div></body></html>`;
  const r = await api.save_report(doc);
  log(`Đã lưu báo cáo: ${r.path}`, "success");
  toast("Đã lưu vào Documents\\LiveMate - Bao cao");
  api.open_path(r.path.replace(/[\\/][^\\/]+$/, ""));
});
$("#reportNew").addEventListener("click", async () => {
  if (!confirm("Bắt đầu phiên live mới? Số liệu hiện tại sẽ được đặt lại (nhớ Lưu báo cáo trước).")) return;
  await api.new_session();
  lastReview = "";
  await openReport("");
});


// ---------- lịch sử buổi live ----------
let hsItems = [], hsCurrent = "";
function hsDay(it) { const d = new Date(it.ts * 1000); return `${d.getDate()}/${d.getMonth() + 1}`; }
function hsRender() {
  const plat = $("#hsPlat").value;
  const items = hsItems.filter((it) => !plat || it.platform === plat);
  const done = items.filter((it) => it.id !== hsCurrent);
  const sum = (k) => done.reduce((a, it) => a + (it[k] || 0), 0);
  const best = done.reduce((b, it) => (!b || it.orders > b.orders ? it : b), null);
  const kpi = (v, label, cls = "") => `<div class="kpi"><div class="kpi-val ${cls}">${v}</div><div class="kpi-label">${label}</div></div>`;
  $("#hsKpis").innerHTML = kpi(fmt(done.length), "Buổi đã live", "c-pink")
    + kpi(done.length ? fmt(Math.round(sum("orders") / done.length)) : "—", "Đơn trung bình mỗi buổi", "c-green")
    + kpi(sum("comments") ? ((sum("orders") / sum("comments")) * 100).toFixed(1) + "%" : "—", "Tỷ lệ chốt / bình luận")
    + kpi(best && best.orders ? `${fmt(best.orders)} đơn` : "—", best && best.orders ? `Buổi tốt nhất: ${esc(best.started)}` : "Buổi tốt nhất", "c-cyan");
  const last = items.slice(0, 20).reverse();
  const every = Math.max(1, Math.ceil(last.length / 10));
  $("#hsTrend").innerHTML = last.length >= 2
    ? svgBars({ vals: last.map((it) => it.orders), labels: last.map((it, i) => (i % every ? "" : hsDay(it))),
      tips: last.map((it) => `${it.started} · ${PLAT_NAME[it.platform] || it.platform}: ${it.orders} đơn / ${it.comments} bình luận`), color: "var(--ok)", W: Math.max(640, $("#hsTrend").clientWidth || 0), h: 190 })
    : `<p class="hint">Cần ít nhất 2 buổi live để vẽ biểu đồ.</p>`;
  $("#hsEmpty").classList.toggle("hidden", items.length > 0);
  $("#hsTable").innerHTML = !items.length ? "" : `<thead><tr><th>Bắt đầu</th><th>Sàn</th><th class="n">Phút</th><th class="n">Bình luận</th>
    <th class="n">Chốt đơn</th><th class="n">Tỷ lệ</th><th class="n">Xem cao nhất</th><th>Bán chạy nhất</th><th></th></tr></thead><tbody>`
    + items.map((it) => {
      const now = it.id === hsCurrent;
      return `<tr data-sid="${esc(it.id)}"><td>${esc(it.started)}${now ? ' <span class="hs-now">đang chạy</span>' : ""}</td>
        <td>${esc(PLAT_NAME[it.platform] || it.platform || "—")}</td><td class="n">${fmt(it.duration_min)}</td><td class="n">${fmt(it.comments)}</td>
        <td class="n"><b>${fmt(it.orders)}</b></td><td class="n">${it.comments ? ((it.orders / it.comments) * 100).toFixed(1) + "%" : "—"}</td>
        <td class="n">${it.peak_viewers ? fmt(it.peak_viewers) : "—"}</td><td>${esc(it.top_product || "—")}</td>
        <td class="hs-acts"><button class="btn sm" data-hs-open type="button">Xem</button>${now ? "" : '<button class="btn sm ghost" data-hs-del type="button" title="Xóa buổi này">🗑</button>'}</td></tr>`;
    }).join("") + "</tbody>";
}
async function hsLoad() {
  if (!api) return;
  const r = await api.sessions_list();
  hsItems = r.items; hsCurrent = r.current;
  hsRender();
}
$("#hsRefresh").addEventListener("click", hsLoad);
$("#hsPlat").addEventListener("change", hsRender);
$("#hsTable").addEventListener("click", async (e) => {
  const row = e.target.closest("tr[data-sid]");
  if (!row) return;
  const sid = row.dataset.sid;
  if (e.target.closest("[data-hs-open]")) openReport(sid === hsCurrent ? "" : sid);
  else if (e.target.closest("[data-hs-del]")) {
    if (!confirm("Xóa buổi live này khỏi lịch sử? Không lấy lại được.")) return;
    const r = await api.session_delete(sid);
    if (!r.ok) { toast(r.error || "Không xóa được"); return; }
    hsLoad();
  }
});
$$('[data-page="history"]').forEach((b) => b.addEventListener("click", hsLoad));

// ---------- mồi tương tác ----------
function spRow(p) {
  return `<div class="sp-row"><input type="checkbox" class="sp-on"${p.on ? " checked" : ""} title="Bật câu này">
    <input class="sp-text" value="${esc(p.text || "")}" maxlength="300" placeholder="Nội dung bình luận của shop">
    <label class="sp-every">mỗi <input type="number" class="sp-min" min="1" max="120" value="${Number(p.every) || 10}"> phút</label>
    <button class="btn sm" type="button" data-sp-send title="Gửi câu này ngay">Gửi</button>
    <button class="btn sm ghost" type="button" data-sp-del title="Xóa">✕</button></div>`;
}
function spRender(list) { $("#spList").innerHTML = list.map(spRow).join("") || '<p class="hint">Chưa có câu nào.</p>'; }
function spRead() {
  return [...$$("#spList .sp-row")].map((r) => ({ text: r.querySelector(".sp-text").value.trim(), every: Number(r.querySelector(".sp-min").value) || 10,
    on: r.querySelector(".sp-on").checked })).filter((p) => p.text);
}
$("#spAdd").addEventListener("click", () => {
  if (!$("#spList .sp-row")) $("#spList").innerHTML = "";
  $("#spList").insertAdjacentHTML("beforeend", spRow({ text: "", every: 10, on: true }));
  $("#spList .sp-row:last-child .sp-text").focus();
});
async function spSend(text) {
  const r = await api.shop_post_now(text);
  if (!r.ok) { toast(r.error); return false; }
  toast("Đang gõ vào khung chat…");
  setTimeout(egLoad, 2500);
  return true;
}
$("#spList").addEventListener("click", (e) => {
  const row = e.target.closest(".sp-row");
  if (!row) return;
  if (e.target.closest("[data-sp-del]")) { row.remove(); if (!$("#spList .sp-row")) spRender([]); }
  else if (e.target.closest("[data-sp-send]")) spSend(row.querySelector(".sp-text").value);
});
$("#spQuick").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (await spSend($("#spQuickText").value)) $("#spQuickText").value = "";
});
const EG_HOW = { voice: "🎙 Người dẫn hỏi", "voice+post": "🎙 Hỏi + 💬 gõ chat", shop: "💬 Shop đăng" };
function egRender(st) {
  if (!st) return;
  const pill = (ok, t) => `<span class="eg-pill ${ok ? "ok" : ""}">${ok ? "●" : "○"} ${t}</span>`;
  const q = st.quiet;
  $("#egStatus").innerHTML = pill(st.live, st.live ? "Đang live" : "Chưa live (bật Live tự động hoặc kết nối sàn)")
    + pill(st.browser, st.browser ? "Trình duyệt app đang mở" : "Trình duyệt app chưa mở")
    + pill(st.box, st.box ? "Đã dạy ô bình luận" : "Chưa dạy ô bình luận")
    + `<span class="eg-pill">💬 Bình luận gần nhất: ${q < 60 ? q + " giây" : Math.floor(q / 60) + " phút"} trước</span>`;
  $("#spState").textContent = st.browser && st.box ? "sẵn sàng gõ" : "chưa gõ được";
  chRender(st.channels);
  const log = st.log || [];
  $("#egEmpty").classList.toggle("hidden", log.length > 0);
  $("#egLog").innerHTML = !log.length ? "" : `<thead><tr><th>Giờ</th><th>Kiểu</th><th>Nội dung</th><th class="n">Khách bình luận sau đó</th><th></th></tr></thead><tbody>`
    + log.map((x) => {
      const mine = x.how === "shop";
      const chan = x.chan ? Object.entries(x.chan).map(([p, r]) => `${(CH_META[p] || ["", p])[1]}: ${r === "ok" ? "✓" : "✕ " + r}`).join(" · ") : "";
      const status = x.ok === null ? '<span class="hint">đang gõ…</span>'
        : x.ok === false ? `<span class="eg-err" title="${esc(chan || x.error || "")}">✕ không gõ được</span>`
        : x.error ? `<span class="eg-err" title="${esc(chan)}">⚠ lỗi một kênh</span>` : chan ? `<span class="hint" title="${esc(chan)}">✓ ${Object.keys(x.chan).length} kênh</span>` : "";
      return `<tr><td>${esc(x.t)}</td><td>${EG_HOW[x.how] || x.how}</td><td>${esc(x.text)}</td>
        <td class="n">${mine ? '<span class="hint">—</span>' : `<b class="${x.replies ? "eg-good" : ""}">${x.replies}</b>`}</td><td>${status}</td></tr>`;
    }).join("") + "</tbody>";
}
const CH_META = { tiktok: ["🎵", "TikTok"], shopee: ["🧡", "Shopee"], facebook: ["📘", "Facebook"] };
function chRender(list) {
  const box = $("#chList");
  if (!list || box.dataset.busy) return;
  const on = list.filter((c) => c.on);
  $("#chSum").textContent = on.length ? `đăng trên ${on.length} kênh · ${on.filter((c) => c.open).length} cửa sổ đang mở` : "chưa bật kênh nào";
  box.innerHTML = list.map((c) => {
    const [ico, nm] = CH_META[c.plat] || ["", c.plat];
    const login = c.logged === true ? `<span class="lc-ok">Đã đăng nhập</span>${c.name ? " · " + esc(c.name) : ""}`
      : c.logged === false ? '<span class="lc-no">Chưa đăng nhập</span>' : '<span class="hint">chưa kiểm tra</span>';
    const last = c.last ? (c.last.ok ? `<span class="eg-good">✓ đăng lúc ${esc(c.last.t)}</span>` : `<span class="eg-err">✕ ${esc(c.last.t)}: ${esc(c.last.error)}</span>`) : "";
    return `<div class="ch-row ${c.on ? "on" : ""}" data-ch="${c.plat}">
      <div class="ch-name"><span class="lc-ico">${ico}</span><b>${nm}</b></div>
      <div class="ch-info">${login}
        <span class="ch-tag ${c.open ? "ok" : ""}">${c.open ? "● cửa sổ đang mở" + (c.main ? " (trình duyệt chính)" : "") : "○ cửa sổ đóng"}</span>
        <span class="ch-tag ${c.box ? "ok" : ""}">${c.box ? "● đã dạy ô bình luận" : "○ chưa dạy ô bình luận"}</span>
        ${last ? `<div class="ch-last">${last}</div>` : ""}</div>
      <label class="ch-on"><input type="checkbox" data-ch-on ${c.on ? "checked" : ""}> Đăng ở kênh này</label>
      <div class="ch-acts">
        <button class="btn sm ${c.logged ? "ghost" : "primary"}" data-ch-act="login" type="button">🔑 Đăng nhập</button>
        <button class="btn sm ghost" data-ch-act="live" type="button">🌐 Mở trang live</button>
        <button class="btn sm ghost" data-ch-act="teach" type="button" ${c.open ? "" : "disabled"}>✍ Dạy ô bình luận</button>
        <button class="btn sm ghost" data-ch-act="test" type="button" ${c.open ? "" : "disabled"}>🧪 Đăng thử</button>
        <button class="btn sm ghost" data-ch-act="check" type="button">↻</button>
        ${c.open && !c.main ? '<button class="btn sm ghost" data-ch-act="close" type="button" title="Đóng cửa sổ">✕</button>' : ""}
      </div></div>`;
  }).join("");
}
$("#chList").addEventListener("change", async (e) => {
  const cb = e.target.closest("[data-ch-on]");
  if (!cb) return;
  const map = { ...(settings.shop_channels || {}) };
  map[cb.closest(".ch-row").dataset.ch] = cb.checked;
  settings = await api.save_settings({ shop_channels: map });
  egLoad();
});
$("#chList").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-ch-act]");
  if (!b) return;
  const p = b.closest(".ch-row").dataset.ch, act = b.dataset.chAct, nm = (CH_META[p] || ["", p])[1], box = $("#chList");
  box.dataset.busy = "1"; b.disabled = true;
  try {
    if (act === "login" || act === "live") {
      await save();
      const r = await api.channel_open(p, act);
      toast(!r.ok ? r.error : act === "login" ? `Đã mở trang đăng nhập ${nm}. Đăng nhập nick shop xong thì bấm ↻` : `Đã mở trang live ${nm}`);
    } else if (act === "teach") {
      toast(`Bấm vào ô bình luận trên cửa sổ ${nm}…`);
      const r = await api.channel_teach(p);
      if (r.ok) settings = r.settings;
      toast(r.ok ? `Đã nhớ ô bình luận của ${nm}` : r.error);
    } else if (act === "test") {
      const r = await api.channel_test(p, "");
      toast(r.ok ? `Đã đăng thử trên ${nm}` : `${nm}: ${r.error}`);
    } else if (act === "check") {
      const r = await api.channel_check(p);
      if (r.ok) settings = r.settings;
      else toast(r.error);
    } else if (act === "close") {
      await api.channel_close(p);
    }
  } finally { delete box.dataset.busy; b.disabled = false; }
  egLoad();
});
async function egLoad() { if (api) egRender(await api.engage_state()); }
setInterval(() => { if ($("#page-engage").classList.contains("active")) egLoad(); }, 3000);
$$('[data-page="engage"]').forEach((b) => b.addEventListener("click", egLoad));
$("#egNow").addEventListener("click", async () => {
  await save();  // dùng đúng câu đang sửa
  const r = await api.engage_now();
  if (!r.ok) { toast(r.error); return; }
  toast("📣 " + r.text);
  egLoad();
});
$("#egAi").addEventListener("click", async () => {
  const b = $("#egAi");
  b.disabled = true; $("#egAiNote").textContent = "AI đang viết…";
  try {
    const r = await api.engage_ai_lines();
    if (!r.ok) { $("#egAiNote").textContent = r.error; return; }
    const cur = $("#engageLines").value.split("\n").map((s) => s.trim()).filter(Boolean);
    const add = r.lines.filter((l) => !cur.includes(l));
    $("#engageLines").value = [...cur, ...add].join("\n");
    $("#engageLines").dispatchEvent(new Event("input", { bubbles: true }));
    $("#egAiNote").textContent = `Đã thêm ${add.length} câu. Đọc lại, sửa cho hợp shop rồi bấm Lưu.`;
  } finally { b.disabled = false; }
});

// ---------- khách hàng ----------
let cuItems = [], cuFilter = "";
const cuFold = (t) => String(t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d").replace(/Đ/g, "d").toLowerCase();
const CU_TAG = { "": "—", vip: "⭐ VIP", bom: "⚠ Bom hàng" };
function cuDay(ts) { if (!ts) return "—"; const d = new Date(ts * 1000); return `${d.getDate()}/${d.getMonth() + 1}/${d.getFullYear()}`; }
function cuRender() {
  const q = cuFold($("#cuSearch").value.trim());
  const buyers = cuItems.filter((c) => c.orders);
  const kpi = (v, label, cls = "") => `<div class="kpi"><div class="kpi-val ${cls}">${v}</div><div class="kpi-label">${label}</div></div>`;
  const repeat = buyers.filter((c) => c.sessions >= 2).length;
  $("#cuKpis").innerHTML = kpi(fmt(buyers.length), "Khách đã chốt đơn", "c-pink")
    + kpi(buyers.length ? `${Math.round((repeat / buyers.length) * 100)}%` : "—", `Khách mua lại (${fmt(repeat)} người)`, "c-green")
    + kpi(fmt(cuItems.filter((c) => c.tag === "vip").length), "Khách VIP", "c-cyan")
    + kpi(fmt(cuItems.filter((c) => c.tag === "bom").length), "Khách bom hàng");
  const list = cuItems.filter((c) => (!cuFilter || (cuFilter === "repeat" ? c.sessions >= 2 : c.tag === cuFilter))
    && (!q || cuFold(c.name).includes(q) || c.products.some(([n]) => cuFold(n).includes(q))));
  $("#cuEmpty").classList.toggle("hidden", cuItems.length > 0);
  $("#cuTable").innerHTML = !list.length ? (cuItems.length ? '<tbody><tr><td class="hint">Không có khách nào khớp.</td></tr></tbody>' : "")
    : `<thead><tr><th>Khách</th><th>Sàn</th><th class="n">Đơn</th><th class="n">Món</th><th class="n">Buổi</th><th>Mua gần nhất</th>
      <th>Hay mua</th><th>Nhãn</th><th>Ghi chú</th></tr></thead><tbody>`
    + list.slice(0, 500).map((c) => `<tr data-cu="${esc(c.name)}" class="${c.tag ? "cu-" + c.tag : ""}">
        <td><b>${esc(c.name)}</b></td><td>${esc(c.platforms.map((p) => PLAT_NAME[p] || p).join(", ") || "—")}</td>
        <td class="n">${fmt(c.orders)}</td><td class="n">${fmt(c.items)}</td><td class="n">${fmt(c.sessions)}</td>
        <td>${cuDay(c.last)}${c.last_product ? `<div class="hint">${esc(c.last_product)}</div>` : ""}</td>
        <td class="cu-prods" title="${esc(c.products.map(([n, k]) => `${n} x${k}`).join("\n"))}">${esc(c.products.slice(0, 3).map(([n, k]) => `${n} x${k}`).join(", ") || "—")}${c.products.length > 3 ? ` +${c.products.length - 3}` : ""}</td>
        <td><select data-cu-tag>${Object.entries(CU_TAG).map(([v, l]) => `<option value="${v}"${v === c.tag ? " selected" : ""}>${l}</option>`).join("")}</select></td>
        <td><input data-cu-note value="${esc(c.note)}" placeholder="vd: hẹn lấy 2 lần không nhận" maxlength="300"></td></tr>`).join("")
    + "</tbody>";
}
async function cuLoad() {
  if (!api) return;
  const r = await api.customers_list();
  cuItems = r.items || [];
  cuRender();
}
async function cuSave(row) {
  const name = row.dataset.cu, tag = row.querySelector("[data-cu-tag]").value, note = row.querySelector("[data-cu-note]").value;
  const r = await api.customer_tag(name, tag, note);
  if (!r.ok) { toast(r.error || "Không lưu được"); return; }
  const c = cuItems.find((x) => x.name === name);
  if (c) { c.tag = tag; c.note = note; }
  row.className = tag ? "cu-" + tag : "";
  toast(`Đã lưu: ${name}`);
}
$("#cuTable").addEventListener("change", (e) => { const row = e.target.closest("tr[data-cu]"); if (row) cuSave(row); });
$("#cuSearch").addEventListener("input", cuRender);
$("#cuChips").addEventListener("click", (e) => {
  const b = e.target.closest("[data-cu-f]");
  if (!b) return;
  cuFilter = b.dataset.cuF;
  $$("#cuChips .cu-chip").forEach((x) => x.classList.toggle("on", x === b));
  cuRender();
});
$("#cuAdd").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = $("#cuAddName").value.trim();
  if (!name) return;
  const old = cuItems.find((x) => cuFold(x.name) === cuFold(name));
  const r = await api.customer_tag(name, "bom", old ? old.note : "");
  if (!r.ok) { toast(r.error || "Không lưu được"); return; }
  $("#cuAddName").value = "";
  toast(`Đã đánh dấu bom hàng: ${name}`);
  cuLoad();
});
$("#cuRefresh").addEventListener("click", cuLoad);
$("#cuExport").addEventListener("click", async () => {
  const r = await api.export_customers();
  if (!r.ok) { toast(r.error || "Không xuất được"); return; }
  log(`Đã xuất ${r.count} khách: ${r.path}`, "success");
  toast("Đã lưu vào Documents\\LiveMate - Bao cao");
  api.open_path(r.path.replace(/[\\/][^\\/]+$/, ""));
});
$$('[data-page="customers"]').forEach((b) => b.addEventListener("click", cuLoad));

// ---------- tự ghim sản phẩm trên sàn ----------
function renderPinTaught() {
  const hosts = Object.keys(settings.pin_selectors || {});
  $("#pinTaught").textContent = hosts.length ? "Đã dạy nút Ghim: " + hosts.join(", ") : "Chưa dạy nút Ghim cho trang nào.";
}
$("#pinTeach").addEventListener("click", async () => {
  const tab = $("#webTab").value;
  if (!tab) { toast("Mở trình duyệt và chọn tab trang quản lý live trước"); return; }
  const b = $("#pinTeach");
  b.disabled = true; b.textContent = "Đang chờ bạn bấm nút Ghim trên trình duyệt...";
  const r = await api.teach_pin(tab);
  b.disabled = false; b.textContent = "📌 Dạy nút Ghim";
  if (!r.ok) { toast(r.error); return; }
  settings = r.settings;
  renderPinTaught();
  toast(`Đã học nút Ghim (${r.cfg.count} sản phẩm trên trang)`);
});
$("#pinTest").addEventListener("click", async () => {
  const r = await api.test_platform_pin();
  if (r.ok) toast("Đã bấm Ghim: " + r.matched); else toast(r.error);
});
$("[data-key=auto_pin_platform]").addEventListener("change", save);

// ---------- xuất đơn hàng ----------
$("#reportCsv").addEventListener("click", async () => {
  const r = await api.export_orders(reportSid);
  if (!r.ok) { toast(r.error); return; }
  toast(`Đã xuất ${r.count} đơn`);
  log(`Đã xuất đơn hàng: ${r.path}`, "success");
  api.open_path(r.path.replace(/[\\/][^\\/]+$/, ""));
});

// ---------- avatar ----------
$$(".pickAv").forEach((b) => b.addEventListener("click", async () => {
  const r = await api.pick_image();
  if (r && r.ok) { $(`[data-key=${b.dataset.target}]`).value = r.value; await save(); }
  else if (r && r.error) toast(r.error);
}));
$("[data-key=avatar_bounce]").addEventListener("input", (e) => ($("#bounceVal").textContent = e.target.value));
$("[data-key=avatar_bounce]").addEventListener("change", save);

// ---------- cấu hình máy (quét khi mở app) ----------
async function hwShow() {
  // không xếp hạng máy: mọi máy cùng chế độ kịch bản dựng sẵn; chỉ báo khi thiếu card hoặc ổ sắp đầy
  let h;
  try { h = await api.hw_scan(); } catch (e) { return; }
  if (!h) return;
  const lowDisk = h.disk_free_gb != null && h.disk_free_gb < 15;
  if (h.tier !== "none" && !lowDisk) return;
  const b = $("#hwBanner");
  b.className = "hw-banner t-" + (h.tier === "none" ? "none" : "render");
  $("#hwIco").textContent = h.tier === "none" ? "⚪" : "💾";
  $("#hwTitle").textContent = h.tier === "none" ? h.title : "Ổ cứng sắp đầy";
  $("#hwMsg").textContent = h.tier === "none" ? h.message : "Avatar cần chỗ trống để lưu các đoạn kịch bản đã dựng — dọn bớt ổ đĩa.";
  $("#hwSpec").textContent = [h.gpu ? `${h.gpu} ${h.vram_gb}GB` : "Không có card NVIDIA",
    h.disk_free_gb != null ? `ổ trống ${h.disk_free_gb}GB` : ""].filter(Boolean).join(" · ");
  const tag = h.tier + "|" + (lowDisk ? "disk" : "");
  let hidden = false;
  try { hidden = localStorage.getItem("hwHidden2") === tag; } catch (e) { /* bỏ qua */ }
  if (!hidden) b.classList.remove("hidden");
  $("#hwClose").onclick = () => {
    b.classList.add("hidden");
    try { localStorage.setItem("hwHidden2", tag); } catch (e) { /* bỏ qua */ }
  };
}


// ---------- giọng đọc: offline có sẵn / nhân bản ----------
let voicesKey = "";
function renderVoices(list) {
  const key = JSON.stringify(list);
  if (key === voicesKey) return;  // không đổi -> không vẽ lại (tránh đóng ô chọn đang mở)
  voicesKey = key;
  const groups = { custom: "Giọng nhân bản của bạn", vieneu: "Giọng offline có sẵn (dùng bán hàng được)" };
  const html = ["custom", "vieneu"].map((g) => {
    const items = list.filter((v) => (v.group || "vieneu") === g);
    return items.length ? `<optgroup label="${esc(groups[g])}">` + items.map((v) => `<option value="${esc(v.id)}">${esc(v.label)}</option>`).join("") + "</optgroup>" : "";
  }).join("");
  const sel = $("#voiceSelect");
  const cur = sel.value || (settings && settings.voice);
  for (const s of [sel, $("#pgVoice")]) { if (!s) continue; s.innerHTML = html; if (cur) s.value = cur; }
  const cur2 = $("#voice2Select").value || (settings && settings.voice2) || "";
  for (const s2 of [$("#voice2Select"), $("#vmVoice2")]) {
    if (!s2) continue;
    s2.innerHTML = '<option value="">— chọn giọng người phụ live —</option>' + html;
    s2.value = cur2;
  }
  vmNowRender();
}
function vmNowRender() {
  const sel = $("#voiceSelect"), box = $("#vmNow");
  if (!sel || !box) return;
  const o = sel.selectedOptions[0];
  const p = Number($("[data-key=voice_pitch]").value) || 0, r = Number($("[data-key=rate]").value) || 0;
  const d = (settings.voice_designs || []).find((x) => x.voice === sel.value && x.pitch === p && x.rate === r);
  box.innerHTML = o ? `<span class="ok">✓ Đang dùng:</span> <b>${esc(d ? d.name : o.textContent)}</b>`
    + ` <span class="hint">${p || r ? `· cao độ ${p > 0 ? "+" : ""}${p} Hz · tốc độ ${r > 0 ? "+" : ""}${r}% ` : ""}· chạy trên máy</span>` : "";
}
document.addEventListener("change", (e) => { if (e.target.closest && e.target.closest("#page-voice")) setTimeout(vmNowRender, 0); });
function vcRender(st) {
  if (!st) return;
  $("#vcInstall").style.display = st.installed ? "none" : "";
  $("#vcStatus").textContent = !st.installed ? "⚠ Chưa cài gói giọng offline (~1.5GB, không cần card đồ họa) — bấm Cài gói giọng offline."
    : st.running ? `✅ Giọng offline đang chạy${st.rtf ? ` · mất ${st.rtf} giây để tạo 1 giây giọng` : ""}.` : "Giọng offline tự bật khi cần.";
  const cs = st.custom || [];
  $("#vcCount").textContent = cs.length;
  const cur = settings.voice, cur2 = settings.voice2;
  $("#vcList").innerHTML = cs.length ? cs.map((v, i) => `
    <div class="vc-item ${v.id === cur ? "on" : ""}">
      <span class="vc-n">${i + 1}</span>
      <span class="vc-ic">🎙️</span>
      <div class="vc-info">
        <b>${esc(v.label)}</b>${v.id === cur ? ' <span class="tagx ok">giọng chính</span>' : ""}${v.id === cur2 ? ' <span class="tagx src">người phụ</span>' : ""}
        <div class="hint">${v.source_kind === "avatar_video" ? "từ video avatar" : "từ file mẫu"} · độ giống ${v.similarity != null ? Math.round(v.similarity * 100) + "%" : "?"}${v.created ? " · " + esc(v.created) : ""}</div>
        ${(v.problems || []).length ? `<div class="hint warn-t">⚠ ${esc(v.problems.join(" "))}</div>` : ""}
      </div>
      <div class="vc-act">
        <button class="btn sm ghost" data-vplay="${esc(v.id)}" type="button" title="Nghe câu mẫu">▶</button>
        <button class="btn sm" data-vuse="${esc(v.id)}" type="button">Dùng</button>
        <button class="btn sm ghost" data-vuse2="${esc(v.id)}" type="button">Người phụ</button>
        <button class="btn sm danger-o" data-vdel="${esc(v.id)}" type="button">Xóa</button>
      </div>
    </div>`).join("") : `<p class="hint">Chưa có giọng nhân bản. Chọn file giọng mẫu ở bên trái để tạo.</p>`;
  $$("[data-vplay]").forEach((b) => (b.onclick = () => api.voice_play_sample(b.dataset.vplay)));
  $$("[data-vuse]").forEach((b) => (b.onclick = async () => { $$("[data-key=voice]").forEach((x) => (x.value = b.dataset.vuse)); await save(); vcPoll(); vmNowRender(); toast("Đã chọn làm giọng chính — bấm 🎧 Nghe thử giọng chính."); }));
  $$("[data-vuse2]").forEach((b) => (b.onclick = async () => { $$("[data-key=voice2]").forEach((x) => (x.value = b.dataset.vuse2)); await save(); vcPoll(); toast("Đã chọn làm giọng người phụ live."); }));
  $$("[data-vdel]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Xóa giọng nhân bản này?")) return;
    const r = await api.voice_delete(b.dataset.vdel);
    if (r.settings) settings = r.settings;
    $$("[data-key=voice]").forEach((x) => (x.value = settings.voice));
    renderVoices(r.voices); vcPoll();
  }));
}
let vcBusy = false;
async function vcPoll() {
  if (vcBusy) return;
  try { const st = await api.voice_status(); renderVoices(st.voices); vcRender(st); } catch (e) { /* bỏ qua */ }
}
async function vcEnroll(source) {
  const name = $("#vcName").value.trim();
  if (!name) return toast("Đặt tên cho giọng trước.");
  if (!$("#vcAgree").checked) return toast("Cần tích xác nhận quyền dùng giọng.");
  vcBusy = true;
  $("#vcStatus").textContent = "⏳ Đang phân tích và nhân bản giọng (lần đầu ~1 phút)...";
  $("#vcFromFile").disabled = $("#vcFromAvatar").disabled = true;
  try {
    const r = await api.voice_enroll(source, name, true, "file");
    if (!r || !r.ok) { toast((r && r.error) || "Lỗi nhân bản giọng"); $("#vcStatus").textContent = "⚠ " + ((r && r.error) || "Lỗi"); return; }
    renderVoices(r.voices);
    $$("[data-key=voice]").forEach((x) => (x.value = r.id)); await save();
    toast(`Đã tạo giọng "${r.name}" (độ giống ${Math.round(r.similarity * 100)}%) và chọn làm giọng đọc.`);
    $("#vcName").value = "";
    api.voice_play_sample(r.id);
  } finally {
    vcBusy = false;
    $("#vcFromFile").disabled = $("#vcFromAvatar").disabled = false;
    vcPoll();
  }
}
$("#vcFromFile").addEventListener("click", async () => {
  const f = await api.pick_file("voice");
  if (f && f.ok) vcEnroll(f.value);
});
$("#vcFromAvatar").addEventListener("click", () => vcEnroll("avatar"));
$("#vcInstall").addEventListener("click", async () => {
  const r = await api.voice_install();
  toast(r && r.ok ? "Đã mở trình cài gói giọng (~1.5GB, 5–10 phút). Cài xong mở lại app." : (r && r.error) || "Lỗi");
});
setInterval(() => { if (api && $("#vcStatus").offsetParent) vcPoll(); }, 5000);
$("#vcRefresh").addEventListener("click", () => { voicesKey = ""; vcPoll(); });

// ---------- avatar người thật ----------
$$(".pickFile").forEach((b) => b.addEventListener("click", async () => {
  const r = await api.pick_file(b.dataset.kind);
  if (r && r.ok) {
    $(`[data-key=${b.dataset.target}]`).value = r.value;
    await save();
    if (b.dataset.target === "avatar_real_video") {  // chọn video mới -> tự kiểm tra luôn
      const c = await api.avatar_check_video(r.value);
      if (c && c.ok) { atShown = 0; atPoll(); }
    }
  }
}));
function arRender(st) {
  const el = $("#arStatus"), img = $("#arPreview");
  if (!st) return;
  arExtra(st);
  if (st.running) {
    const state = { idle: "đang nghỉ", speaking: "đang nói", rendering: "đang dựng" }[st.state] || st.state || "";
    const pk = st.picked ? ` · dùng đoạn đẹp nhất giây ${Math.round(st.picked.start)}–${Math.round(st.picked.end)} của video gốc` : "";
    el.textContent = `✅ Đang chạy (${state}) · dựng ${st.gen_fps ?? "?"} khung/giây · đã dựng sẵn ${st.cache_items ?? 0} câu · đã nói ${st.spoken ?? 0} · camera: ${st.vcam || "không mở được (cài OBS Studio)"}${pk}`;
    if (img.style.display === "none") { img.src = st.preview; img.style.display = "block"; $("#avStageEmpty").style.display = "none"; }
  } else {
    img.style.display = "none";
    img.src = "";
    $("#avStageEmpty").style.display = "";
    el.textContent = st.want ? "⏳ Đang khởi động... (lần đầu với video mới mất vài phút)"
      : (st.problems && st.problems.length ? "⚠ " + st.problems.join(" ") : "Chưa chạy.");
  }
}
async function arPoll() {
  try { arRender(await api.avatar_real_status()); } catch (e) { /* bỏ qua */ }
}
$("#arStart").addEventListener("click", async () => {
  await save();
  const r = await api.avatar_real_start();
  if (r && !r.ok) toast(r.error); else toast("Đang khởi động avatar người thật...");
  arPoll();
});
$("#arStop").addEventListener("click", async () => { await api.avatar_real_stop(); arPoll(); });
$("#arPre").addEventListener("click", async () => {
  const r = await api.avatar_real_prerender();
  toast(r && r.ok ? `Đang dựng sẵn ${r.count} câu kịch bản (chạy nền).` : (r && r.error) || "Lỗi");
});
setInterval(() => { if (api && $("#page-avatar").classList.contains("active")) arPoll(); }, 3000);
// ---------- công cụ avatar: kiểm tra video, tự chấm khẩu hình, gói train ----------
let atShown = 0, atTimer = null, tpVideos = [];
function atCheckHtml(r) {
  const checks = r.checks || [];
  const tag = { avatar: "làm avatar", train: "để train", both: "" };
  const v = (ok, t) => `<span>${ok ? "✅" : "⚠"} ${t}</span>`;
  return `<div class="chk-verdict">${v(r.ok_avatar, r.ok_avatar ? "Dùng tốt làm mặt avatar" : "Làm mặt avatar: nên sửa")}`
    + `${v(r.ok_train, r.ok_train ? "Đủ chuẩn để train riêng" : "Chưa đủ chuẩn để train riêng")}</div>`
    + `<ul class="chk-list">` + checks.map((c) => `<li><span class="chk-ico">${c.ok ? "✅" : "⚠"}</span>`
      + `<span class="chk-main">${esc(c.label)}: ${esc(c.detail)}${c.ok ? "" : `<br><span class="chk-fix">→ ${esc(c.fix)}</span>`}</span>`
      + `<span class="chk-tag">${tag[c.use || "both"] || ""}</span></li>`).join("") + `</ul>`;
}
function atSelftestHtml(r) {
  const fmt = (x) => (x == null ? "—" : Math.abs(x) >= 10 ? Math.round(x) : Number(x).toFixed(2));
  return `<div class="chk-verdict"><span>🎯 ${r.passed}/${r.measured} tiêu chí đạt</span></div>`
    + `<ul class="chk-list">` + (r.lips || []).map((c) => `<li><span class="chk-ico">${c.pass == null ? "—" : c.pass ? "✅" : "⚠"}</span>`
      + `<span class="chk-main">${esc(c.label)}: ${fmt(c.value)} <span class="chk-tag">(${esc(c.rule || "")})</span></span></li>`).join("") + `</ul>`
    + `<div class="inline"><button class="btn sm" data-open="${esc(r.report)}" type="button">📄 Xem báo cáo đầy đủ</button>`
    + `<button class="btn sm ghost" data-open="${esc(r.folder)}" type="button">📂 Thư mục (có video câu thử)</button></div>`
    + `<p class="hint">Môi khép b/p/m chưa đạt thường do mô hình gốc chưa quen khuôn miệng người này → train riêng (mục bên dưới) sẽ cải thiện rõ nhất.</p>`;
}
function vipHtml(r) {
  const b = r.before, a = r.after;
  const mark = (c) => (!c || c.pass == null ? "—" : c.pass ? "✅" : "⚠");
  const rows = b && a ? (b.lips || []).map((x, i) => `<li><span class="chk-main">${esc(x.label)}</span><span class="chk-tag">gốc ${mark(x)} → riêng ${mark((a.lips || [])[i])}</span></li>`).join("") : "";
  return `<p>✅ Đã cài <b>${esc(r.name || "")}</b>${r.person ? ` (người dẫn: ${esc(r.person)})` : ""} và chuyển sang avatar này.`
    + `${r.restart ? " Bấm ⏹ Dừng rồi ▶ Khởi động avatar để nạp mô hình mới." : " Bấm ▶ Khởi động avatar để dùng."}</p>`
    + (b && a ? `<div class="chk-verdict"><span>🎯 Khẩu hình: mô hình gốc ${b.passed}/${b.measured} → train riêng ${a.passed}/${a.measured} tiêu chí đạt</span></div><ul class="chk-list">${rows}</ul>` : "")
    + `<div class="inline">${r.compare ? `<button class="btn sm" data-open="${esc(r.compare)}" type="button">▶ Video so sánh (trái gốc · phải riêng)</button>` : ""}`
    + `<button class="btn sm ghost" data-open="${esc(r.folder)}" type="button">📂 Thư mục avatar</button></div>`;
}
function atPackHtml(r) {
  return `<p class="hint">✅ Đã tạo gói train <b>${esc(r.name)}</b> (${r.videos} video, ${r.size_mb} MB). Mở file HUONG_DAN.txt trong gói để làm theo.</p>`
    + `<div class="inline"><button class="btn sm" data-open="${esc(r.folder)}" type="button">📂 Mở thư mục chứa gói</button></div>`;
}
async function atPoll() {
  let st;
  try { st = await api.avatar_tool_status(); } catch (e) { return; }
  if (!st || !st.kind) return;
  const name = { check: "Kiểm tra video", selftest: "Tự chấm khẩu hình", pack: "Tạo gói train", train: "Train trên máy này", export: "Xuất video", import: "Nhập avatar độc quyền" }[st.kind] || "";
  const out = st.kind === "pack" ? $("#tpList") : st.kind === "import" ? $("#vipOut") : $("#atStatus");
  if (st.running) {
    out.textContent = `⏳ ${name}: ${st.step || "đang chạy..."}`;
    clearTimeout(atTimer);
    atTimer = setTimeout(atPoll, 1500);
    return;
  }
  if (atShown === st.started) return;
  atShown = st.started;
  if (st.error) { out.textContent = `⚠ ${name} lỗi: ${st.error}`; return; }
  const r = st.result || {};
  if (st.kind === "check") { $("#atStatus").textContent = `🔍 Video: ${Math.round(r.duration || 0)} giây · ${(r.size || []).join("x")} · ${Math.round(r.fps || 0)} fps`; $("#atResult").innerHTML = atCheckHtml(r); }
  if (st.kind === "selftest") { $("#atStatus").textContent = "🎯 Chấm xong câu thử."; $("#atResult").innerHTML = atSelftestHtml(r); }
  if (st.kind === "pack") { $("#tpList").innerHTML = atPackHtml(r); }
  if (st.kind === "import") {
    $("#vipOut").innerHTML = vipHtml(r);
    const inp = $("[data-key=avatar_real_unet]");
    if (inp && r.unet) inp.value = r.unet;
    const v = $("[data-key=avatar_real_video]");
    if (v && r.video) v.value = r.video;
    if (typeof avLoad === "function") avLoad();
  }
  if (st.kind === "export") {
    lsLoad();
    $("#atStatus").textContent = `🎬 Đã xuất video (${r.size_mb} MB).`;
    $("#atResult").innerHTML = `<button class="btn ghost sm" data-open="${esc(r.video)}">▶ Mở video</button> <button class="btn ghost sm" data-open="${esc(r.folder)}">📂 Mở thư mục</button>`;
  }
  if (st.kind === "train") {
    if (r.unet) {
      const inp = $("[data-key=avatar_real_unet]");
      if (inp) inp.value = r.unet;
      $("#atStatus").textContent = `🎓 Train xong: mặt dựng ra sát mặt thật hơn mô hình gốc ${r.gain}% (đo trên đoạn video không dùng để train). Đã chuyển sang mô hình mới — bấm ▶ Khởi động avatar rồi 🎯 Tự chấm khẩu hình để so.`;
    } else {
      $("#atStatus").textContent = "🎓 Train xong nhưng không tốt hơn mô hình gốc → giữ mô hình gốc. Thử video dài hơn, có tiếng rõ.";
    }
    $("#atResult").innerHTML = `<button class="btn ghost sm" data-open="${esc(r.folder)}">📂 Mở thư mục kết quả</button>`;
  }
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-open]");
  if (b && b.dataset.open) api.open_path(b.dataset.open);
});
$("#atSelftest").addEventListener("click", async () => {
  const r = await api.avatar_selftest();
  if (r && !r.ok) { toast(r.error); return; }
  $("#atResult").innerHTML = "";
  atPoll();
});
$("#atTrain").addEventListener("click", async () => {
  await save();
  const r = await api.avatar_train_local("");
  if (r && !r.ok) { toast(r.error); return; }
  $("#atResult").innerHTML = "";
  atPoll();
});
$("#vipImport").addEventListener("click", async () => {
  const r = await api.avatar_import("");
  if (r && r.cancel) return;
  if (r && !r.ok) { toast(r.error); return; }
  $("#vipOut").textContent = "⏳ Đang nhập...";
  atPoll();
});
$("#tpPick").addEventListener("click", async () => {
  const r = await api.pick_files("video");
  if (r && r.ok) {
    tpVideos = r.values;
    $("#tpList").textContent = `Đã chọn ${tpVideos.length} video: ` + tpVideos.map((v) => v.split(/[\\/]/).pop()).join(", ");
  }
});
$("#tpMake").addEventListener("click", async () => {
  const r = await api.avatar_train_pack(tpVideos, $("#tpName").value.trim());
  if (r && !r.ok) { toast(r.error); return; }
  atPoll();
});
setTimeout(() => { if (api) atPoll(); }, 1500);

$("#arInstall").addEventListener("click", async () => {
  const r = await api.avatar_real_install();
  toast(r && r.ok ? "Đã mở trình cài gói Avatar (~12GB, 20–40 phút). Cài xong bấm Khởi động avatar." : (r && r.error) || "Lỗi");
});

// ---------- trước khi live: từng việc + nút sửa nhanh ----------
const RD_ICO = { ok: "✓", warn: "!", bad: "✕", run: "…", off: "–" };
const RD_ACT = {
  test_ai: () => { api.test_ai(); toast("Đang thử AI..."); },
  test_voice: () => $("#testVoice").click(),
  avatar_start: () => $("#arStart").click(),
  program_prepare: async () => { await save(); const r = await api.program_prepare(2); toast(r && r.ok ? `Đang tạo trước ${r.want} đoạn cho sản phẩm đang ghim (chạy nền).` : "Lỗi"); },
  auto_on: () => $("#btnAuto").click(),
  use_cable: () => $("#useCable").click(),
  vcam_fix: () => vcamFix(),
  voice_install: async () => { const r = await api.voice_install(); toast(r && r.ok ? "Đã mở trình cài gói giọng offline (~1.5GB). Cài xong mở lại app." : (r && r.error) || "Lỗi"); },
};
// camera ảo: trạng thái đăng ký với Windows + nút đăng ký lại (hỏi quyền quản trị)
function vcamShow(v) {
  const el = $("#avVcamReg"), b = $("#avVcamFix");
  if (!el || !v) return;
  el.textContent = (v.state === "ok" ? "✓ " : v.state === "na" ? "" : "⚠ ") + v.detail;
  el.classList.toggle("warn-t", v.state === "bad" || v.state === "warn");
  b.hidden = v.state === "ok" || v.state === "na" || !v.can_fix;
}
async function vcamFix() {
  const b = $("#avVcamFix");
  if (b) { b.disabled = true; b.textContent = "Đang chờ xác nhận quyền…"; }
  toast("Windows sẽ hỏi quyền quản trị — chọn Có để đăng ký lại camera ảo.");
  try {
    const r = await api.vcam_fix();
    if (r && r.status) vcamShow(r.status);
    toast(r && r.ok ? "Đã sửa camera ảo — trong phần mềm live chọn camera \"OBS Virtual Camera\"." : (r && r.error) || "Lỗi");
  } finally {
    if (b) { b.disabled = false; b.textContent = "Sửa camera ảo"; }
    rdSoon();
  }
}
$("#avVcamFix").addEventListener("click", vcamFix);

let rdBusy = false, rdTimer = null, rdWasReady = null;
function renderReady(r) {
  if (!r) return;
  TP.items = Object.fromEntries((r.items || []).map((i) => [i.id, i]));
  tpRender();
  const req = r.items.filter((i) => i.required);
  const bad = req.filter((i) => i.state !== "ok").length;
  const sum = $("#readySum");
  sum.textContent = r.ready ? `✓ Sẵn sàng live · ${r.done}/${r.total} mục xong` : `Còn ${bad} mục bắt buộc chưa xong · ${r.done}/${r.total}`;
  sum.className = "ready-sum" + (r.ready ? " ok" : "");
  $("#readyList").innerHTML = r.items.map((i, n) => `
    <li class="rd-${i.state}">
      <span class="rd-ico">${i.state === "ok" ? "✓" : i.state === "run" ? RD_ICO.run : i.state === "off" ? "–" : `<span class="rd-num">${n + 1}</span>`}</span>
      <div><div class="rd-label">${esc(i.label)}${i.required ? "" : '<span class="rd-opt">không bắt buộc</span>'}</div>
        <div class="rd-detail">${esc(i.detail)}</div></div>
      <div class="rd-acts">${i.action ? `<button class="btn sm ${i.id === "live" ? "primary" : ""}" data-rd-act="${i.action}" type="button">${esc(i.action_label)}</button>` : ""}${i.goto && i.state !== "ok" ? `<button class="btn ghost sm" data-goto="${i.goto}" type="button">Mở</button>` : ""}</div>
    </li>`).join("");
  if (r.last_pipe && !pipeShown) renderPipe(r.last_pipe);
  $("#stScript").textContent = r.script_sec == null ? "—" : r.script_sec >= 60 ? `${Math.floor(r.script_sec / 60)}′` : `${r.script_sec}″`;
  $("#stScript").className = "kpi-val " + (r.script_sec == null ? "" : r.script_sec >= 600 ? "c-green" : r.script_sec >= 120 ? "c-warn" : "c-pink");
  renderServices(r.services || []);
}
let svcWasBad = null;
function renderServices(list) {
  const bad = list.filter((x) => x.state === "bad").length, ok = list.filter((x) => x.state === "ok").length;
  $("#svcSum").textContent = `Trạng thái các module · ${ok}/${list.length} đang chạy` + (bad ? ` · ${bad} lỗi` : "");
  $("#svcSum").className = "ready-sum" + (bad ? "" : " ok");
  $("#svcGrid").innerHTML = list.map((x) => `
    <div class="svc-row svc-${x.state}"><span class="svc-dot"></span><span>${esc(x.name)}</span><span class="svc-text">${esc(x.text)}</span></div>`).join("");
  const su = document.getElementById("suSvc");
  if (su) su.innerHTML = list.map((x) => `<span class="su-dot svc-${x.state}" title="${esc(x.text)}"><span class="svc-dot"></span>${esc(x.name)}</span>`).join("")
    + `<span class="su-dot svc-${autoOn ? "ok" : "off"}"><span class="svc-dot"></span>Bot</span>`;
}
async function rdPoll() {
  clearTimeout(rdTimer);
  rdPoll.n = (rdPoll.n || 0) + 1;  // trang khác: vẫn cập nhật chấm trạng thái trên thanh bên, thưa hơn
  if (api && !rdBusy && !document.hidden && ($("#page-live").classList.contains("active") || rdPoll.n % 4 === 1 || !TP.items.avatar)) {
    rdBusy = true;
    try { renderReady(await api.readiness()); } catch (e) { /* bỏ qua */ }
    rdBusy = false;
  }
  rdTimer = setTimeout(rdPoll, 4000);
}
function rdSoon() { clearTimeout(rdTimer); rdTimer = setTimeout(rdPoll, 600); }
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-rd-act]");
  if (!b) return;
  const fn = RD_ACT[b.dataset.rdAct];
  if (fn) { fn(); rdSoon(); setTimeout(rdPoll, 3000); }
});
$$(".nav-item").forEach((b) => b.addEventListener("click", rdSoon));

// ---------- bình luận gần nhất đi qua từng khâu ----------
let pipeShown = false;
function fmtMs(ms) { return ms == null ? "" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} giây`; }
function renderPipe(p) {
  if (!p) return;
  pipeShown = true;
  const ST = { wait: "chờ", run: "đang chạy", done: "xong", skip: "bỏ qua", error: "lỗi" };
  $("#pipeView").innerHTML = `
    <div class="pipe-steps">${p.stages.map((s) => `
      <div class="pipe-step st-${s.state}"><b>${esc(s.label)}</b>
        <div class="ps-ms">${s.ms != null ? fmtMs(s.ms) : ST[s.state] || ""}</div>
        <div class="ps-note">${esc(s.note || (s.ms != null ? ST[s.state] : ""))}</div></div>`).join("")}</div>
    <div class="pipe-qa">
      <div><span>Comment · ${esc(p.time)} · ${esc(p.name)}</span>${esc(p.text) || "—"}</div>
      <div><span>Reply</span>${p.reply ? esc(p.reply) : "—"}</div>
    </div>`;
  $("#pipeWait").textContent = p.first_sound_ms != null ? `khách chờ ${fmtMs(p.first_sound_ms)} tới khi nghe trả lời` : "";
}
rdPoll();

// ---------- bộ sản phẩm ----------
let psSets = [], psIdx = 0;
function psEnsure() {
  if (!psSets.length) psSets = [{ name: "Bộ 1", products: [] }];
  if (psIdx < 0 || psIdx >= psSets.length) psIdx = 0;
}
function psRender() {
  psEnsure();
  const curCount = $$("#productList .row").length;
  $("#psSelect").innerHTML = psSets.map((s, i) =>
    `<option value="${i}">${esc(s.name)} · ${i === psIdx ? (curCount || (s.products || []).length) : (s.products || []).length} sản phẩm${s.nick ? " · @" + esc(s.nick) : ""}${i === psIdx ? " · đang dùng" : ""}</option>`).join("");
  $("#psSelect").value = String(psIdx);
  $("#psDel").disabled = psSets.length < 2;
  psNickRender();
  cartInfoRender();
}
async function psSwitch(i) {
  psEnsure();
  psSets[psIdx].products = [...$$("#productList .row")].map(readProductRow).filter((p) => p.name);
  psIdx = i;
  settings.products = psSets[psIdx].products || [];
  renderProducts();
  await save();
  psRender();
  toast(`Đang dùng bộ: ${psSets[psIdx].name}`);
}
$("#psSelect").addEventListener("change", (e) => psSwitch(Number(e.target.value)));
$("#psNew").addEventListener("click", async () => {
  psEnsure();
  const name = $("#psName").value.trim() || `Bộ ${psSets.length + 1}`;
  psSets.push({ name, products: [] });
  $("#psName").value = "";
  await psSwitch(psSets.length - 1);
});
$("#psRename").addEventListener("click", async () => {
  const name = $("#psName").value.trim();
  if (!name) { toast("Gõ tên mới vào ô bên cạnh"); return; }
  psEnsure();
  psSets[psIdx].name = name;
  $("#psName").value = "";
  await save();
  psRender();
});
$("#psDel").addEventListener("click", async () => {
  psEnsure();
  if (psSets.length < 2) return;
  if (!confirm(`Xóa bộ "${psSets[psIdx].name}" và toàn bộ sản phẩm trong bộ?`)) return;
  psSets.splice(psIdx, 1);
  psIdx = 0;
  settings.products = psSets[0].products || [];
  renderProducts();
  await save();
  psRender();
});
$("#addProduct").addEventListener("click", () => setTimeout(psRender, 0));

// ---------- gắn bộ sản phẩm với nick đang đăng nhập ----------
function loginNick() {
  const i = ((settings && settings.login_info) || {})[curPlat()];
  return i && i.logged ? String(i.name || "").replace(/^@/, "").trim() : "";
}
function psNickRender() {
  const box = $("#psNickInfo"); if (!box) return;
  const i = ((settings && settings.login_info) || {})[curPlat()], nick = loginNick(), set = psSets[psIdx] || {};
  const pl = ({ tiktok: "TikTok", shopee: "Shopee", facebook: "Facebook" })[curPlat()] || "";
  let s = !i ? `Chưa kiểm tra đăng nhập ${pl} — vào trang Tài khoản sàn.`
    : !i.logged ? `${pl}: chưa đăng nhập.`
    : nick ? `Nick ${pl} đang đăng nhập: <b>${esc(nick)}</b>.` : `${pl} đã đăng nhập (app chưa đọc được tên nick).`;
  s += set.nick ? (nick && set.nick.toLowerCase() === nick.toLowerCase() ? " Bộ này đã gắn với nick này." : ` Bộ này gắn với nick <b>${esc(set.nick)}</b>.`) : " Bộ này chưa gắn nick nào.";
  box.innerHTML = s;
  $("#psBind").disabled = !nick || (set.nick || "").toLowerCase() === nick.toLowerCase();
}
$("#psBind").addEventListener("click", async () => {
  const nick = loginNick(); if (!nick) return toast("Chưa có nick đang đăng nhập — vào trang Tài khoản sàn, bấm Kiểm tra.");
  psEnsure();
  psSets.forEach((s, i) => { if (i !== psIdx && (s.nick || "").toLowerCase() === nick.toLowerCase()) delete s.nick; });  // mỗi nick chỉ một bộ
  psSets[psIdx].nick = nick;
  await save(); psRender();
  toast(`Đã gắn bộ "${psSets[psIdx].name}" với nick ${nick} — bắt đầu live bằng nick này app tự chọn bộ này.`);
});
async function psAutoNick() {
  const nick = loginNick().toLowerCase(); if (!nick) return false;
  psEnsure();
  const i = psSets.findIndex((s) => (s.nick || "").toLowerCase() === nick);
  if (i < 0 || i === psIdx) return false;
  await psSwitch(i);
  toast(`Nick ${loginNick()} → tự chọn bộ sản phẩm "${psSets[i].name}"`);
  return true;
}

// ---------- chọn nhiều / xóa / AI viết hàng loạt ----------
$("#prAll").addEventListener("change", (e) => { $$("#productList .ps-chk").forEach((c) => (c.checked = e.target.checked)); prRenumber(); });
$("#prDelSel").addEventListener("click", async () => {
  const rows = [...$$("#productList .row.product")];
  const sel = rows.filter((r) => r.querySelector(".ps-chk").checked);
  const kill = sel.length ? sel : rows;
  if (!kill.length) return;
  if (!confirm(sel.length ? `Xóa ${sel.length} sản phẩm đã chọn?` : `Xóa TẤT CẢ ${rows.length} sản phẩm của bộ "${(psSets[psIdx] || {}).name || ""}"?`)) return;
  kill.forEach((r) => r.remove());
  emptyRow($("#productList"), "Chưa có sản phẩm.");
  prRenumber(); await save(); psRender();
  toast(`Đã xóa ${kill.length} sản phẩm`);
});
$("#prKitAll").addEventListener("click", async () => {
  const rows = [...$$("#productList .row.product")].filter((r) => r.querySelector(".p-name").value.trim());
  const sel = rows.filter((r) => r.querySelector(".ps-chk").checked);
  const todo = sel.length ? sel : rows.filter((r) => !r.querySelector(".p-desc").value.trim() || !qaParse(r.querySelector(".p-qa").value).length);
  if (!todo.length) return toast("Sản phẩm nào cũng đã có thông tin & hỏi–đáp. Tích chọn sản phẩm để AI viết lại.");
  const b = $("#prKitAll"); b.disabled = true;
  let ok = 0;
  try {
    for (const [k, row] of todo.entries()) {
      b.textContent = `🤖 AI đang viết ${k + 1}/${todo.length}…`;
      const r = await api.product_kit(readProductRow(row));
      if (!r.ok) { toast(r.error); log(r.error, "error"); break; }
      kitApply(row, r); ok++;
    }
    if (ok) { await save(); toast(`AI đã viết thông tin & hỏi–đáp cho ${ok} sản phẩm (đã lưu). Bấm Sửa để xem lại.`); }
  } finally {
    b.disabled = false; b.innerHTML = '🤖 AI viết thông tin &amp; hỏi đáp <span class="pill-n" id="prKitN">0</span>'; prRenumber();
  }
});

// ---------- lấy sản phẩm từ giỏ live (trình duyệt đã đăng nhập) ----------
function prNorm(s) {
  return String(s || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/đ/g, "d").replace(/[^a-z0-9]+/g, " ").trim();
}
function prSame(p, c) {
  if (p.product_id && c.product_id) return p.product_id === c.product_id;
  const a = prNorm(p.platform_name || p.name), b = prNorm(c.platform_name || c.name);
  if (!a || !b) return false;
  if (a === b || prNorm(p.name) === prNorm(c.name)) return true;
  const A = new Set(a.split(" ")), B = new Set(b.split(" "));
  const inter = [...A].filter((x) => B.has(x)).length;
  return inter / (A.size + B.size - inter) >= 0.7;
}
function cartInfoRender() {
  const el = $("#cartInfo"); if (!el) return;
  const at = (psSets[psIdx] || {}).cart_at;
  el.textContent = at
    ? `Thứ tự giỏ cập nhật lúc ${new Date(at * 1000).toLocaleString("vi-VN", { hour12: false })}. Giỏ mỗi buổi live có thể xếp khác — bấm «Cập nhật thứ tự giỏ» trước khi lên live để «mã N» và thứ tự đọc/ghim khớp giỏ buổi đó.`
    : "Bộ này chưa cập nhật thứ tự giỏ lần nào. Giỏ mỗi buổi live có thể xếp khác — bấm «Cập nhật thứ tự giỏ» trước khi lên live để «mã N» và thứ tự đọc/ghim khớp giỏ buổi đó.";
  const u = $("#cartUrl");
  if (u && document.activeElement !== u) u.value = (settings.cart_urls || {})[curPlat()] || "";
}
$("#cartUrl").addEventListener("change", async (e) => {
  const urls = { ...(settings.cart_urls || {}) };
  urls[curPlat()] = e.target.value.trim();
  settings = await api.save_settings({ cart_urls: urls });
  toast("Đã lưu link trang giỏ live");
});
let cartLast = [];
async function cartGet(btn, label) {
  btn.disabled = true; btn.textContent = "⏳ Đang mở giỏ live & đọc sản phẩm…";
  try {
    await save();
    const r = await api.cart_fetch();
    if (!r.ok) { toast(r.error); log(r.error, "warn"); return null; }
    if (r.how === "ai") log("Giỏ live: trang không có dữ liệu sản phẩm đọc được, đã dùng AI đọc chữ trên trang — kiểm tra lại tên/giá.", "warn");
    return r.products;
  } finally { btn.disabled = false; btn.textContent = label; }
}
function curProducts() { return [...$$("#productList .row.product")].map(readProductRow); }
function cartPreview(items, note) {
  cartLast = items;
  const have = curProducts();
  $("#cartPreview").innerHTML = `<div class="hint" style="margin:6px 0">${esc(note)}</div>`
    + items.map((c, i) => {
      const dup = have.some((p) => prSame(p, c));
      return `<label class="cart-row"><input type="checkbox" data-ci="${i}" ${dup ? "" : "checked"}><span class="cr-n">${i + 1}</span>
        ${c.image ? `<span class="ps-thumb" style="background-image:url('${esc(c.image)}')"></span>` : ""}
        <span><b>${esc(c.name)}</b> <span class="hint">${esc(c.price || "")}${c.product_id ? " · ID " + esc(c.product_id) : ""}${dup ? " · đã có trong bộ" : ""}</span></span></label>`;
    }).join("")
    + `<div class="inline" style="margin-top:8px;gap:8px;flex-wrap:wrap"><button class="btn primary sm" id="cartAddSel" type="button">+ Thêm sản phẩm đã tích</button>
       <button class="btn sm" id="cartReplace" type="button">↺ Làm bộ này giống hệt giỏ</button>
       <button class="btn sm ghost" id="cartHide" type="button">Đóng</button></div>`;
}
function cartToProduct(c) { return { name: c.name, price: c.price, platform_name: c.platform_name || c.name, product_id: c.product_id || "", image: c.image || "", script: "" }; }
$("#cartFetch").addEventListener("click", async (e) => {
  const items = await cartGet(e.currentTarget, "🛒 Lấy sản phẩm từ giỏ live");
  if (!items) return;
  cartPreview(items, `Giỏ live đang có ${items.length} sản phẩm (đúng thứ tự giỏ). Tích sản phẩm muốn thêm vào bộ "${(psSets[psIdx] || {}).name || ""}".`);
});
document.addEventListener("click", async (e) => {
  if (e.target.closest("#cartHide")) { $("#cartPreview").innerHTML = ""; return; }
  if (e.target.closest("#cartAddSel")) {
    const pick = $$("#cartPreview [data-ci]").filter((x) => x.checked).map((x) => cartLast[+x.dataset.ci]);
    if (!pick.length) return toast("Chưa tích sản phẩm nào.");
    pick.forEach((c) => addProductRow(cartToProduct(c)));
    $("#cartPreview").innerHTML = "";
    await save(); psRender();
    toast(`Đã thêm ${pick.length} sản phẩm. Bấm «AI viết thông tin & hỏi đáp» để AI viết thông tin + hỏi–đáp.`);
    return;
  }
  if (e.target.closest("#cartReplace")) {
    const old = curProducts().filter((p) => p.name);
    const used = new Set();
    const next = cartLast.map((c) => {
      const k = old.findIndex((p, j) => !used.has(j) && prSame(p, c));
      if (k < 0) return cartToProduct(c);
      used.add(k);
      return { ...old[k], price: c.price || old[k].price, platform_name: c.platform_name || old[k].platform_name, product_id: c.product_id || old[k].product_id, image: old[k].image || c.image || "" };
    });
    const gone = old.length - used.size;
    if (gone && !confirm(`${gone} sản phẩm của bộ không có trong giỏ sẽ bị bỏ khỏi bộ. Tiếp tục?`)) return;
    settings.products = next;
    renderProducts();
    psEnsure(); psSets[psIdx].cart_at = Date.now() / 1000;
    $("#cartPreview").innerHTML = "";
    await save(); psRender();
    toast(`Bộ đã giống giỏ: ${next.length} sản phẩm (giữ nguyên kịch bản/hỏi–đáp của sản phẩm đã có).`);
  }
});
$("#cartOrder").addEventListener("click", async (e) => {
  const rows = [...$$("#productList .row.product")];
  if (!rows.length) return toast("Bộ chưa có sản phẩm — bấm «Lấy sản phẩm từ giỏ live» trước.");
  const items = await cartGet(e.currentTarget, "🔢 Cập nhật thứ tự giỏ");
  if (!items) return;
  const data = rows.map(readProductRow), used = new Set(), order = [], fresh = [];
  items.forEach((c) => {
    const k = data.findIndex((p, j) => !used.has(j) && prSame(p, c));
    if (k < 0) { fresh.push(c); return; }
    used.add(k); order.push(rows[k]);
    if (c.price) rows[k].querySelector(".p-price").value = c.price;
    if (c.product_id && !rows[k].querySelector(".p-pid").value) rows[k].querySelector(".p-pid").value = c.product_id;
    if (!rows[k].querySelector(".p-plat").value.trim()) rows[k].querySelector(".p-plat").value = c.platform_name || c.name;
  });
  const rest = rows.filter((r, j) => !used.has(j));
  const list = $("#productList");
  [...order, ...rest].forEach((r) => { list.appendChild(r); prSum(r); });
  prRenumber();
  psEnsure(); psSets[psIdx].cart_at = Date.now() / 1000;
  await save(); psRender();
  let msg = `Đã xếp ${order.length} sản phẩm theo đúng thứ tự giỏ.`;
  if (rest.length) msg += ` ${rest.length} sản phẩm không có trong giỏ được đưa xuống cuối.`;
  toast(msg);
  if (fresh.length) cartPreview(fresh, `Giỏ có ${fresh.length} sản phẩm chưa có trong bộ — tích để thêm (sẽ thêm vào cuối, bấm «Cập nhật thứ tự giỏ» lại để xếp).`);
  else $("#cartPreview").innerHTML = "";
});

// ---------- từ thay thế khi đọc ----------
let repList = [];
function repApply(text) {
  const reps = repList.filter((r) => r.on !== false && (r.from || "").trim()).sort((a, b) => b.from.length - a.from.length);
  for (const r of reps) {
    const re = new RegExp(`(?<![\\p{L}\\p{N}_])${r.from.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\p{L}\\p{N}_])`, "giu");
    text = text.replace(re, r.to || "");
  }
  return text;
}
function repRender() {
  $("#repCount").textContent = `${repList.length} mục`;
  $("#repList").innerHTML = repList.length ? repList.map((r, i) => `
    <div class="vt-row rep-cols ${r.on === false ? "off" : ""}">
      <span class="rep-from">${esc(r.from)}</span>
      <span class="rep-to">${esc(r.to) || "<i>(bỏ từ)</i>"}</span>
      <span class="rep-note">${esc(r.note || "") || "—"}</span>
      <span><button class="sw-btn ${r.on === false ? "" : "on"}" data-rep-tog="${i}" type="button" title="Bấm để ${r.on === false ? "bật" : "tắt"}">${r.on === false ? "Tắt" : "Bật"}</button></span>
      <span><button class="btn sm danger-o" data-rep-del="${i}" type="button">Xóa</button></span>
    </div>`).join("") : `<p class="hint vt-empty">Chưa có từ nào. Thêm ở khung bên trái.</p>`;
  repPreview();
}
function repPreview() {
  const t = $("#repTest").value.trim();
  $("#repPreview").textContent = t ? `Sẽ đọc: ${repApply(t)}` : "";
}
$("#repAdd").addEventListener("click", async () => {
  const from = $("#repFrom").value.trim(), to = $("#repTo").value.trim(), note = $("#repNote").value.trim();
  if (!from) { toast("Nhập từ gốc"); return; }
  const old = repList.findIndex((r) => r.from.toLowerCase() === from.toLowerCase());
  if (old >= 0) repList.splice(old, 1);
  repList.push({ from, to, note, on: true });
  $("#repFrom").value = $("#repTo").value = $("#repNote").value = "";
  repRender();
  await save();
});
document.addEventListener("click", async (e) => {
  const tg = e.target.closest("[data-rep-tog]"), dl = e.target.closest("[data-rep-del]");
  if (!tg && !dl) return;
  if (tg) { const r = repList[Number(tg.dataset.repTog)]; r.on = r.on === false; }
  if (dl) { if (!confirm(`Xóa từ «${repList[Number(dl.dataset.repDel)].from}»?`)) return; repList.splice(Number(dl.dataset.repDel), 1); }
  repRender();
  await save();
});
$("#repTest").addEventListener("input", repPreview);
$("#repTestBtn").addEventListener("click", async () => {
  const t = $("#repTest").value.trim();
  if (!t) { toast("Gõ một câu để nghe thử"); return; }
  await save();
  api.test_voice(t);
});

// ---------- bảng từ cấm ----------
const BAN_KIND = { replace: "🔁 Đổi chữ", hint: "💡 Gợi ý cho AI", avoid: "⛔ Tránh hẳn" };
const BAN_HINT = ["nêu", "mô tả", "nói", "dùng", "giải thích", "nhấn mạnh", "chỉ nói", "chỉ nêu", "tránh", "kể", "so sánh", "hướng dẫn", "gợi ý", "thay bằng cách", "diễn đạt"];
const BAN_AVOID = ["", "không nên sử dụng", "không dùng", "không được dùng", "cấm", "tránh hẳn", "-", "x"];
function banKind(better) {  // giống app/policy.py classify()
  const b = (better || "").trim().toLowerCase().replace(/\.$/, "");
  if (BAN_AVOID.includes(b)) return "avoid";
  if (BAN_HINT.some((h) => b.startsWith(h))) return "hint";
  return "replace";
}
function banRowEl(r = {}) {
  const row = document.createElement("div");
  row.className = "ban-row";
  row.innerHTML = `<input class="b-term" placeholder="Từ cấm, vd: rẻ nhất" value="${esc(r.term || "")}">
    <input class="b-better" placeholder="Cách nói tốt hơn / chỉ dẫn cho AI / để trống = tránh hẳn" value="${esc(r.better || "")}">
    <span class="ban-kind"></span><button class="del" type="button" title="Xóa dòng">✕</button>`;
  const kind = () => { const k = banKind(row.querySelector(".b-better").value); const el = row.querySelector(".ban-kind"); el.textContent = BAN_KIND[k]; el.className = "ban-kind k-" + k; };
  row.querySelector(".b-better").addEventListener("input", kind);
  row.querySelector(".del").onclick = () => { row.remove(); banCount(); };
  kind();
  return row;
}
function banRender(rows) {
  const list = $("#banList");
  list.innerHTML = "";
  rows.forEach((r) => list.appendChild(banRowEl(r)));
  banCount();
}
function banRead() {
  return [...$$("#banList .ban-row")].map((r) => ({ term: r.querySelector(".b-term").value.trim(), better: r.querySelector(".b-better").value.trim() }))
    .filter((x) => x.term);
}
function banCount() { $("#banCount").textContent = `· ${banRead().length} từ cấm`; }
function banMerge(add) {
  const cur = banRead();
  const have = new Set(cur.map((x) => x.term.toLowerCase()));
  let n = 0;
  for (const r of add) if (r.term && !have.has(r.term.toLowerCase())) { cur.push(r); have.add(r.term.toLowerCase()); n++; }
  banRender(cur);
  return n;
}
$("#banAdd").addEventListener("click", () => { const el = banRowEl(); $("#banList").prepend(el); el.querySelector(".b-term").focus(); });
$("#banPasteToggle").addEventListener("click", () => $("#banPasteBox").classList.toggle("hidden"));
$("#banPasteGo").addEventListener("click", async () => {
  const rows = $("#banPaste").value.split("\n").map((l) => l.split(/\t|\|/)).map((p) => ({ term: (p[0] || "").trim(), better: (p[1] || "").trim() })).filter((x) => x.term);
  const n = banMerge(rows);
  $("#banPaste").value = "";
  $("#banPasteBox").classList.add("hidden");
  await save();
  toast(`Đã thêm ${n} dòng`);
});
$("#banSuggest").addEventListener("click", async () => {
  const n = banMerge(await api.policy_suggestions());
  await save();
  toast(n ? `Đã thêm ${n} dòng gợi ý` : "Bảng đã có đủ các dòng gợi ý");
});
$("#banFind").addEventListener("input", (e) => {
  const q = e.target.value.trim().toLowerCase();
  $$("#banList .ban-row").forEach((r) => {
    const txt = (r.querySelector(".b-term").value + " " + r.querySelector(".b-better").value).toLowerCase();
    r.style.display = !q || txt.includes(q) ? "" : "none";
  });
});

// ---------- hỏi–đáp (dạng chữ "câu hỏi | câu trả lời") ----------
function qaParse(text) {
  return (text || "").split("\n").map((l) => l.split(/\s*(?:\||\t)\s*/)).filter((p) => p.length >= 2 && p[0].trim() && p.slice(1).join(" | ").trim())
    .map((p) => ({ q: p[0].trim(), a: p.slice(1).join(" | ").trim() }));
}
function qaText(list) { return (list || []).map((x) => `${x.q} | ${x.a}`).join("\n"); }

// bảng sửa từng dòng (Q&A chung và Q&A riêng sản phẩm)
function qaRowsHtml(list, empty) {
  return list.length ? list.map((x) => `
    <div class="vt-row qa-cols qa-row">
      <input class="qa-q" value="${esc(x.q)}" placeholder="Câu khách hỏi">
      <textarea class="qa-a" rows="1" placeholder="Câu avatar trả lời">${esc(x.a)}</textarea>
      <span><button class="btn sm danger-o" data-qa-del type="button">Xóa</button></span>
    </div>`).join("") : `<p class="hint vt-empty">${empty}</p>`;
}
function qaRowsRead(box) {
  return [...box.querySelectorAll(".qa-row")].map((r) => ({ q: r.querySelector(".qa-q").value.trim(), a: r.querySelector(".qa-a").value.trim() }))
    .filter((x) => x.q && x.a);
}
function qaRowAdd(box, empty) {
  box.querySelector(".vt-empty")?.remove();
  box.insertAdjacentHTML("beforeend", qaRowsHtml([{ q: "", a: "" }], empty));
  const r = box.lastElementChild;
  r.querySelector(".qa-q").focus();
  r.scrollIntoView({ block: "nearest" });
}
function qaMerge(cur, add) {  // câu hỏi trùng thì cập nhật câu trả lời, câu mới thêm vào cuối
  const out = cur.slice();
  add.forEach((x) => {
    const i = out.findIndex((y) => y.q.trim().toLowerCase() === x.q.trim().toLowerCase());
    if (i >= 0) out[i] = { ...out[i], a: x.a }; else out.push(x);
  });
  return out;
}
const QA_GEN_EMPTY = "Chưa có câu hỏi chung nào. Bấm «+ Thêm câu hỏi», «Chèn câu hỏi chung mẫu» hoặc nạp tệp.";
function qaGenRender(list) {
  $("#qaGenList").innerHTML = qaRowsHtml(list, QA_GEN_EMPTY);
  qaGenCount();
  $("#cmPlat").textContent = PLAT_FULL[settings.live_platform || "tiktok"] || settings.live_platform || "—";
}
function qaGenRead() { return qaRowsRead($("#qaGenList")); }
function qaGenCount() { $("#qaGenCount").textContent = `${qaRowsRead($("#qaGenList")).length} câu`; }
$("#qaGenList").addEventListener("input", qaGenCount);
$("#qaGenAdd").addEventListener("click", () => qaRowAdd($("#qaGenList"), QA_GEN_EMPTY));
$("#qaGenSave").addEventListener("click", () => save());
$("#qaGenFile").addEventListener("click", async () => {
  const r = await api.read_document("qa");
  if (!r || !r.ok) { if (r && r.error) toast(r.error); return; }
  qaGenRender(qaMerge(qaGenRead(), r.qa));
  await save();
  toast(`Đã nạp ${r.qa.length} hỏi–đáp`);
});
$("#qaGenSample").addEventListener("click", async () => {
  const sample = [
    { q: "Shop giao hàng mấy ngày", a: "Dạ đơn nội thành 1 đến 2 ngày, đi tỉnh 3 đến 5 ngày tùy khu vực nha {ten}." },
    { q: "Có được kiểm hàng trước khi nhận không", a: "Dạ shop cho kiểm hàng trước khi nhận theo chính sách của sàn nha {ten}." },
    { q: "Đổi trả thế nào", a: "Dạ sản phẩm lỗi hoặc không đúng mô tả được đổi trả theo chính sách của sàn, bạn nhắn shop để được hỗ trợ nha." },
    { q: "Đặt hàng như thế nào", a: "Dạ bạn bấm vào giỏ hàng góc màn hình, chọn sản phẩm và đặt là được nha {ten}." },
    { q: "Có freeship không, phí ship bao nhiêu", a: "Dạ phí ship hiển thị khi bạn đặt trong giỏ hàng, có mã miễn phí vận chuyển thì sàn tự áp nha." },
    { q: "Hàng có sẵn không", a: "Dạ hàng có sẵn, bạn đặt trong giỏ là shop gửi đi sớm nhất nha {ten}." },
  ];
  const cur = qaGenRead();
  const have = new Set(cur.map((x) => x.q.toLowerCase()));
  qaGenRender(cur.concat(sample.filter((x) => !have.has(x.q.toLowerCase()))));
  await save();
});
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-qa-del]");
  if (!b) return;
  const box = b.closest("#qaGenList, #pqaList");
  b.closest(".qa-row").remove();
  if (box.id === "qaGenList") { if (!box.querySelector(".qa-row")) box.innerHTML = qaRowsHtml([], QA_GEN_EMPTY); qaGenCount(); }
  else pqaSync();
});

// Q&A riêng sản phẩm: sửa thẳng ô hỏi–đáp của dòng sản phẩm (trang Sản phẩm), Lưu như bình thường
const PQA_EMPTY = "Sản phẩm này chưa có câu hỏi riêng. Bấm «+ Thêm câu hỏi» hoặc nạp tệp.";
function pqaRows() { return [...$$("#productList .row.product")]; }
function pqaRow() { const i = +$("#pqaSel").value; return Number.isInteger(i) ? pqaRows()[i] : null; }
function pqaFill() {
  const rows = pqaRows(), sel = $("#pqaSel"), keep = sel.value;
  sel.innerHTML = rows.length ? rows.map((r, i) => {
    const n = qaParse(r.querySelector(".p-qa").value).length;
    return `<option value="${i}">${i + 1}. ${esc(r.querySelector(".p-name").value.trim() || "(chưa có tên)")} — ${n ? n + " câu" : "chưa có"}</option>`;
  }).join("") : `<option value="">Chưa có sản phẩm — thêm ở trang Sản phẩm</option>`;
  if (keep && +keep < rows.length) sel.value = keep;
  pqaRender();
}
function pqaRender() {
  const row = pqaRow();
  $("#pqaAdd").disabled = $("#pqaFile").disabled = !row;
  $("#pqaList").innerHTML = row ? qaRowsHtml(qaParse(row.querySelector(".p-qa").value), PQA_EMPTY) : `<p class="hint vt-empty">Chưa có sản phẩm.</p>`;
  $("#pqaCount").textContent = row ? `${qaRowsRead($("#pqaList")).length} câu` : "";
}
function pqaSync() {  // bảng -> ô hỏi–đáp của sản phẩm
  const row = pqaRow();
  if (!row) return;
  const list = qaRowsRead($("#pqaList"));
  row.querySelector(".p-qa").value = qaText(list);
  prSum(row); prRenumber();
  $("#pqaCount").textContent = `${list.length} câu`;
  const o = $("#pqaSel").selectedOptions[0];
  if (o) o.textContent = o.textContent.replace(/ — [^—]*$/, ` — ${list.length ? list.length + " câu" : "chưa có"}`);
  if (!$("#pqaList").querySelector(".qa-row")) $("#pqaList").innerHTML = qaRowsHtml([], PQA_EMPTY);
}
$("#pqaSel").addEventListener("change", pqaRender);
$("#pqaList").addEventListener("input", pqaSync);
$("#pqaAdd").addEventListener("click", () => qaRowAdd($("#pqaList"), PQA_EMPTY));
$("#pqaSave").addEventListener("click", () => save());
$("#pqaFile").addEventListener("click", async () => {
  const row = pqaRow();
  if (!row) return;
  const r = await api.read_document("qa");
  if (!r || !r.ok) { if (r && r.error) toast(r.error); return; }
  $("#pqaList").innerHTML = qaRowsHtml(qaMerge(qaRowsRead($("#pqaList")), r.qa), PQA_EMPTY);
  pqaSync();
  await save();
  toast(`Đã nạp ${r.qa.length} hỏi–đáp`);
});
$$('[data-page="rules"]').forEach((b) => b.addEventListener("click", () => pqaFill()));

// ---------- Bình luận: theo dõi & trả lời ----------
const cmItems = [];
function cmPush(d) {
  cmItems.unshift({ t: d.time || now(), name: d.name || "", q: d.question || "", a: d.text || "" });
  if (cmItems.length > 200) cmItems.pop();
  cmRender();
}
function cmRender() {
  $("#cmRepCount").textContent = cmItems.length ? `· ${cmItems.length}` : "";
  $("#cmReplied").innerHTML = cmItems.length ? cmItems.map((x) => `
    <div class="cm-item">
      <div class="cm-who"><b>${esc(x.name || "Khách")}</b><span class="hint">${esc(x.t)}</span></div>
      ${x.q ? `<div class="cm-q">${esc(x.q)}</div>` : ""}
      <div class="cm-a">${esc(x.a)}</div>
    </div>`).join("") : `<p class="hint cm-empty">Chưa có bình luận nào được trả lời trong lần mở app này. Khi bot trả lời, bình luận và câu trả lời hiện ở đây.</p>`;
}
$("#cmRepClear").addEventListener("click", () => { cmItems.length = 0; cmRender(); });
function cmPostRender() {
  const el = $('#cardPostReply [data-key="post_reply_text"]');
  const on = !!(el && el.checked);
  $("#cmPostState").textContent = on ? "Đang bật" : "Đang tắt";
  $("#cmPostState").classList.toggle("on", on);
}
document.addEventListener("change", (e) => { if (e.target.matches('[data-key="post_reply_text"]')) setTimeout(cmPostRender, 0); });
$("#cmTestPost").addEventListener("click", async () => {
  const t = $("#cmTestText").value.trim();
  if (!t) return toast("Nhập câu để gửi thử");
  const b = $("#cmTestPost");
  b.disabled = true;
  const r = await api.web_test_post(t);
  b.disabled = false;
  $("#cmTestRes").textContent = r.ok ? `✅ Đã gửi lên ${r.host}` : `❌ ${r.error}`;
});
$("#cmManualGo").addEventListener("click", async () => {
  const t = $("#cmManual").value.trim();
  if (!t) return toast("Nhập câu trả lời trước");
  api.speak(t);
  let msg = "Đã gửi cho giọng đọc";
  if ($("#cmManualPost").checked) {
    const r = await api.web_test_post(t.slice(0, 500));
    msg += r.ok ? " và gõ vào bình luận" : ` — không gõ được vào bình luận: ${r.error}`;
  }
  $("#cmManual").value = "";
  toast(msg);
});

// ---------- Kịch bản & Audio: tạo, hàng đợi, kho đã đọc, kho theo sản phẩm ----------
let pgSel = null, pgSigs = {};
const PG_ST = { writing: "✍️ AI đang viết", voice: "🔊 đang đọc", render: "🎬 đang dựng avatar", error: "⚠ lỗi" };
function pgNames() { return $$("#productList .row").map((r) => r.querySelector(".p-name").value.trim()).filter(Boolean); }
function pgChosen() { return $$("#pgProds input:checked").map((x) => x.value); }
function pgFillProducts() {
  const names = pgNames(), box = $("#pgProds"), key = names.join("\n");
  if (box.dataset.k !== key) {
    box.dataset.k = key;
    if (!pgSel) pgSel = new Set(names);
    box.innerHTML = names.length
      ? names.map((n) => `<label class="pg-prod"><input type="checkbox" value="${esc(n)}" ${pgSel.has(n) ? "checked" : ""}><span>${esc(n)}</span></label>`).join("")
      : '<div class="empty">Chưa có sản phẩm — thêm ở mục Sản phẩm.</div>';
  }
  const opts = names.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
  for (const id of ["#pgManProd", "#pgFileProd"]) {
    const sel = $(id), cur = sel.value;
    const html = '<option value="">(câu chung — phát lúc chưa ghim sản phẩm)</option>' + opts;
    if (sel.dataset.k !== html) { sel.dataset.k = html; sel.innerHTML = html; if (cur) sel.value = cur; }
  }
  pgHints();
}
function pgHints() {
  const min = Number($("#pgMin").value) || 5, loops = Number($("#pgLoops").value) || 1, n = pgChosen().length;
  const sec = Number(($("[data-key=program_segment_sec]") || {}).value) || 120;
  const per = Math.max(1, Math.min(20, Math.round(min * 60 / sec)));
  $("#pgMinHint").textContent = `≈ ${per} đoạn · ${fmt(min * 900)}–${fmt(min * 1100)} ký tự`;
  $("#pgLoopHint").textContent = `${n} SP × ${loops} vòng = ${n * loops * per} đoạn ≈ ${n * loops * min} phút`;
  const all = $("#pgAll"), tot = $$("#pgProds input").length;
  all.checked = tot > 0 && n === tot; all.indeterminate = n > 0 && n < tot;
}
$("#pgProds").addEventListener("change", () => { pgSel = new Set(pgChosen()); pgHints(); });
$("#pgAll").addEventListener("change", (e) => { $$("#pgProds input").forEach((x) => (x.checked = e.target.checked)); pgSel = new Set(pgChosen()); pgHints(); });
["#pgMin", "#pgLoops"].forEach((id) => $(id).addEventListener("input", pgHints));
document.addEventListener("input", (e) => { if (e.target.dataset && e.target.dataset.key === "program_segment_sec") pgHints(); });
function pgModeRender() {
  const duo = $("#pgDuo").checked;
  $$("[name=pgMode]").forEach((r) => (r.checked = (r.value === "duo") === duo));
  $$(".pg-mode-opt").forEach((l) => l.classList.toggle("on", l.querySelector("input").checked));
  $("#pgVoice2Row").classList.toggle("hidden", !duo);
}
$$("[name=pgMode]").forEach((r) => r.addEventListener("change", () => { if (r.checked) $("#pgDuo").checked = r.value === "duo"; pgModeRender(); }));
// các ô cùng một cài đặt (vd giọng, tốc độ ở 2 trang) luôn giống nhau
function syncKey(e) {
  const el = e.target, k = el && el.dataset && el.dataset.key;
  if (!k) return;
  $$(`[data-key="${k}"]`).forEach((o) => { if (o !== el) { if (o.type === "checkbox") o.checked = el.checked; else o.value = el.value; } });
  if (k === "rate") { $("#rateVal").textContent = el.value; $$(".rateVal2").forEach((s) => (s.textContent = el.value)); }
}
document.addEventListener("input", syncKey, true);
document.addEventListener("change", syncKey, true);

async function pgPlan(loops) {
  const names = pgChosen();
  if (!names.length) return toast("Chọn ít nhất một sản phẩm");
  if ($("#pgDuo").checked && !$("#voice2Select").value) return toast("Live đôi: chọn giọng người phụ live");
  await save();
  const r = await api.program_plan_many(names, Number($("#pgMin").value) || 5, loops);
  if (!r.ok) return toast(r.error);
  toast(`Đã xếp ${r.segments} đoạn — AI viết + đọc lần lượt (chạy nền), xong đoạn nào vào hàng đợi đoạn đó.`);
  pgPoll();
}
$("#pgGo").addEventListener("click", () => pgPlan(Number($("#pgLoops").value) || 1));
$("#pgMore").addEventListener("click", () => pgPlan(1));
$("#pgStop").addEventListener("click", async () => { const r = await api.program_stop(); toast(r.removed ? `Đã dừng — bỏ ${r.removed} đoạn chưa tạo` : "Không có đoạn nào đang chờ tạo"); pgPoll(); });
$("#pgQClear").addEventListener("click", async () => {
  if (!confirm("Xóa mọi đoạn đang chờ trong hàng đợi (cả audio) và bỏ lịch tạo? Đoạn đã đọc vẫn giữ.")) return;
  const r = await api.program_clear_queue("", true); toast(`Đã xóa ${r.removed} đoạn`); pgPoll();
});
$("#pgManGo").addEventListener("click", async () => {
  const text = $("#pgManText").value.trim();
  if (!text) return toast("Gõ ít nhất một câu");
  await save();
  const b = $("#pgManGo"); b.disabled = true; b.textContent = "⏳ Đang đọc thành audio…";
  try {
    const r = await api.program_add_text(text, $("#pgManProd").value);
    if (!r.ok) return toast(r.error);
    $("#pgManText").value = "";
    toast(`Đã thêm đoạn ~${Math.round(r.dur)} giây vào hàng đợi`);
  } finally { b.disabled = false; b.textContent = "🔊 Tạo audio và xếp hàng"; pgPoll(); }
});
$("#pgManFile").addEventListener("click", async () => {
  const r = await api.program_add_audio($("#pgFileProd").value);
  if (r && r.ok) toast(`Đã thêm file ~${Math.round(r.dur)} giây vào hàng đợi`);
  else if (r && r.error) toast(r.error);
  pgPoll();
});
$("#pgClearPlayed").addEventListener("click", async () => {
  if (!confirm("Xóa mọi đoạn đã đọc? Khi hết hàng đợi app sẽ không còn đoạn cũ để đọc lại.")) return;
  const r = await api.program_clear_played(); toast(`Đã xóa ${r.removed} đoạn`); pgPoll();
});
$("#pgClear").addEventListener("click", async () => {
  if (!confirm("Xóa TOÀN BỘ đoạn kịch bản của mọi sản phẩm (cả audio, video avatar đã dựng)?")) return;
  await api.program_clear(); await api.program_stop(); pgPoll();
});
$("#pgReload").addEventListener("click", () => { pgSigs = {}; pgPoll(); });

function pgItem(g, kind) {
  const tag = g.file ? "File tải lên" : g.manual ? "Gõ tay" : g.duo ? "AI · live đôi" : "AI tự sinh";
  const st = g.status !== "ready" ? `<span class="tagx ${g.status === "error" ? "no" : "run"}">${PG_ST[g.status] || esc(g.status)}</span>` : "";
  const note = g.current ? '<span class="tagx run">▶ đang phát</span>'
    : (kind === "queue" && g.status === "ready" && !g.usable ? '<span class="tagx warn" title="Chỉ phát khi sản phẩm này đang ghim và đúng giọng/tốc độ đang chọn">chờ ghim / khác giọng</span>' : "");
  const when = kind === "played" && g.last_played
    ? ` · đọc ${new Date(g.last_played * 1000).toLocaleString("vi-VN", { hour12: false, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}` : "";
  const canPlay = g.lines > 0 && (g.status === "ready" || g.status === "render");
  return `<div class="pg-item" data-id="${esc(g.id)}">
    <div class="pg-it-main"><b>${esc(g.product || "Câu chung")}</b>
      <div class="pg-it-sub"><span class="tagx src">${tag}</span>${st}${note}<span class="hint">${g.lines} câu · ${Math.round(g.dur)} giây${when}${g.plays > 1 ? ` · đã đọc ${g.plays} lần` : ""}</span></div>
      ${g.preview ? `<details class="pg-it-txt"><summary>${esc(g.preview)}</summary><pre>${esc(g.text || "")}</pre></details>` : ""}</div>
    <div class="pg-it-act">${canPlay ? `<span class="pg-player"><button class="btn sm" data-pg-play="${esc(g.id)}" type="button">▶ Nghe</button></span>` : ""}
      ${kind === "played" ? `<button class="btn sm" data-pg-re="${esc(g.id)}" type="button">Thêm lại vào hàng đợi</button>` : ""}
      <button class="btn sm danger" data-pg-del="${esc(g.id)}" type="button">Xóa</button></div></div>`;
}
function pgSet(id, sig, html) {  // chỉ vẽ lại khi thay đổi (không làm tắt audio đang nghe)
  if (pgSigs[id] === sig) return;
  pgSigs[id] = sig;
  $(id).innerHTML = html;
}
function pgRender(st) {
  if (!st) return;
  const segs = st.segments || [];
  const queue = segs.filter((g) => !g.plays).sort((a, b) => a.created - b.created);
  const played = segs.filter((g) => g.plays).sort((a, b) => (b.last_played || 0) - (a.last_played || 0));
  const sig = (list) => list.map((g) => [g.id, g.status, g.plays, g.usable, g.current, g.lines].join(":")).join("|");
  const mins = (list) => Math.round(list.reduce((s, g) => s + (g.dur || 0), 0) / 6) / 10;
  const readyQ = queue.filter((g) => g.status === "ready");
  $("#pgQSum").innerHTML = `${esc(LP_NAMES[curPlat()] || "")}: <b>${readyQ.length}</b> đoạn sẵn sàng (${mins(readyQ)} phút)`
    + (queue.length > readyQ.length ? ` · ${queue.length - readyQ.length} đang tạo/lỗi` : "")
    + (st.plan && st.plan.length ? ` · còn ${st.plan.length} đoạn trong lịch tạo` : "")
    + ` · audio mới cho sản phẩm đang ghim: ~${Math.round((st.fresh_sec || 0) / 6) / 10} phút`;
  pgSet("#pgQueue", sig(queue), queue.length ? queue.map((g) => pgItem(g, "queue")).join("") : '<div class="empty">Hàng đợi trống — chọn sản phẩm rồi bấm «Tạo kịch bản + audio».</div>');
  pgSet("#pgPlayed", sig(played), played.length ? played.map((g) => pgItem(g, "played")).join("") : '<div class="empty">Chưa có đoạn nào đọc xong.</div>');
  $("#pgPlayedN").textContent = played.length; $("#pgPlayedN2").textContent = played.length;
  $("#pgPlayedSum").textContent = played.length ? `${played.length} đoạn · ${mins(played)} phút` : "";
  // kho theo sản phẩm
  const groups = {};
  segs.forEach((g) => {
    const x = (groups[g.product || ""] ||= { n: 0, wait: 0, played: 0, making: 0, dur: 0 });
    if (g.status === "writing" || g.status === "voice") x.making++;
    else { x.n++; x.dur += g.dur || 0; if (g.plays) x.played++; else x.wait++; }
  });
  (st.plan || []).forEach((k) => (groups[k] ||= { n: 0, wait: 0, played: 0, making: 0, dur: 0 }));
  const keys = Object.keys(groups);
  const libSig = JSON.stringify([groups, st.plan]);
  pgSet("#pgLib", libSig, keys.length ? keys.map((k) => {
    const x = groups[k], planned = (st.plan || []).filter((p) => p === k).length;
    return `<div class="pg-item"><div class="pg-it-main"><b>${esc(k || "Câu chung")}</b>
      <div class="pg-it-sub"><span class="hint">${x.n} đoạn có audio (${Math.round(x.dur / 6) / 10} phút) · ${x.wait} đang chờ · ${x.played} đã đọc${x.making ? " · đang tạo 1 đoạn" : ""}${planned ? ` · còn ${planned} đoạn trong lịch` : ""}</span></div></div>
      <div class="pg-it-act"><button class="btn sm" data-pg-qclear="${esc(k)}" type="button">Xóa đoạn chờ</button>
      <button class="btn sm danger" data-pg-pdel="${esc(k)}" type="button">🗑 Xóa hết</button></div></div>`;
  }).join("") : '<div class="empty">Chưa có kịch bản nào.</div>');
  $("#pgLibSum").textContent = `${keys.filter((k) => groups[k].n).length} sản phẩm có kịch bản · ${queue.length} đoạn chờ`;
  // trạng thái + nhật ký
  let line = st.busy ? "⏳ Đang tạo đoạn mới…" : (st.plan && st.plan.length ? "⏳ Chờ tạo đoạn tiếp…" : "");
  if (st.error) line += (line ? " · " : "") + "Lỗi gần nhất: " + st.error;
  if (!st.enabled && !(st.plan || []).length) line += (line ? " · " : "") + "Đang tắt tự viết đoạn mới (bật ở Điều khiển live).";
  $("#pgStatus").textContent = line;
  const ev = st.events || [];
  pgSet("#pgLog", ev.length + ":" + (ev.length ? ev[ev.length - 1].t : 0), ev.length
    ? ev.map((x) => `<div class="${esc(x.level)}"><span class="hint">${new Date(x.t * 1000).toLocaleTimeString("vi-VN", { hour12: false })}</span> ${esc(x.msg)}</div>`).join("")
    : '<div class="empty">Chưa có tác vụ tạo kịch bản.</div>');
  const lg = $("#pgLog"); lg.scrollTop = lg.scrollHeight;
}
const LP_NAMES = { tiktok: "TikTok", shopee: "Shopee", facebook: "Facebook" };
async function pgPoll() {
  try { pgRender(await api.program_status()); } catch (e) { /* bỏ qua */ }
}
setInterval(() => {
  if (!api || !$("#page-program").classList.contains("active")) return;
  pgFillProducts(); pgPoll();
}, 2500);
$$(".nav-item").forEach((b) => b.addEventListener("click", () => { if (b.dataset.page === "program" && api) { pgFillProducts(); pgModeRender(); pgPoll(); } }));
document.addEventListener("click", async (e) => {
  const play = e.target.closest("[data-pg-play]");
  if (play) {
    play.disabled = true; play.textContent = "⏳";
    const r = await api.program_audio(play.dataset.pgPlay);
    if (!r.ok) { play.disabled = false; play.textContent = "▶ Nghe"; return toast(r.error); }
    $$("#page-program audio").forEach((a) => a.pause());
    play.parentElement.innerHTML = `<audio controls autoplay src="${esc(r.url)}"></audio>`;
    return;
  }
  const re = e.target.closest("[data-pg-re]"), del = e.target.closest("[data-pg-del]");
  const qc = e.target.closest("[data-pg-qclear]"), pd = e.target.closest("[data-pg-pdel]");
  if (!re && !del && !qc && !pd) return;
  e.preventDefault();
  let r;
  if (re) r = await api.program_requeue(re.dataset.pgRe);
  else if (del) r = await api.program_delete(del.dataset.pgDel);
  else if (qc) r = await api.program_clear_queue(qc.dataset.pgQclear, false);
  else {
    if (!confirm(`Xóa hết đoạn kịch bản của «${pd.dataset.pgPdel || "Câu chung"}» (cả audio)?`)) return;
    r = await api.program_delete_product(pd.dataset.pgPdel);
  }
  if (r && !r.ok) toast(r.error);
  else if (re) toast("Đã đưa lên đầu hàng đợi");
  else if (r && r.removed != null) toast(`Đã xóa ${r.removed} đoạn`);
  pgPoll();
});

// ---------- AI nhiều tầng ----------
const TIER_LABEL = { builtin: "AI có sẵn của LiveMate", gemini: "Gemini (Google)", openai: "ChatGPT (OpenAI)", claude: "Claude (Anthropic)", compat: "Ollama / tương thích OpenAI", ...AI_PRESETS };
const TIER_DESC = {
  builtin: "Máy chủ AI của LiveMate — không cần khóa.",
  gemini: "Dùng khóa Gemini API của bạn (có gói miễn phí theo hạn mức của Google).",
  openai: "Dùng khóa OpenAI API của bạn (trả theo lượng dùng).",
  claude: "Dùng khóa Anthropic API của bạn (trả theo lượng dùng).",
  compat: "Ollama chạy trên máy (miễn phí) hoặc máy chủ tương thích OpenAI tự điền địa chỉ.",
  ...Object.fromEntries(Object.entries(AI_PRESETS).map(([p, n]) => [p, `Dùng khóa ${n} của bạn (trả theo lượng dùng, xem giá trên trang hãng).`])),
};
let tierInfo = {};  // {p: {ready, error, skipped_sec}}
async function tierInfoLoad() {
  try { tierInfo = await api.ai_tier_info(); } catch (e) { return; }
  tierRender(tierRead().length ? tierRead() : (settings.ai_tiers || []));
  keyRender();
}
const AI_ENABLED = ["builtin", "openai", "gemini"];
$$(".key-card").forEach((c) => { if (!AI_ENABLED.includes(c.dataset.prov)) c.remove(); });
function tierRender(list) {
  list = (list || []).filter((t) => AI_ENABLED.includes(t.p));
  list = list.map((t) => ({ ...t }));
  const seen = new Set(list.map((t) => t.p));
  Object.keys(TIER_LABEL).forEach((p) => { if (!seen.has(p) && AI_ENABLED.includes(p)) list.push({ p, on: true }); });
  if (!settings.ai_fallback && settings.ai_provider && !tierRender._mig) {  // bản cũ chỉ dùng 1 nhà cung cấp: đưa nó lên đầu
    tierRender._mig = true;
    const i = list.findIndex((t) => t.p === settings.ai_provider);
    if (i > 0) list.unshift(...list.splice(i, 1));
    if (i >= 0) list[0].on = true;
  }
  $("#tierList").innerHTML = list.map((t, i) => {
    const inf = tierInfo[t.p] || {};
    let st = "";
    if (t.on && inf.ready === false) st = `<span class="tg no">${t.p === "builtin" ? "máy chủ chưa mở — tự bỏ qua" : "chưa có khóa — tự bỏ qua"}</span>`;
    else if (inf.skipped_sec > 0) st = `<span class="tg warn">đang tạm bỏ qua ${Math.ceil(inf.skipped_sec / 60)} phút</span>`;
    else if (t.on && inf.ready) st = `<span class="tg ok">sẵn sàng</span>`;
    const err = inf.error ? `<div class="tier-err">Lỗi gần nhất: ${esc(inf.error)}</div>` : "";
    return `
    <div class="tier-row ${t.on ? "" : "off"}" data-p="${esc(t.p)}">
      <label class="tier-main"><input type="checkbox" class="tier-on" ${t.on ? "checked" : ""}>
        <span><b>#${i + 1} · ${esc(TIER_LABEL[t.p] || t.p)}</b> ${st}<span class="tier-desc">${esc(TIER_DESC[t.p] || "")}</span>${err}</span></label>
      <span class="tier-acts"><button class="btn sm ghost" data-tier-up type="button" title="Lên">▲</button><button class="btn sm ghost" data-tier-down type="button" title="Xuống">▼</button></span>
    </div>`;
  }).join("");
  const on = list.filter((t) => t.on).length;
  $("#tierOnCount").textContent = `${on}/${list.length} đang bật`;
  $("#tierNow").textContent = (() => {
    const use = list.filter((t) => t.on && (tierInfo[t.p] || {}).ready !== false);
    return use.length ? `Đang dùng theo thứ tự: ${use.map((t) => PROVIDER_NAME[t.p] || t.p).join(" → ")}` : "⚠ Chưa có nguồn AI nào chạy được — nhập khóa ở tab Khóa API.";
  })();
  tierTestFill(list);
  taskModelFill();
}
function tierRead() {
  return [...$$("#tierList .tier-row")].map((r) => ({ p: r.dataset.p, on: r.querySelector(".tier-on").checked }));
}
$("#tierList").addEventListener("click", (e) => {
  const row = e.target.closest(".tier-row");
  if (!row) return;
  if (e.target.closest("[data-tier-up]") && row.previousElementSibling) { row.parentNode.insertBefore(row, row.previousElementSibling); tierRender(tierRead()); }
  if (e.target.closest("[data-tier-down]") && row.nextElementSibling) { row.parentNode.insertBefore(row.nextElementSibling, row); tierRender(tierRead()); }
});
$("#tierList").addEventListener("change", (e) => { if (e.target.matches(".tier-on")) tierRender(tierRead()); });
$("#tierRefresh").addEventListener("click", tierInfoLoad);

// kiểm tra từng tầng
function tierTestFill(list) {
  const sel = $("#tierTestSel"), keep = sel.value;
  sel.innerHTML = list.map((t, i) => `<option value="${esc(t.p)}">#${i + 1} · ${esc(TIER_LABEL[t.p] || t.p)}${t.on ? "" : " (đang tắt)"}</option>`).join("");
  if (keep) sel.value = keep;
}
$("#tierTestGo").addEventListener("click", async () => {
  const b = $("#tierTestGo"), res = $("#tierTestRes"), p = $("#tierTestSel").value;
  await save();
  b.disabled = true;
  res.className = "hint ai-res";
  res.textContent = `Đang gửi thử tới ${PROVIDER_NAME[p] || p}...`;
  const r = await api.ai_test_tier(p, $("#tierQ").value);
  b.disabled = false;
  res.className = "hint ai-res " + (r.ok ? "ok" : "bad");
  res.textContent = r.ok ? `✅ ${PROVIDER_NAME[p]} trả lời sau ${(r.ms / 1000).toFixed(1)} giây: ${r.text}` : `❌ ${PROVIDER_NAME[p]} lỗi (${(r.ms / 1000).toFixed(1)} giây): ${r.error}`;
  tierInfoLoad();
});

// model cho từng việc
const taskModels = {};  // {p: [model...]}
function taskModelFill() {
  const on = tierRead().filter((t) => t.on);
  $$(".task-model").forEach((sel) => {
    const cur = sel.value || settings[sel.dataset.key] || "";
    let html = `<option value="">Tự động (theo thứ tự ở trên)</option>`;
    let found = cur ? "" : "-";
    on.forEach((t) => {
      const ms = taskModels[t.p] || [];
      if (!ms.length || t.p === "builtin") return;
      html += `<optgroup label="${esc(TIER_LABEL[t.p])}">` + ms.map((m) => { const v = `${t.p}::${m}`; if (!found && (v === cur || m === cur)) found = v; return `<option value="${esc(v)}">${esc(m)}</option>`; }).join("") + "</optgroup>";
    });
    if (!found) html += `<option value="${esc(cur)}">${esc(cur.replace("::", " · "))}</option>`;
    sel.innerHTML = html;
    sel.value = found && found !== "-" ? found : cur;  // model lưu kiểu cũ (chỉ tên) -> chọn đúng dòng của hãng
  });
}
$("#taskModelLoad").addEventListener("click", async () => {
  await save();
  const hint = $("#taskModelHint");
  const on = tierRead().filter((t) => t.on && t.p !== "builtin" && (tierInfo[t.p] || {}).ready);
  if (!on.length) { hint.textContent = "Chưa có nguồn nào có khóa để tải model."; return; }
  hint.textContent = "Đang tải danh sách model...";
  const errs = [];
  for (const t of on) {
    const r = await api.list_models(t.p);
    if (r.ok) taskModels[t.p] = r.models; else errs.push(`${PROVIDER_NAME[t.p]}: ${r.error}`);
  }
  taskModelFill();
  hint.textContent = errs.length ? `⚠ ${errs.join(" · ")}` : "Đã tải — chọn model trong 2 ô trên.";
});
$("#taskModelSave").addEventListener("click", () => save());

// khóa API từng hãng
function keyHas(p) {
  if (p === "builtin") return (tierInfo.builtin || {}).ready;
  if (p === "compat") return !!$('#page-ai [data-key="compat_base_url"]').value.trim();
  const k = { gemini: "gemini_api_key", openai: "openai_api_key", claude: "anthropic_api_key" }[p] || `${p}_api_key`;
  return !!$(`#page-ai [data-key="${k}"]`).value.trim();
}
function keyRender() {
  let n = 0;
  $$(".key-card").forEach((c) => {
    const p = c.dataset.prov, has = keyHas(p), st = c.querySelector(".key-st");
    if (has) n++;
    st.className = "key-st tg " + (has ? "ok" : "no");
    st.textContent = p === "builtin" ? (has ? "sẵn sàng" : "máy chủ chưa mở") : p === "compat" ? (has ? "đã có địa chỉ" : "chưa có địa chỉ") : (has ? "đã có khóa" : "chưa có khóa");
  });
  $("#keyReadyCount").textContent = `${n}/${$$(".key-card").length} dùng được`;
}
$("#page-ai").addEventListener("input", (e) => { if (e.target.closest(".key-card")) keyRender(); });
$("#page-ai").addEventListener("click", async (e) => {
  const c = e.target.closest(".key-card");
  if (!c) return;
  const p = c.dataset.prov;
  if (e.target.closest("[data-key-test]")) {
    const res = c.querySelector(".key-res");
    await save();
    res.className = "hint key-res";
    res.textContent = "Đang thử...";
    const r = await api.ai_test_tier(p, $("#tierQ").value);
    res.className = "hint key-res " + (r.ok ? "ok" : "bad");
    res.textContent = r.ok ? `✅ ${(r.ms / 1000).toFixed(1)} giây — ${r.text}` : `❌ ${r.error}`;
    tierInfoLoad();
  } else if (e.target.closest("[data-key-models]")) {
    await save();
    const r = await api.list_models(p);
    if (!r.ok) { toast(r.error); return; }
    taskModels[p] = r.models;
    $("#ml-" + p).innerHTML = r.models.map((m) => `<option value="${esc(m)}">`).join("");
    taskModelFill();
    toast(`Có ${r.models.length} model. Bấm vào ô Model để chọn (để trống = ${r.models[0] || "tự chọn"}).`);
  }
});
$$('[data-page="ai"]').forEach((b) => b.addEventListener("click", tierInfoLoad));

// ---------- câu trả lời đã lưu ----------
let rcData = { items: [], misses: [] };
async function rcLoad() {
  try { rcData = await api.reply_cache_list(); } catch (e) { return; }
  rcRender();
}
function rcRender() {
  const q = ($("#rcFind").value || "").trim().toLowerCase();
  const items = rcData.items.filter((x) => !q || (x.q + " " + x.a + " " + (x.product || "")).toLowerCase().includes(q));
  $("#rcCount").textContent = `· ${items.length}/${rcData.items.length} câu`;
  $("#rcList").innerHTML = items.length ? items.map((x) => `
    <div class="rc-row" data-id="${esc(x.id)}">
      <div class="rc-q"><b>${esc(x.q)}</b><span class="hint"> · ${esc(x.product || "chung")} · đã phát lại ${x.plays || 0} lần · ${x.keep ? "giữ mãi" : `tự xóa sau ~${x.expires_h} giờ`}</span></div>
      <textarea class="rc-a" rows="2">${esc(x.a)}</textarea>
      <div class="inline" style="gap:8px"><label class="inline" style="gap:4px"><input type="checkbox" class="rc-keep" ${x.keep ? "checked" : ""}> Giữ</label>
        <button class="btn sm" data-rc-save type="button">💾 Lưu</button><button class="btn sm ghost" data-rc-del type="button">🗑 Xóa</button></div>
    </div>`).join("") : '<div class="empty">Chưa có câu nào — khi kho hỏi đáp chưa có câu phù hợp, câu AI trả lời sẽ được nhớ ở đây.</div>';
  $("#rcMiss").innerHTML = rcData.misses.length ? rcData.misses.map((m) => `
    <div class="rc-row miss" data-key="${esc(m.key)}"><div class="rc-q"><b>${esc(m.q)}</b><span class="hint"> · hỏi ${m.n} lần${m.product ? " · " + esc(m.product) : ""}</span></div>
      <div class="inline" style="gap:8px"><button class="btn sm" data-rc-promote type="button">📋 Chép vào Hỏi đáp chung</button><button class="btn sm ghost" data-rc-drop type="button">Bỏ qua</button></div></div>`).join("")
    : '<div class="empty">Chưa có câu nào.</div>';
  $("#rcMissCount").textContent = rcData.misses.length ? `· ${rcData.misses.length}` : "";
}
$("#rcFind").addEventListener("input", rcRender);
$("#rcReload").addEventListener("click", rcLoad);
$("#rcReload2").addEventListener("click", rcLoad);
$$(".nav-item").forEach((b) => b.addEventListener("click", () => { if (b.dataset.page === "rules") rcLoad(); }));
document.addEventListener("click", async (e) => {
  const row = e.target.closest(".rc-row");
  if (!row) return;
  if (e.target.closest("[data-rc-save]")) {
    await api.reply_cache_update(row.dataset.id, row.querySelector(".rc-a").value, row.querySelector(".rc-keep").checked);
    toast("Đã lưu"); rcLoad();
  } else if (e.target.closest("[data-rc-del]")) {
    await api.reply_cache_delete(row.dataset.id); rcLoad();
  } else if (e.target.closest("[data-rc-promote]")) {
    const r = await api.reply_cache_promote(row.dataset.key);
    if (r.ok) { settings = r.settings; qaGenRender(settings.qa_general || []); toast("Đã chép vào Hỏi đáp chung (tab Kho hỏi đáp) — sửa câu trả lời rồi bấm Lưu"); }
    rcLoad();
  } else if (e.target.closest("[data-rc-drop]")) {
    await api.reply_cache_drop_miss(row.dataset.key); rcLoad();
  }
});

// ---------- đổi sàn: nạp bộ dữ liệu riêng của sàn ----------
$("#platPick").addEventListener("change", async () => {
  await api.stop_sources("");  // chỉ live 1 sàn: đổi sàn thì ngắt nguồn của sàn cũ
  await save();
  fillForm();
  applyPlatform();
  toast(`Đã chuyển sang dữ liệu sàn ${$("#platPick").selectedOptions[0].textContent}`);
});

$("#atExport").addEventListener("click", async () => {
  if (!lsAudioPath) return toast("Chọn file âm thanh trước.");
  if (!$("#lsAvatar").value) return toast("Chưa có avatar — thêm ở tab Avatar.");
  await save();
  const r = await api.avatar_export_video(lsAudioPath, $("#lsAvatar").value);
  if (r && r.ok === false && r.error) { toast(r.error); return; }
  if (r && r.ok) { $("#atResult").innerHTML = ""; atPoll(); }
});
$("#atMeasure").addEventListener("click", async () => {
  const r = await api.avatar_measure(30);
  if (!r.ok) { toast(r.error); return; }
  $("#atStatus").textContent = "📊 Đang đo 30 giây...";
  const poll = async () => {
    const m = await api.avatar_measure_result();
    if (m.running) { setTimeout(poll, 1500); return; }
    $("#atStatus").textContent = `📊 Độ mượt ${m.score}/10 · dựng trung bình ${m.avg_fps} khung/giây (live cần 25) · ${m.busy_pct}% thời gian đang dựng câu mới`;
  };
  setTimeout(poll, 1500);
});

// ---------- giao diện sáng / tối ----------
function applyTheme(t) { document.documentElement.dataset.theme = t === "light" ? "light" : "dark"; }
document.addEventListener("change", (e) => { if (e.target.matches("[data-key=ui_theme]")) { applyTheme(e.target.value); save(); } });
setTimeout(() => applyTheme((settings && settings.ui_theme) || "dark"), 300);

// ---------- cảnh báo (captcha...) ----------
function beep() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    [0, 0.35, 0.7].forEach((d) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = 880; o.connect(g); g.connect(ctx.destination);
      g.gain.setValueAtTime(0.25, ctx.currentTime + d); g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + d + 0.25);
      o.start(ctx.currentTime + d); o.stop(ctx.currentTime + d + 0.3);
    });
  } catch (e) { /* không có âm thanh */ }
}
const captchaHosts = new Set();
function renderCaptcha() {
  $("#captchaText").textContent = captchaHosts.size ? [...captchaHosts].join(", ") + " đang hiện captcha — giải trên cửa sổ trình duyệt của app (đã đưa lên trước). Live vẫn chạy." : "";
  $("#captchaBanner").classList.toggle("hidden", !captchaHosts.size);
}
function onAlert(d) {
  if (d.kind === "captcha_ok") { captchaHosts.delete(d.host); renderCaptcha(); toast("✓ " + d.message); return; }
  if (d.kind === "captcha") { captchaHosts.add(d.host); renderCaptcha(); }
  beep();
  toast("⚠ " + (d.message || "Cần xử lý"));
}
$("#captchaHide").addEventListener("click", () => $("#captchaBanner").classList.add("hidden"));
$("#phoneTest").addEventListener("click", async () => { await save(); await api.test_phone(); toast("Đã gửi tin thử — xem Telegram trên điện thoại"); });

// ---------- tài khoản trình duyệt ----------
const ACC_PLAT = { tiktok: "TikTok", shopee: "Shopee", facebook: "Facebook", other: "Khác" };
const ACC_URL = { tiktok: "https://www.tiktok.com/login", shopee: "https://shopee.vn/buyer/login", facebook: "https://www.facebook.com/", other: "" };
function accList() { return settings.browser_accounts || []; }
async function accSave(list) { settings = await api.save_settings({ browser_accounts: list }); renderAccounts(); }
async function renderAccounts() {
  let st = { open: false, account: "" };
  try { st = await api.web_status(); } catch (e) { /* bỏ qua */ }
  $("#webState").textContent = st.open ? `● Trình duyệt đang mở${st.account ? " (" + ((accList().find((a) => a.id === st.account) || {}).name || st.account) + ")" : ""}` : "";
  const list = accList().filter((a) => (a.platform || "tiktok") === curPlat() || a.platform === "other");
  if (!$("#accGrid")) return;
  $("#accGrid").innerHTML = list.length ? list.map((a) => `
    <div class="acc-card${st.open && st.account === a.id ? " on" : ""}" data-acc="${esc(a.id)}">
      <div class="acc-top"><input class="acc-name" value="${esc(a.name || "")}" placeholder="Tên gợi nhớ">
        <select class="acc-plat">${Object.entries(ACC_PLAT).map(([k, v]) => `<option value="${k}"${a.platform === k ? " selected" : ""}>${v}</option>`).join("")}</select></div>
      <input class="acc-url" value="${esc(a.url || "")}" placeholder="Trang mở sẵn (để trống = trang đăng nhập)">
      <input class="acc-note" value="${esc(a.note || "")}" placeholder="Ghi chú (vd: shop chính, tài khoản phụ)">
      <div class="inline" style="gap:6px"><button class="btn sm primary" data-acc-open type="button">🌐 Mở trình duyệt</button>
        <button class="btn sm ghost" data-acc-del type="button">🗑</button></div>
    </div>`).join("") : '<div class="empty">Chưa có tài khoản — bấm “+ Thêm tài khoản”.</div>';
}
$("#accAdd")?.addEventListener("click", () => {
  const id = "a" + Date.now().toString(36);
  accSave([...accList(), { id, name: `Tài khoản ${accList().length + 1}`, platform: settings.live_platform || "tiktok", url: "", note: "" }]);
});
$("#accGrid")?.addEventListener("change", (e) => {
  const card = e.target.closest(".acc-card");
  if (!card) return;
  const list = accList().map((a) => a.id !== card.dataset.acc ? a : {
    ...a, name: card.querySelector(".acc-name").value.trim(), platform: card.querySelector(".acc-plat").value,
    url: card.querySelector(".acc-url").value.trim(), note: card.querySelector(".acc-note").value.trim() });
  accSave(list);
});
$("#accGrid")?.addEventListener("click", async (e) => {
  const card = e.target.closest(".acc-card");
  if (!card) return;
  const a = accList().find((x) => x.id === card.dataset.acc);
  if (!a) return;
  if (e.target.closest("[data-acc-open]")) {
    const r = await api.web_open_account(a.id, a.url || ACC_URL[a.platform] || "");
    if (!r.ok) return toast(r.error);
    toast(`Đã mở trình duyệt cho ${a.name}`);
    renderAccounts();
    setTimeout(() => $("#webRefresh").click(), 2500);
  } else if (e.target.closest("[data-acc-del]")) {
    if (!confirm(`Xóa tài khoản "${a.name}" khỏi danh sách? (hồ sơ đăng nhập trên máy vẫn giữ)`)) return;
    accSave(accList().filter((x) => x.id !== a.id));
  }
});
$("#webClose").addEventListener("click", async () => { await api.web_close(); renderAccounts(); toast("Đã đóng trình duyệt của app"); });

// ---------- dạy ô bình luận / gõ thử ----------
function renderBoxTaught() {
  const hosts = Object.keys(settings.reply_selectors || {});
  $("#boxTaught").textContent = hosts.length ? "Đã dạy ô bình luận: " + hosts.join(", ") : "Chưa dạy ô bình luận cho trang nào.";
}
$("#boxTeach").addEventListener("click", async () => {
  const tab = $("#webTab").value;
  if (!tab) return toast("Chọn tab trang live ở bước 2 trước.");
  toast("Sang trình duyệt và bấm vào ô nhập bình luận…");
  const r = await api.web_teach_box(tab);
  if (!r.ok) return toast(r.error);
  settings = r.settings; renderBoxTaught(); toast(`Đã nhớ ô bình luận của ${r.cfg.host}`);
});
$("#boxTest").addEventListener("click", async () => {
  const r = await api.web_test_post($("#boxTestText").value);
  toast(r.ok ? `Đã gõ thử lên ${r.host}` : r.error);
});

// ---------- lấy sản phẩm từ giỏ live ----------
let cartItems = [];
$("#cartImport").addEventListener("click", async () => {
  const tab = $("#webTab").value;
  if (!tab) return toast("Chọn tab đang mở giỏ hàng / danh sách sản phẩm ở bước 2.");
  const b = $("#cartImport"); b.disabled = true; b.textContent = "⏳ Đang đọc trang…";
  try {
    const r = await api.web_import_products(tab);
    if (!r.ok) { toast(r.error); $("#cartList").innerHTML = ""; return; }
    cartItems = r.products;
    const have = new Set((settings.products || []).map((p) => (p.platform_name || p.name || "").toLowerCase()));
    $("#cartList").innerHTML = cartItems.map((p, i) => `<label class="cart-row"><input type="checkbox" data-ci="${i}" ${have.has((p.platform_name || p.name).toLowerCase()) ? "" : "checked"}>
      <span><b>${esc(p.name)}</b> <span class="hint">${esc(p.price || "")}${have.has((p.platform_name || p.name).toLowerCase()) ? " · đã có" : ""}</span><br><span class="hint">${esc(p.desc || "")}</span></span></label>`).join("")
      + `<div class="inline" style="margin-top:8px"><button class="btn primary sm" id="cartAdd" type="button">+ Thêm sản phẩm đã tích</button></div>`;
  } finally { b.disabled = false; b.textContent = "🛒 Lấy sản phẩm từ tab đang chọn"; }
});
document.addEventListener("click", async (e) => {
  if (!e.target.closest("#cartAdd")) return;
  const pick = $$("#cartList [data-ci]").filter((x) => x.checked).map((x) => cartItems[+x.dataset.ci]);
  if (!pick.length) return toast("Chưa tích sản phẩm nào.");
  const products = [...(settings.products || []), ...pick.map((p) => ({ name: p.name, price: p.price, desc: p.desc, platform_name: p.platform_name || p.name, script: [] }))];
  settings = await api.save_settings({ products });
  fillForm();
  $("#cartList").innerHTML = "";
  toast(`Đã thêm ${pick.length} sản phẩm — vào trang Sản phẩm để bổ sung kịch bản/ưu đãi`);
});
$$(".nav-item").forEach((b) => b.addEventListener("click", () => { if (b.dataset.page === "sources") { renderAccounts(); renderBoxTaught(); } }));
setTimeout(() => { try { renderAccounts(); renderBoxTaught(); } catch (e) { /* trang chưa sẵn sàng */ } }, 800);

// ---------- thiết kế giọng ----------
// đặc điểm -> giọng gốc offline + cao độ (Hz) + tốc độ (%)
const VD_OPTS = {
  gender: [["female", "Nữ"], ["male", "Nam"]],
  age: [["kid", "Trẻ em"], ["teen", "Thiếu niên"], ["young", "Thanh niên"], ["middle", "Trung niên"], ["old", "Cao tuổi"]],
  tone: [["vlow", "Rất trầm"], ["low", "Trầm"], ["mid", "Vừa"], ["high", "Cao"], ["vhigh", "Rất cao"]],
  style: [["slow", "Chậm rãi"], ["normal", "Bình thường"], ["lively", "Sôi nổi, nhanh"]],
};
const VD_AGE = { kid: [18, 5], teen: [8, 5], young: [0, 0], middle: [-6, -5], old: [-14, -12] };
const VD_TONE = { vlow: -12, low: -6, mid: 0, high: 6, vhigh: 12 };
const VD_STYLE = { slow: -12, normal: 0, lively: 12 };
const VD_BASE = { female: "vieneu:Ngọc Huyền", male: "vieneu:Minh Quân" };
const VD_BASE_NAME = { "vieneu:Ngọc Huyền": "Ngọc Huyền (nữ)", "vieneu:Minh Quân": "Minh Quân (nam)" };
let vdPick = { gender: "female", age: "young", tone: "mid", style: "normal" };
let vdList = [];
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
function vdCalc(p) {
  const [ap, ar] = VD_AGE[p.age] || [0, 0];
  return {
    voice: VD_BASE[p.gender] || VD_BASE.female,
    pitch: clamp(Math.round((ap + (VD_TONE[p.tone] || 0)) / 2) * 2, -40, 40),
    rate: clamp(Math.round((ar + (VD_STYLE[p.style] || 0)) / 5) * 5, -50, 50),
  };
}
const vdLabel = (k, v) => ((VD_OPTS[k].find((o) => o[0] === v) || [])[1] || "");
const vdDesc = (p) => ["gender", "age", "tone", "style"].map((k) => vdLabel(k, p[k])).filter(Boolean).join(" · ");
const sgn = (n, u) => `${n > 0 ? "+" : ""}${n}${u}`;
function vdChips() {
  $$("[data-vd-k]").forEach((box) => {
    const k = box.dataset.vdK;
    box.innerHTML = VD_OPTS[k].map(([v, t]) => `<button type="button" class="vd-chip ${vdPick[k] === v ? "on" : ""}" data-vd-v="${v}">${t}</button>`).join("");
  });
  const c = vdCalc(vdPick);
  $("#vdSum").innerHTML = `Giọng gốc <b>${VD_BASE_NAME[c.voice]}</b> · cao độ <b>${sgn(c.pitch, " Hz")}</b> · tốc độ <b>${sgn(c.rate, "%")}</b>`;
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-vd-v]");
  if (!b) return;
  vdPick[b.closest("[data-vd-k]").dataset.vdK] = b.dataset.vdV;
  vdChips();
});
$("#vdPlay").addEventListener("click", async () => {
  const c = vdCalc(vdPick);
  const r = await api.voice_design_test($("#vdText").value.trim(), c.voice, c.pitch, c.rate);
  toast(r && r.ok ? "Đang đọc thử… (lần đầu chờ ~15 giây để bật giọng offline)" : (r && r.error) || "Lỗi");
});
$("#vdSave").addEventListener("click", async () => {
  const c = vdCalc(vdPick);
  const name = $("#vdName").value.trim() || vdDesc(vdPick);
  const old = vdList.findIndex((d) => d.name.toLowerCase() === name.toLowerCase());
  const rec = { name, ...c, ...vdPick, created: new Date().toLocaleString("vi-VN", { hour12: false }) };
  if (old >= 0) vdList[old] = rec; else vdList.unshift(rec);
  $("#vdName").value = "";
  vdRender();
  await save();
  toast(`Đã lưu giọng «${name}» — bấm «Giọng chính» để dùng.`);
});
function vdRender() {
  $("#vdCount").textContent = `${vdList.length} giọng`;
  const v1 = settings.voice, p1 = Number(settings.voice_pitch) || 0, r1 = Number(settings.rate) || 0;
  const v2 = settings.voice2, p2 = Number(settings.voice2_pitch) || 0;
  $("#vdList").innerHTML = vdList.length ? vdList.map((d, i) => {
    const main = d.voice === v1 && d.pitch === p1 && d.rate === r1, sub = d.voice === v2 && d.pitch === p2 && v2 !== v1;
    return `<div class="vt-row vd-cols">
      <span><b>${esc(d.name)}</b>${main ? ' <span class="tagx ok">giọng chính</span>' : ""}${sub ? ' <span class="tagx src">người phụ</span>' : ""}</span>
      <span class="hint">${esc(vdDesc(d))}</span>
      <span>${esc(VD_BASE_NAME[d.voice] || d.voice)}</span>
      <span>${sgn(d.pitch, " Hz")}</span>
      <span>${sgn(d.rate, "%")}</span>
      <span class="vd-act">
        <button class="btn sm ghost" data-vdl-play="${i}" type="button" title="Nghe thử">▶</button>
        <button class="btn sm" data-vdl-use="${i}" type="button">Giọng chính</button>
        <button class="btn sm ghost" data-vdl-use2="${i}" type="button">Người phụ</button>
        <button class="btn sm danger-o" data-vdl-del="${i}" type="button">Xóa</button>
      </span>
    </div>`;
  }).join("") : `<p class="hint vt-empty">Chưa có giọng nào. Chọn đặc điểm ở trên, nghe thử rồi bấm «Lưu giọng».</p>`;
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-vdl-play],[data-vdl-use],[data-vdl-use2],[data-vdl-del]");
  if (!b) return;
  const i = Number(b.dataset.vdlPlay ?? b.dataset.vdlUse ?? b.dataset.vdlUse2 ?? b.dataset.vdlDel), d = vdList[i];
  if (!d) return;
  if (b.dataset.vdlPlay != null) { api.voice_design_test($("#vdText").value.trim(), d.voice, d.pitch, d.rate); return; }
  if (b.dataset.vdlDel != null) {
    if (!confirm(`Xóa giọng «${d.name}»?`)) return;
    vdList.splice(i, 1);
  } else if (b.dataset.vdlUse != null) {
    $$("[data-key=voice]").forEach((x) => (x.value = d.voice));
    $$("[data-key=voice_pitch]").forEach((x) => (x.value = d.pitch));
    $$("[data-key=rate]").forEach((x) => (x.value = d.rate));
    $("#rateVal").textContent = d.rate;
    $$(".rateVal2").forEach((x) => (x.textContent = d.rate));
    toast(`Đã dùng «${d.name}» làm giọng chính.`);
  } else {
    $$("[data-key=voice2]").forEach((x) => (x.value = d.voice));
    $$("[data-key=voice2_pitch]").forEach((x) => (x.value = d.pitch));
    toast(`Đã dùng «${d.name}» làm giọng người phụ (tốc độ dùng chung với giọng chính).`);
  }
  vdLabels();
  await save();
  vdRender();
  vmNowRender();
});
function vdLabels() {
  $("#pitchVal").textContent = $("[data-key=voice_pitch]").value;
  $("#pitch2Val").textContent = $("[data-key=voice2_pitch]").value;
}
$("[data-key=voice_pitch]").addEventListener("input", vdLabels);
$("[data-key=voice2_pitch]").addEventListener("input", vdLabels);
vdChips();

// ---------- chỉnh cằm ----------
(function () {
  const r = $("#chinRange");
  const show = () => ($("#chinVal").textContent = (+r.value > 0 ? "+" : "") + (+r.value).toFixed(2));
  setTimeout(() => { r.value = settings.avatar_chin || 0; show(); }, 700);
  let tm = null;
  r.addEventListener("input", () => {
    show();
    clearTimeout(tm);
    tm = setTimeout(async () => {
      const res = await api.avatar_set_chin(+r.value);
      settings.avatar_chin = +r.value;
      if (res.live) toast("Đã áp chỉnh cằm cho câu dựng mới");
    }, 300);
  });
})();

// ---------- Avatar & Studio: thư viện avatar, kết nối, preview, lipsync ----------
let avLib = [], avSel = "", avPickedList = [], lsAudioPath = "";
// tab con trong một thẻ (không đụng tab chính của trang)
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-stab-go]");
  if (b) stabGo(b.dataset.stabGo);
  if (e.target.closest("[data-ptab-go],[data-stab-go],.nav-item")) setTimeout(atPlace, 0);
});
function stabGo(name) {
  const box = $(`[data-stab="${name}"]`);
  const root = box && box.closest(".stabs-box");
  if (!root) return;
  root.querySelectorAll("[data-stab]").forEach((x) => x.classList.toggle("on", x.dataset.stab === name));
  root.querySelectorAll("[data-stab-go]").forEach((x) => x.classList.toggle("on", x.dataset.stabGo === name));
  setTimeout(atPlace, 0);
}
function atPlace() {  // khung tiến trình (kiểm tra video, chấm khẩu hình, xuất video...) đi theo tab đang mở
  const slot = $$("#page-avatar .at-slot").find((x) => x.offsetParent !== null);
  if (slot && $("#atJob").parentElement !== slot) slot.appendChild($("#atJob"));
}
// chế độ vận hành
function avModeRender() {
  const real = $("#avRealOn").checked;
  $$("[data-av-mode]").forEach((b) => b.classList.toggle("on", (b.dataset.avMode === "real") === real));
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-av-mode]");
  if (!b) return;
  $$("[data-key=avatar_real_enabled]").forEach((x) => (x.checked = b.dataset.avMode === "real"));
  avModeRender();
  await save();
  toast(b.dataset.avMode === "real" ? "Chế độ avatar người thật — bấm ▶ Khởi động avatar ở tab Xem trước & nói thử." : "Chế độ avatar 2D — thêm link «Avatar» của overlay vào phần mềm live.");
});
// thư viện
const avName = (p) => ((avLib.find((a) => a.path === p) || {}).name || (p ? p.split(/[\\/]/).pop() : ""));
async function avLoad() {
  try { const x = await api.avatar_library(true); avLib = Array.isArray(x) ? x : []; } catch (e) { return; }
  if (!avLib.some((a) => a.path === avSel)) avSel = (avLib.find((a) => a.main) || {}).path || "";
  avRenderAll();
}
function avRenderAll() {
  avGridRender();
  const main = avLib.find((a) => a.main);
  $("#avCount").textContent = avLib.length;
  $("#avUsing").innerHTML = main ? `<span class="ok">Đang dùng:</span> <b>${esc(main.name)}</b> · ${avLib.length} avatar` : `${avLib.length} avatar · chưa chọn avatar dùng cho live`;
  const sel = avLib.find((a) => a.path === avSel);
  const btn = $("#avUseSel");
  btn.disabled = !sel || sel.main || !sel.exists;
  btn.textContent = sel && !sel.main ? `Dùng avatar ${sel.name}` : "Dùng avatar đã chọn";
  const opts = avLib.filter((a) => a.exists).map((a) => `<option value="${esc(a.path)}">${esc(a.name)}${a.prepared ? "" : " (chưa chuẩn bị)"}</option>`).join("");
  const ms = $("#avMainSel");
  ms.innerHTML = opts || '<option value="">— chưa có avatar, thêm ở tab Avatar —</option>';
  ms.value = main ? main.path : "";
  $("#avMainThumb").src = (main && main.thumb) || "";
  $("#avMainThumb").style.visibility = main && main.thumb ? "visible" : "hidden";
  $("#avMainInfo").textContent = main ? `${main.prepared ? "✅ Đã chuẩn bị" : "⚠ Chưa chuẩn bị — bấm ⚙ Chuẩn bị trên thẻ avatar (tab Avatar) khi avatar đang chạy"} · ${main.size_mb} MB · ${main.path}` : "";
  const ls = $("#lsAvatar"), lsv = ls.value;
  ls.innerHTML = opts || '<option value="">— chưa có avatar —</option>';
  ls.value = lsv && avLib.some((a) => a.path === lsv) ? lsv : (main ? main.path : (avLib[0] || {}).path || "");
  $("#avPrevName").textContent = main ? `Avatar: ${main.name}` : "";
}
function avGridRender() {
  const q = $("#avSearch").value.trim().toLowerCase();
  const list = avLib.filter((a) => !q || a.name.toLowerCase().includes(q));
  $("#avGrid").innerHTML = list.length ? list.map((a) => `
    <div class="av-card ${a.path === avSel ? "sel" : ""} ${a.main ? "main" : ""} ${a.exists ? "" : "gone"}" data-avc="${esc(a.path)}" title="${esc(a.path)}">
      <div class="av-thumb">${a.thumb ? `<img src="${a.thumb}" alt="">` : `<span>${a.exists ? "🎬" : "⚠"}</span>`}</div>
      <b class="av-cn">${esc(a.name)}</b>
      <div class="av-tags">${a.vip ? '<span class="tagx ok" title="Đã train riêng cho người này">💎 độc quyền</span>' : ""}${a.main ? '<span class="tagx ok">đang dùng</span>' : ""}${!a.exists ? '<span class="tagx no">mất file</span>' : a.prepared ? '<span class="tagx run">đã chuẩn bị</span>' : '<span class="tagx warn">chưa chuẩn bị</span>'}</div>
      <div class="av-cact">
        <button class="btn sm" data-avc-use type="button" title="Dùng cho live" ${a.exists && !a.main ? "" : "disabled"}>Dùng</button>
        <button class="btn sm ghost" data-avc-prep type="button" title="Chuẩn bị (cần avatar đang chạy)" ${a.exists ? "" : "disabled"}>⚙</button>
        <button class="btn sm ghost" data-avc-check type="button" title="Kiểm tra video" ${a.exists ? "" : "disabled"}>🔍</button>
        <button class="btn sm ghost" data-avc-ren type="button" title="Đổi tên">✏</button>
        <button class="btn sm danger-o" data-avc-del type="button" title="Bỏ khỏi thư viện">✕</button>
      </div>
    </div>`).join("") : `<p class="hint">${avLib.length ? "Không có avatar khớp." : "Chưa có avatar. Chọn video người dẫn ở khung bên trái rồi bấm «Thêm vào thư viện avatar»."}</p>`;
}
$("#avSearch").addEventListener("input", avGridRender);
async function avUse(path) {
  const r = await api.avatar_use(path);
  if (!r.ok) return toast(r.error);
  settings = r.settings;
  avSel = path;
  await avLoad();
  toast(r.live ? `Đang đổi sang avatar ${avName(path)} (xong câu đang nói)…` : `Đã chọn avatar ${avName(path)} cho live.`);
}
$("#avGrid").addEventListener("click", async (e) => {
  const card = e.target.closest("[data-avc]");
  if (!card) return;
  const p = card.dataset.avc;
  if (e.target.closest("[data-avc-use]")) return avUse(p);
  if (e.target.closest("[data-avc-prep]")) { const r = await api.avatar_prepare(p); return toast(r.ok ? "Đang chuẩn bị avatar (chạy card đồ họa vài phút, xem nhật ký)…" : r.error); }
  if (e.target.closest("[data-avc-check]")) {
    const r = await api.avatar_check_video(p);
    if (r && !r.ok) return toast(r.error);
    stabGo("av-tasks"); $("#atResult").innerHTML = ""; atShown = 0; atPoll(); return;
  }
  if (e.target.closest("[data-avc-ren]")) {
    const n = prompt("Tên mới cho avatar:", avName(p));
    if (n == null || !n.trim()) return;
    const r = await api.avatar_rename(p, n.trim());
    if (r.ok) { settings = r.settings; avLoad(); }
    return;
  }
  if (e.target.closest("[data-avc-del]")) {
    if (!confirm(`Bỏ avatar «${avName(p)}» khỏi thư viện? (file video không bị xóa)`)) return;
    const r = await api.avatar_remove(p);
    if (r.ok) { settings = r.settings; avLoad(); }
    return;
  }
  avSel = p;
  avRenderAll();
});
$("#avUseSel").addEventListener("click", () => avSel && avUse(avSel));
$("#avMainSel").addEventListener("change", (e) => e.target.value && avUse(e.target.value));
$("#avPickNew").addEventListener("click", async () => {
  const r = await api.pick_files("video");
  if (!r || !r.ok) return;
  avPickedList = r.values;
  $("#avPicked").textContent = `Đã chọn ${avPickedList.length} video: ` + avPickedList.map((v) => v.split(/[\\/]/).pop()).join(", ");
});
$("#avCreate").addEventListener("click", async () => {
  if (!avPickedList.length) return toast("Chọn video người dẫn trước.");
  const r = await api.avatar_add(avPickedList, $("#avName").value.trim(), $("#avAgree").checked);
  if (!r.ok) return toast(r.error);
  settings = r.settings;
  const first = avPickedList[0];
  avPickedList = []; $("#avName").value = ""; $("#avPicked").textContent = "Chưa chọn video.";
  avSel = first;
  await avLoad();
  toast(`Đã thêm ${r.added} avatar — đang kiểm tra video…`);
  const c = await api.avatar_check_video(first);
  if (c && c.ok !== false) { stabGo("av-tasks"); $("#atResult").innerHTML = ""; atShown = 0; atPoll(); }
});
// trạng thái avatar ở thanh trên + tab Kết nối + danh sách việc
function arExtra(st) {
  const state = { idle: "đang nghỉ", speaking: "đang nói", rendering: "đang dựng" }[st.state] || "";
  const pill = $("#avPill");
  pill.className = "av-pill " + (st.running ? "on" : st.want ? "run" : "");
  pill.textContent = st.running ? `● Avatar đang chạy${state ? " · " + state : ""}${st.gen_fps ? ` · ${st.gen_fps} khung/giây` : ""}` : st.want ? "● Avatar đang khởi động…" : "● Avatar chưa chạy";
  const vc = $("#avVcamSt");
  vc.className = "av-way-st " + (st.running && st.vcam ? "on" : "");
  vc.textContent = st.running ? (st.vcam ? `● Đang phát qua camera ảo: ${st.vcam}` : "⚠ Chưa mở được camera ảo — cài OBS Studio") : "● Avatar chưa chạy";
  $("#avTaskSvc").innerHTML = `<b>Dịch vụ avatar</b><div class="hint">${st.running ? `Đang chạy (${state || "sẵn sàng"}) · đã dựng sẵn ${st.cache_items ?? 0} câu · đã nói ${st.spoken ?? 0}` : st.want ? "Đang khởi động…" : (st.problems && st.problems.length ? "⚠ " + esc(st.problems.join(" ")) : "Chưa chạy.")}</div>`;
}
// đồng hồ xem trước (giống đồng hồ trên live)
function avClockTick() {
  const box = $("#avClockPrev");
  if (!box || !box.offsetParent) return;
  const n = new Date(), p = (x) => String(x).padStart(2, "0");
  const st = $("[data-key=clock_style]").value || "classic", sz = $("[data-key=clock_size]").value || "m", al = $("[data-key=clock_align]").value || "left";
  box.style.justifyContent = { left: "flex-start", center: "center", right: "flex-end" }[al];
  box.innerHTML = `<div class="clk ${st} ${sz}"><span class="tm">${p(n.getHours())}:${p(n.getMinutes())}:${p(n.getSeconds())}</span><span class="dt">${["CN", "T2", "T3", "T4", "T5", "T6", "T7"][n.getDay()]}, ${p(n.getDate())}/${p(n.getMonth() + 1)}/${n.getFullYear()}</span></div>`;
  box.classList.toggle("dim", !$("[data-key=clock_enabled]").checked);
}
setInterval(avClockTick, 1000);
document.addEventListener("change", (e) => { if (e.target.matches("[data-key^=clock_]")) avClockTick(); });
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-copy-in]");
  if (!b) return;
  const v = ($("#" + b.dataset.copyIn) || {}).value;
  if (!v) return toast("Bật overlay (tab Kết nối, mục Overlay) rồi bấm Lưu để có link.");
  try { await navigator.clipboard.writeText(v); toast("Đã copy link"); } catch { toast(v); }
});
// preview: cho avatar nói thử
$("#avSay").addEventListener("click", async () => {
  await save();
  api.test_voice($("#avSayText").value.trim());
  toast("Đang đọc thử…");
});
// lipsync studio
$("#lsPick").addEventListener("click", async () => {
  const r = await api.pick_file("audio");
  if (!r || !r.ok) return;
  lsAudioPath = r.value;
  $("#lsAudio").textContent = r.value.split(/[\\/]/).pop();
});
async function lsLoad() {
  let list = [];
  try { const x = await api.avatar_exports(); list = Array.isArray(x) ? x : []; } catch (e) { return; }
  $("#lsClear").disabled = !list.length;
  $("#lsList").innerHTML = list.length ? list.map((v) => `
    <div class="vc-item ls-item">
      <span class="vc-ic">🎞</span>
      <div class="vc-info"><b>${esc(v.name)}</b><div class="hint">${v.size_mb} MB · ${esc(v.at)}</div></div>
      <div class="vc-act">
        <button class="btn sm" data-open="${esc(v.path)}" type="button">▶ Mở</button>
        <button class="btn sm ghost" data-ls-folder="${esc(v.path)}" type="button" title="Mở thư mục">📂</button>
        <button class="btn sm danger-o" data-ls-del="${esc(v.path)}" type="button">Xóa</button>
      </div>
    </div>`).join("") : `<p class="hint vt-empty">Chưa có video nào được xuất. Chọn avatar, file âm thanh rồi bấm «Xuất video».</p>`;
}
$("#lsList").addEventListener("click", async (e) => {
  const f = e.target.closest("[data-ls-folder]"), d = e.target.closest("[data-ls-del]");
  if (f) api.open_path(f.dataset.lsFolder.replace(/[\\/][^\\/]+$/, ""));
  if (d) { if (!confirm("Xóa video này?")) return; await api.avatar_export_delete(d.dataset.lsDel, false); lsLoad(); }
});
$("#lsClear").addEventListener("click", async () => {
  if (!confirm("Xóa tất cả video đã xuất?")) return;
  const r = await api.avatar_export_delete("", true);
  toast(`Đã xóa ${r.removed} video`);
  lsLoad();
});
$("#lsReload").addEventListener("click", lsLoad);
// mở trang thì nạp thư viện / video đã xuất
$$(".nav-item").forEach((b) => b.addEventListener("click", () => { if (b.dataset.page === "avatar") { avLoad(); lsLoad(); arPoll(); avModeRender(); } }));
setTimeout(() => { try { avModeRender(); avLoad(); lsLoad(); atPlace(); } catch (e) { /* chưa sẵn sàng */ } }, 900);
setTimeout(() => { tpPlace(); tpRender(); }, 300);
document.addEventListener("change", (e) => { if (e.target.matches("#voiceSelect,[data-key=live_platform],[data-key=avatar_real_enabled]")) setTimeout(tpRender, 50); });

// ---------- TikTok LIVE Studio ----------
async function studioRefresh() {
  try {
    const st = await api.studio_status();
    $("#studioState").textContent = !st.installed ? "Chưa thấy LIVE Studio trên máy" : st.running ? "● LIVE Studio đang mở" : "LIVE Studio chưa mở";
  } catch (e) { /* bỏ qua */ }
}
$("#studioOpen").addEventListener("click", async () => {
  const r = await api.studio_open();
  toast(!r.ok ? r.error : r.already ? "LIVE Studio đang mở sẵn" : "Đang mở TikTok LIVE Studio…");
  setTimeout(studioRefresh, 4000);
});
let stmTimer = null;
function stmRender(r) {
  const ico = { ok: "✓", run: "…", warn: "!", bad: "✕" };
  $("#stmSteps").innerHTML = (r.steps || []).map((s) => `<div class="stm-step ${s.state}"><span class="stm-ico">${ico[s.state] || ""}</span>
    <b>${esc(s.label)}</b><span class="hint">${esc(s.detail || "")}</span></div>`).join("");
  $("#stmFix").classList.toggle("hidden", !(r.steps || []).some((s) => s.key === "vcam" && s.fix));
  const img = $("#stmPrev");
  if (r.preview) { if (img.dataset.src !== r.preview) { img.src = r.preview; img.dataset.src = r.preview; } img.classList.remove("hidden"); $("#stmPrevNote").classList.add("hidden"); }
  else { img.removeAttribute("src"); delete img.dataset.src; img.classList.add("hidden"); $("#stmPrevNote").classList.remove("hidden"); }
}
async function stmPoll() {
  if ($("#studioModal").classList.contains("hidden")) { clearInterval(stmTimer); stmTimer = null; return; }
  try { stmRender(await api.studio_with_avatar(false)); } catch (e) { /* bỏ qua */ }
}
function stmClose() {
  $("#studioModal").classList.add("hidden");
  const img = $("#stmPrev"); img.removeAttribute("src"); delete img.dataset.src;  // ngắt luồng xem trước
  clearInterval(stmTimer); stmTimer = null;
}
$("#studioAvatar").addEventListener("click", async () => {
  await save();
  $("#studioModal").classList.remove("hidden");
  $("#stmSteps").innerHTML = '<span class="hint">Đang chuẩn bị…</span>';
  stmRender(await api.studio_with_avatar(true));
  clearInterval(stmTimer); stmTimer = setInterval(stmPoll, 3000);
  setTimeout(studioRefresh, 4000);
});
$("#stmAgain").addEventListener("click", stmPoll);
$("#stmFix").addEventListener("click", async () => {
  const r = await api.vcam_fix();
  toast(r && r.ok ? "Đã sửa camera ảo" : (r && r.error) || "Không sửa được camera ảo");
  stmPoll();
});
$("#stmClose").addEventListener("click", stmClose);
$("#stmDone").addEventListener("click", stmClose);
$("#studioModal").addEventListener("click", (e) => { if (e.target.id === "studioModal") stmClose(); });
$("#captchaNot").addEventListener("click", async () => {
  await api.studio_ignore();
  captchaHosts.delete("TikTok LIVE Studio"); renderCaptcha();
  toast("Đã bỏ qua hộp thoại này");
});
setInterval(studioRefresh, 15000);
setTimeout(studioRefresh, 1500);

// ---------- chỉ live một sàn: ẩn phần của sàn khác ----------
const PLAT_NAME = { tiktok: "TikTok", shopee: "Shopee", facebook: "Facebook" };
function curPlat() { return (settings && settings.live_platform) || "tiktok"; }
function applyPlatform() {
  const p = curPlat();
  $$("[data-plat]").forEach((el) => el.classList.toggle("plat-off", !el.dataset.plat.split(/\s+/).includes(p)));
  $("#platNow").textContent = PLAT_NAME[p];
  $$(".web-chip-label").forEach((el) => (el.textContent = p === "facebook" ? "Facebook cá nhân" : "Shopee"));
  $("#webCardTitle").textContent = { tiktok: "Công cụ TikTok trên trình duyệt của app (ghim, gõ trả lời, lấy giỏ hàng)",
    shopee: "Shopee Live (qua trình duyệt của app)", facebook: "Facebook cá nhân / công cụ trên trình duyệt" }[p];
  $("#platConnectHint").textContent = p === "shopee" ? "Shopee Live: kết nối qua trình duyệt của app" : "Facebook: Fanpage dùng token, trang cá nhân dùng trình duyệt";
  try { renderAccounts(); } catch (e) { /* chưa sẵn sàng */ }
  try { rdSoon(); } catch (e) { /* chưa sẵn sàng */ }
  try { loginRender(); } catch (e) { /* chưa sẵn sàng */ }
}
setTimeout(applyPlatform, 700);

// ---------- trang Đăng nhập ----------
const LP_NAME = { tiktok: "TikTok", shopee: "Shopee", facebook: "Facebook" };
function lpAgo(at) {
  if (!at) return "";
  const s = Math.round(Date.now() / 1000 - at);
  return s < 60 ? "vừa xong" : s < 3600 ? `${Math.round(s / 60)} phút trước` : `${Math.round(s / 3600)} giờ trước`;
}
function loginRender() {
  const info = settings.login_info || {}, urls = settings.live_urls || {}, cur = curPlat();
  $("#loginPlat").value = cur;
  $$(".login-card").forEach((c) => {
    const p = c.dataset.lp, i = info[p];
    c.classList.toggle("now", p === cur);
    const st = c.querySelector("[data-lp-state]");
    if (c.dataset.busy) return;
    st.innerHTML = !i ? 'Trạng thái: <span class="hint">chưa kiểm tra</span>'
      : i.logged ? `Trạng thái: <span class="lc-ok">Đã đăng nhập</span>${i.name ? " · " + esc(i.name) : ""} <span class="hint">· ${lpAgo(i.at)}</span>`
      : `Trạng thái: <span class="lc-no">Chưa đăng nhập</span> <span class="hint">· ${lpAgo(i.at)}</span>`;
    const u = c.querySelector("[data-lp-url]");
    if (document.activeElement !== u) u.value = urls[p] || "";
  });
  if (settings.browser_use_vcam && api.vcam_status) api.vcam_status().then((v) => {
    $("#loginVcam").innerHTML = v.state === "ok" ? '<span class="lc-ok">Camera ảo sẵn sàng</span> · bật người dẫn ảo (trang Người dẫn ảo) để camera có hình'
      : `<span class="lc-no">Camera ảo chưa dùng được</span> · ${esc(v.detail || "")} (sửa ở trang Người dẫn ảo)`;
  }).catch(() => {});
  else $("#loginVcam").textContent = "";
  api.web_status().then((w) => {
    const acc = (w.account || "").replace("plat_", "");
    $("#loginBrowser").textContent = w.open ? `● Trình duyệt của app đang mở${LP_NAME[acc] ? " (" + LP_NAME[acc] + ")" : ""}` : "";
  }).catch(() => {});
}
async function loginCheck(p) {
  const c = $(`.login-card[data-lp="${p}"]`);
  c.dataset.busy = "1";
  c.querySelector("[data-lp-state]").innerHTML = 'Trạng thái: <span class="hint">đang kiểm tra…</span>';
  try {
    const r = await api.login_check(p);
    delete c.dataset.busy;
    if (!r.ok) { c.querySelector("[data-lp-state]").innerHTML = `Trạng thái: <span class="lc-no">${esc(r.error)}</span>`; return; }
    settings = r.settings;
  } finally { delete c.dataset.busy; }
  loginRender();
  if (p === curPlat()) { psNickRender(); psAutoNick(); }
}
$("#loginPlat").addEventListener("change", () => {
  const pp = $("#platPick");
  pp.value = $("#loginPlat").value;
  pp.dispatchEvent(new Event("change"));
  setTimeout(loginRender, 600);
});
$(".login-grid").addEventListener("click", async (e) => {
  const c = e.target.closest(".login-card");
  if (!c) return;
  const p = c.dataset.lp;
  if (e.target.closest("[data-lp-check]")) return loginCheck(p);
  const kind = e.target.closest("[data-lp-login]") ? "login" : e.target.closest("[data-lp-live]") ? "live" : "";
  if (!kind) return;
  await save();
  const r = await api.login_open(p, kind);
  if (!r.ok) return toast(r.error);
  toast(kind === "login" ? `Đã mở trang đăng nhập ${LP_NAME[p]} — đăng nhập xong bấm ↻ Kiểm tra` : `Đã mở cửa sổ live ${LP_NAME[p]}`);
  setTimeout(loginRender, 1500);
});
$(".login-grid").addEventListener("change", async (e) => {
  const u = e.target.closest("[data-lp-url]");
  if (!u) return;
  const urls = { ...(settings.live_urls || {}) };
  urls[u.closest(".login-card").dataset.lp] = u.value.trim();
  settings = await api.save_settings({ live_urls: urls });
});
$("#loginClose").addEventListener("click", async () => { await api.web_close(); loginRender(); });
$$(".nav-item").forEach((b) => b.addEventListener("click", () => {
  if (b.dataset.page !== "login") return;
  loginRender();
  const i = (settings.login_info || {})[curPlat()];
  if (!i || Date.now() / 1000 - i.at > 600) loginCheck(curPlat());  // tự kiểm tra sàn đang chọn (tối đa 10 phút/lần)
}));
setTimeout(() => { try { loginRender(); } catch (e) { /* chưa sẵn sàng */ } }, 900);

// ---------- chấm trạng thái trên thanh bên ----------
function navDots(r) {
  const st = {};
  (r && r.items || []).forEach((i) => (st[i.id] = i.state));
  const li = ((settings && settings.login_info) || {})[curPlat()];
  st.login = li ? (li.logged ? "ok" : "bad") : "warn";
  $$(".nav-dot").forEach((d) => {
    const v = st[d.dataset.dot];
    d.className = "nav-dot" + (v ? " " + v : "");
    d.title = { ok: "Xong", warn: "Cần kiểm tra", bad: "Chưa xong", run: "Đang chạy", off: "Đang tắt" }[v] || "";
  });
}
const _renderReady = renderReady;
renderReady = function (r) { _renderReady(r); navDots(r); navDotsMerge(); };

// ---------- nhãn có số (vd "Tốc độ (0%)") không bị gãy thành nhiều dòng ----------
(function joinLabelText() {
  const isField = (n) => n.nodeType === 1 && (n.matches("input,select,textarea,div,.inline,button") || n.classList.contains("hint"));
  document.querySelectorAll("label:not(.tp-row)").forEach((lb) => {
    const head = [];
    for (const n of lb.childNodes) { if (isField(n)) break; head.push(n); }
    if (head.length < 2 || !head.some((n) => n.nodeType === 1)) return;
    const wrap = document.createElement("span");
    wrap.className = "lbl-row";
    lb.insertBefore(wrap, head[0]);
    head.forEach((n) => wrap.appendChild(n));
  });
})();

// ---------- Setup Live: điều khiển, cài đặt buổi live, audio & nhật ký ----------
// ô tích "bật/tắt" cho cài đặt dạng số (0 = tắt), vd đọc giờ mỗi N phút
function zeroSync() {
  document.querySelectorAll("[data-zero-for]").forEach((c) => {
    const n = document.querySelector(`#page-sources [data-key="${c.dataset.zeroFor}"]`);
    if (n) c.checked = Number(n.value) > 0;
  });
}
document.addEventListener("change", (e) => {
  const c = e.target.closest && e.target.closest("[data-zero-for]");
  if (c) {
    const k = c.dataset.zeroFor;
    const nums = document.querySelectorAll(`[data-key="${k}"]`);
    const cur = Number((nums[0] || {}).value) || 0;
    if (!c.checked && cur > 0) c.dataset.prev = cur;
    const v = c.checked ? (cur > 0 ? cur : Number(c.dataset.prev) || Number(c.dataset.default) || 1) : 0;
    nums.forEach((x) => (x.value = v));
    return;
  }
  const k = e.target.dataset && e.target.dataset.key;
  if (k && document.querySelector(`[data-zero-for="${k}"]`)) setTimeout(zeroSync, 0);
});
const PL_NAME = { tiktok: "TikTok", shopee: "Shopee", facebook: "Facebook" };
function suRender() {
  const st = document.getElementById("suState");
  if (!st) return;
  st.textContent = autoOn ? "đang chạy" : "đã tắt";
  st.className = "su-state " + (autoOn ? "on" : "");
  const b = document.getElementById("suStart");
  b.textContent = autoOn ? "■ Dừng" : "▶ Bắt đầu";
  b.classList.toggle("su-stop", autoOn);
  const pin = (document.getElementById("pinName") || {}).textContent || "—";
  const pos = (document.getElementById("pinPos") || {}).textContent || "";
  document.getElementById("suPinInfo").textContent = `Đang ghim: ${pin} ${pos}`.trim();
  const s2 = settings || {};
  const duo = s2.program_duo && s2.voice2;
  const v2 = duo ? ((document.querySelector(`#voice2Select option[value="${CSS.escape(s2.voice2)}"]`) || {}).textContent || s2.voice2) : "";
  document.getElementById("suDuoInfo").innerHTML = duo
    ? `Đang bật — giọng phụ <b>${esc(v2)}</b>. Đổi giọng / tắt live đôi ở <a href="#" data-goto="program">Kịch bản đọc</a>.`
    : `Đang tắt — bật «Live đôi» và chọn giọng phụ ở <a href="#" data-goto="program">Kịch bản đọc</a>.`;
  const nick = typeof loginNick === "function" ? loginNick() : "";
  document.getElementById("suIgnoreInfo").textContent = (nick ? `Luôn bỏ qua tài khoản đang đăng nhập (@${nick}). ` : "") + "Thêm nick của shop, tài khoản phụ… cách nhau dấu phẩy.";
}
document.getElementById("suStart").addEventListener("click", () => document.getElementById("btnAuto").click());
document.getElementById("suSkip").addEventListener("click", () => document.getElementById("btnSkip").click());
document.getElementById("suLogClear").addEventListener("click", () => { document.getElementById("log2").innerHTML = ""; });
document.getElementById("suCheck").addEventListener("click", async () => {
  const out = document.getElementById("suCheckOut");
  out.innerHTML = '<p class="hint">Đang kiểm tra…</p>';
  let r;
  try { r = await api.readiness(); } catch (e) { out.innerHTML = ""; return; }
  renderReady(r);
  const todo = r.items.filter((i) => i.state !== "ok" && (i.required || i.state === "bad"));
  out.innerHTML = !todo.length
    ? `<div class="su-check ok">✓ Sẵn sàng live — ${r.done}/${r.total} mục xong. Bấm <b>▶ Bắt đầu</b>.</div>`
    : `<div class="su-check"><b>Còn ${todo.length} việc cần xử lý:</b>` + todo.map((i) => `
        <div class="su-ck-row rd-${i.state}"><span><b>${esc(i.label)}</b> — ${esc(i.detail)}</span>
          <span class="rd-acts">${i.action ? `<button class="btn sm" data-rd-act="${i.action}" type="button">${esc(i.action_label)}</button>` : ""}${i.goto ? `<button class="btn ghost sm" data-goto="${i.goto}" type="button">Mở</button>` : ""}</span></div>`).join("") + "</div>";
});
function fmtDur(sec) { sec = Math.round(sec || 0); return sec >= 60 ? `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}` : `${sec}s`; }
async function suPoll() {
  let st;
  try { st = await api.program_status(); } catch (e) { return; }
  if (!st || !st.segments) return;
  suRender();
  const cur = st.segments.find((g) => g.current);
  const prod = (document.getElementById("pinName") || {}).textContent || "";
  document.getElementById("suNow").innerHTML = `Sản phẩm đang ghim: <b>${esc(prod || "—")}</b> · Đọc kịch bản: <b>${autoOn ? (cur ? "đang đọc" : "chờ đoạn") : "chưa chạy"}</b> · Audio mới còn <b>${fmtDur(st.fresh_sec)}</b>`;
  document.getElementById("suPlay").innerHTML = cur ? `Đang đọc đoạn: <b>${esc(cur.preview)}</b>… (${cur.lines} câu, ${fmtDur(cur.dur)})` : "";
  document.getElementById("suPlaying").innerHTML = cur
    ? `<div class="su-cur"><span class="tagx run">đang phát</span> <b>${esc(cur.product || "Câu chung")}</b><div>${esc(cur.preview)}…</div><div class="hint">${cur.lines} câu · ${fmtDur(cur.dur)} · đã phát ${cur.plays} lần</div></div>`
    : `<span class="hint">${autoOn ? "Đang chờ đoạn tiếp theo…" : "Chưa phát đoạn nào — bấm ▶ Bắt đầu."}</span>`;
  const q = st.segments.filter((g) => !g.current && g.plays === 0).reverse();
  const ready = q.filter((g) => g.status === "ready" || !g.status);
  document.getElementById("suQSum").textContent = `· ${ready.length} đoạn sẵn · ${fmtDur(ready.reduce((a, g) => a + (g.dur || 0), 0))}`;
  document.getElementById("suQueue").innerHTML = q.length ? q.slice(0, 8).map((g, i) => `
    <div class="su-q"><span class="vc-n">${i + 1}</span><div><b>${esc(g.product || "Câu chung")}</b>
      <div class="hint">${g.preview ? esc(g.preview) + "…" : g.status === "writing" ? "AI đang viết đoạn này…" : "—"}</div></div>
      <span class="tagx ${g.status === "error" ? "no" : g.status && g.status !== "ready" ? "warn" : g.usable ? "ok" : "src"}">${g.status === "writing" ? "AI đang viết" : g.status === "voice" ? "đang đọc thành audio" : g.status === "render" ? "đang dựng" : g.status === "error" ? "lỗi" : g.usable ? fmtDur(g.dur) : "chờ ghim"}</span></div>`).join("")
    + (q.length > 8 ? `<p class="hint">… và ${q.length - 8} đoạn nữa.</p>` : "")
    : `<p class="hint">Hàng đợi trống. ${st.enabled ? "AI sẽ tự viết đoạn mới khi cần." : "Bật «Tự viết thêm khi sắp hết» ở tab Thiết lập buổi live hoặc tạo ở trang Kịch bản đọc."}</p>`;
  document.getElementById("suEvents").innerHTML = (st.events || []).slice(-12).reverse().map((e) => `<div class="${esc(e.level || "")}">[${new Date((e.t || 0) * 1000).toLocaleTimeString("vi-VN", { hour12: false })}] ${esc(e.msg || "")}</div>`).join("") || '<span class="hint">Chưa có.</span>';
  const plan = st.plan || [];
  document.getElementById("suPlanInfo").textContent = (st.enabled ? "Đang bật. " : "Đang tắt. ")
    + (plan.length ? `Kế hoạch còn ${plan.length} đoạn chờ viết. ` : "")
    + (st.busy ? "AI đang viết/đọc đoạn mới… " : "")
    + (st.error ? `Lỗi gần nhất: ${st.error}` : "AI viết và đọc đoạn mới cho sản phẩm đang ghim; chưa có đoạn mới thì phát lại đoạn cũ.");
}
setInterval(() => { if (api && document.getElementById("page-sources").classList.contains("active")) suPoll(); }, 3000);
document.querySelectorAll(".nav-item").forEach((b) => b.addEventListener("click", () => { if (b.dataset.page === "sources" && api) { suRender(); zeroSync(); suPoll(); } }));
setTimeout(() => { try { suRender(); zeroSync(); } catch (e) { /* chưa sẵn sàng */ } }, 1000);
