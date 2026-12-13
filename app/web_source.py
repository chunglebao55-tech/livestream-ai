"""Read live comments from any web page (Shopee Live, Facebook profile live, YouTube...).

The app launches a separate Edge/Chrome window with its own profile (the user logs in there
themselves), then talks to it over the Chrome DevTools Protocol on localhost. The user "teaches"
the app once per site by clicking a commenter's name and a comment's text; the app derives CSS
selectors and then polls the page for new comment elements.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import urlparse

import httpx
from websockets.asyncio.client import connect as ws_connect

from .config import config_dir

Handler = Callable[[str, dict], Awaitable[None]]

PAGE_JS = r"""
(() => {
  if (window.__lsai) return 'ok';
  const L = window.__lsai = { cfg: null, seen: new WeakMap(), recent: new Map(), queue: [], timer: null };
  const stable = (c) => c && c.length < 40 && !/[0-9]{3,}|^css-|^sc-|^_[a-z0-9]{5,}$|:/.test(c);
  const sig = (el) => el.tagName.toLowerCase() + [...el.classList].filter(stable).sort().map((c) => '.' + CSS.escape(c)).join('');
  const txt = (el) => (el ? (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim() : '');
  function rel(item, el) {
    if (el === item) return ':scope';
    const parts = [];
    for (let n = el; n && n !== item; n = n.parentElement) parts.unshift(sig(n));
    return ':scope > ' + parts.join(' > ');
  }
  function lca(a, b) {
    const seen = new Set();
    for (let n = a; n; n = n.parentElement) seen.add(n);
    for (let n = b; n; n = n.parentElement) if (seen.has(n)) return n;
    return document.body;
  }
  function itemSelector(item) {
    const s = sig(item);
    if (s.includes('.')) return s;
    const p = item.parentElement;
    return (p.id ? '#' + CSS.escape(p.id) : sig(p)) + ' > ' + s;
  }
  function build(nameEl, textEl) {
    let item = lca(nameEl, textEl);
    for (let n = item; n && n.parentElement && n !== document.body; n = n.parentElement) {
      const s = sig(n);
      if ([...n.parentElement.children].filter((c) => sig(c) === s).length >= 2) { item = n; break; }
    }
    const cfg = { item: itemSelector(item), name: rel(item, nameEl), text: rel(item, textEl), host: location.host };
    cfg.count = document.querySelectorAll(cfg.item).length;
    cfg.sample = extract(item, cfg);
    return cfg;
  }
  function extract(el, cfg) {
    const q = (sel) => (sel === ':scope' ? el : el.querySelector(sel));
    let name = txt(q(cfg.name)), text = txt(q(cfg.text));
    if (cfg.name === cfg.text || !text) {
      const m = (text || name).match(/^(.{1,40}?)\s*[:：]\s*(.+)$/);
      if (m) { name = m[1]; text = m[2]; }
    } else if (name && text.startsWith(name)) {
      text = text.slice(name.length).replace(/^\s*[:：-]?\s*/, '');
    }
    return { name, text };
  }
  L.teach = () => new Promise((resolve) => {
    const bar = document.createElement('div');
    bar.style.cssText = 'position:fixed;z-index:2147483647;top:0;left:0;right:0;padding:12px;font:600 16px sans-serif;' +
      'background:#6c5cff;color:#fff;text-align:center;box-shadow:0 2px 12px #0006';
    bar.textContent = 'LiveMate: bấm vào TÊN người bình luận (Esc để hủy)';
    document.documentElement.appendChild(bar);
    let step = 0, nameEl = null, hovered = null;
    const over = (e) => { if (hovered) hovered.style.outline = ''; hovered = e.target; if (hovered !== bar) hovered.style.outline = '2px solid #fbbf24'; };
    const done = (val) => {
      document.removeEventListener('click', click, true);
      document.removeEventListener('mouseover', over, true);
      document.removeEventListener('keydown', key, true);
      if (hovered) hovered.style.outline = '';
      bar.remove();
      resolve(val);
    };
    const key = (e) => { if (e.key === 'Escape') done(null); };
    const click = (e) => {
      if (e.target === bar) return;
      e.preventDefault(); e.stopPropagation();
      if (step === 0) { nameEl = e.target; step = 1; bar.textContent = 'Tốt! Giờ bấm vào NỘI DUNG của chính bình luận đó'; }
      else done(build(nameEl, e.target));
    };
    document.addEventListener('click', click, true);
    document.addEventListener('mouseover', over, true);
    document.addEventListener('keydown', key, true);
  });
  // ----- dạy & bấm nút "Ghim" sản phẩm trên trang quản lý live của sàn -----
  function rowOf(el) {
    for (let n = el; n && n.parentElement && n !== document.body; n = n.parentElement) {
      const s = sig(n);
      if ([...n.parentElement.children].filter((c) => sig(c) === s).length >= 2 && txt(n).length > 3) return n;
    }
    return null;
  }
  L.teachPin = () => new Promise((resolve) => {
    const bar = document.createElement('div');
    bar.style.cssText = 'position:fixed;z-index:2147483647;top:0;left:0;right:0;padding:12px;font:600 16px sans-serif;' +
      'background:#3b82f6;color:#fff;text-align:center;box-shadow:0 2px 12px #0006';
    bar.textContent = 'LiveMate: bấm vào nút GHIM của một sản phẩm bất kỳ (Esc để hủy)';
    document.documentElement.appendChild(bar);
    let hovered = null;
    const over = (e) => { if (hovered) hovered.style.outline = ''; hovered = e.target; if (hovered !== bar) hovered.style.outline = '2px solid #ffd54f'; };
    const done = (v) => {
      document.removeEventListener('click', click, true); document.removeEventListener('mouseover', over, true);
      document.removeEventListener('keydown', key, true); if (hovered) hovered.style.outline = ''; bar.remove(); resolve(v);
    };
    const key = (e) => { if (e.key === 'Escape') done(null); };
    const click = (e) => {
      if (e.target === bar) return;
      e.preventDefault(); e.stopPropagation();
      let btn = e.target.closest('button,[role="button"],a') || e.target;
      const row = rowOf(btn);
      if (!row) { bar.textContent = 'Không nhận ra danh sách sản phẩm, hãy bấm đúng nút Ghim trong một dòng sản phẩm'; return; }
      done({ row: itemSelector(row), button: rel(row, btn), host: location.host,
             count: document.querySelectorAll(itemSelector(row)).length, sample: txt(row).slice(0, 80) });
    };
    document.addEventListener('click', click, true);
    document.addEventListener('mouseover', over, true);
    document.addEventListener('keydown', key, true);
  });
  const norm = (s) => s.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/đ/g, 'd').replace(/[^a-z0-9 ]+/g, ' ').trim();
  L.findPin = (cfg, name) => {
    const want = norm(name).split(/\s+/).filter((w) => w.length > 1);
    if (!want.length) return { ok: false, error: 'Tên sản phẩm trống' };
    let best = null, bestScore = 0;
    for (const row of document.querySelectorAll(cfg.row)) {
      const t = norm(txt(row));
      const score = want.filter((w) => t.includes(w)).length / want.length;
      if (score > bestScore) { best = row; bestScore = score; }
    }
    if (!best || bestScore < 0.6) return { ok: false, error: 'Không tìm thấy "' + name + '" trong danh sách trên trang' };
    const btn = cfg.button === ':scope' ? best : best.querySelector(cfg.button);
    if (!btn) return { ok: false, error: 'Không thấy nút Ghim ở dòng "' + name + '"' };
    btn.scrollIntoView({ block: 'center' });
    const r = btn.getBoundingClientRect();
    return { ok: true, x: r.left + r.width / 2, y: r.top + r.height / 2, matched: txt(best).slice(0, 80), score: bestScore };
  };
  // ----- dạy ô nhập bình luận (để app gõ câu trả lời) -----
  function pathOf(el) {
    const parts = [];
    for (let n = el; n && n !== document.documentElement; n = n.parentElement) {
      if (n.id && !/[0-9]{3,}/.test(n.id)) { parts.unshift('#' + CSS.escape(n.id)); break; }
      let s = sig(n);
      const sib = n.parentElement ? [...n.parentElement.children].filter((c) => sig(c) === s) : [];
      if (sib.length > 1) s += ':nth-of-type(' + ([...n.parentElement.children].filter((c) => c.tagName === n.tagName).indexOf(n) + 1) + ')';
      parts.unshift(s);
    }
    return parts.join(' > ');
  }
  const editable = (el) => el && el.closest('textarea,input[type="text"],input:not([type]),[contenteditable="true"],[contenteditable=""],[role="textbox"]');
  L.teachBox = () => new Promise((resolve) => {
    const bar = document.createElement('div');
    bar.style.cssText = 'position:fixed;z-index:2147483647;top:0;left:0;right:0;padding:12px;font:600 16px sans-serif;' +
      'background:#0a9d6e;color:#fff;text-align:center;box-shadow:0 2px 12px #0006';
    bar.textContent = 'LiveMate: bấm vào Ô NHẬP BÌNH LUẬN (chỗ bạn gõ chữ để chat) — Esc để hủy';
    document.documentElement.appendChild(bar);
    let hovered = null;
    const over = (e) => { if (hovered) hovered.style.outline = ''; hovered = e.target; if (hovered !== bar) hovered.style.outline = '2px solid #4cff9f'; };
    const done = (v) => {
      document.removeEventListener('click', click, true); document.removeEventListener('mouseover', over, true);
      document.removeEventListener('keydown', key, true); if (hovered) hovered.style.outline = ''; bar.remove(); resolve(v);
    };
    const key = (e) => { if (e.key === 'Escape') done(null); };
    const click = (e) => {
      if (e.target === bar) return;
      const box = editable(e.target);
      if (!box) { e.preventDefault(); e.stopPropagation(); bar.textContent = 'Chỗ này không gõ chữ được — hãy bấm đúng vào ô nhập bình luận'; return; }
      e.preventDefault(); e.stopPropagation();
      done({ box: pathOf(box), host: location.host, tag: box.tagName.toLowerCase() });
    };
    document.addEventListener('click', click, true);
    document.addEventListener('mouseover', over, true);
    document.addEventListener('keydown', key, true);
  });
  L.findBox = (cfg) => {
    let box = null;
    try { box = document.querySelector(cfg.box); } catch (e) { box = null; }
    box = editable(box) || box;
    if (!box) {  // trang đổi bố cục: thử ô nhập nhìn thấy được gần cuối trang
      const all = [...document.querySelectorAll('textarea,[contenteditable="true"],[role="textbox"],input[type="text"]')]
        .filter((x) => { const r = x.getBoundingClientRect(); return r.width > 80 && r.height > 12; });
      box = all[all.length - 1] || null;
    }
    if (!box) return { ok: false, error: 'Không thấy ô nhập bình luận trên trang' };
    box.scrollIntoView({ block: 'center' });
    box.focus();
    if ('value' in box && box.tagName !== 'DIV') { box.value = ''; box.dispatchEvent(new Event('input', { bubbles: true })); }
    else { const sel = getSelection(); const rg = document.createRange(); rg.selectNodeContents(box); sel.removeAllRanges(); sel.addRange(rg); document.execCommand('delete'); }
    const r = box.getBoundingClientRect();
    return { ok: true, x: r.left + Math.min(r.width / 2, 60), y: r.top + r.height / 2 };
  };
  // ----- captcha / xác minh đang che trang -----
  L.captcha = () => {
    const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
      return r.width > 120 && r.height > 80 && cs.visibility !== 'hidden' && cs.display !== 'none' && cs.opacity !== '0'; };
    for (const el of document.querySelectorAll('[id*="captcha" i],[class*="captcha" i],[class*="secsdk" i],[id*="verify" i]')) if (vis(el)) return true;
    for (const f of document.querySelectorAll('iframe')) if (/captcha|recaptcha|hcaptcha|verify/i.test(f.src || '') && vis(f)) return true;
    return /captcha|xác minh bạn là người|verify you are human|drag the slider|kéo thanh trượt/i.test((document.title || '') + ' ' + ((document.body && document.body.innerText) || '').slice(0, 3000));
  };
  function keyOf(c) { return c.name + '\u0001' + c.text; }
  function scan() {
    const cfg = L.cfg; if (!cfg) return;
    const now = Date.now();
    for (const el of document.querySelectorAll(cfg.item)) {
      const c = extract(el, cfg);
      if (!c.text) continue;
      const k = keyOf(c);
      if (L.seen.get(el) === k) continue;
      L.seen.set(el, k);
      if (now - (L.recent.get(k) || 0) < 60000) continue;  // page re-rendered the same comment
      L.recent.set(k, now);
      if (!cfg.primed) continue;
      L.queue.push(c);
    }
    cfg.primed = true;  // first pass only records comments that were already on screen
    if (L.recent.size > 2000) for (const [k, t] of L.recent) if (now - t > 60000) L.recent.delete(k);
  }
  L.start = (cfg) => { L.cfg = Object.assign({}, cfg, { primed: false }); scan(); if (!L.timer) L.timer = setInterval(scan, 500); return document.querySelectorAll(cfg.item).length; };
  L.stop = () => { clearInterval(L.timer); L.timer = null; L.cfg = null; };
  L.drain = () => { const q = L.queue.splice(0, 50); return q; };
  return 'ok';
})()
"""


PAGE_TEXT_JS = r"""
(() => {
  const meta = (n) => (document.querySelector(`meta[property="${n}"],meta[name="${n}"]`) || {}).content || '';
  const ld = [...document.querySelectorAll('script[type="application/ld+json"]')].map((s) => s.textContent).join('\n').slice(0, 6000);
  const img = meta('og:image') || ((document.querySelector('main img, img') || {}).src || '');
  return ['IMAGE: ' + img, 'TITLE: ' + document.title,
          'META: ' + [meta('og:title'), meta('og:description'), meta('description'), meta('product:price:amount')].filter(Boolean).join(' | '),
          'JSON-LD: ' + ld,
          'TEXT: ' + (document.body ? document.body.innerText : '').slice(0, 15000)].join('\n');
})()
"""


async def _load_text(cdp: "CDP") -> str:
    for _ in range(40):  # wait up to ~20s for load
        if await cdp.evaluate("document.readyState") == "complete":
            break
        await asyncio.sleep(0.5)
    await asyncio.sleep(2.5)  # let client-side rendering fill in prices/descriptions
    await cdp.evaluate("window.scrollTo(0, document.body ? document.body.scrollHeight / 2 : 0)")
    await asyncio.sleep(1)
    return await cdp.evaluate(PAGE_TEXT_JS) or ""


def platform_of(host: str) -> str:
    host = host.lower()
    for key, name in (("shopee", "shopee"), ("facebook", "facebook"), ("youtube", "youtube"),
                      ("tiktok", "tiktok"), ("lazada", "lazada")):
        if key in host:
            return name
    return "web"


def find_browser() -> str | None:
    if sys.platform == "win32":
        cands = [
            Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", "")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        ]
    elif sys.platform == "darwin":
        cands = [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                 Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    else:
        cands = [Path(p) for p in filter(None, (shutil.which(n) for n in
                 ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")))]
    return next((str(p) for p in cands if p.exists()), None)


VCAM_LABEL = "OBS Virtual Camera"

# Trang gọi getUserMedia xin camera mà không chỉ định camera nào -> dùng camera ảo (đúng tên thật) nếu máy có.
# Trang/người dùng đã chọn camera cụ thể (deviceId) thì giữ nguyên lựa chọn đó.
CAM_JS = r"""(() => {
  if (window.__lmCam) return; window.__lmCam = 1;
  const md = navigator.mediaDevices;
  if (!md || !md.getUserMedia) return;
  const WANT = %s;
  const orig = md.getUserMedia.bind(md);
  let camId = null;
  const find = async () => {
    try { const d = (await md.enumerateDevices()).find((x) => x.kind === "videoinput" && x.label.toLowerCase().includes(WANT.toLowerCase())); return d ? d.deviceId : null; }
    catch (e) { return null; }
  };
  md.getUserMedia = async function (c) {
    if (c && c.video && !(typeof c.video === "object" && c.video.deviceId)) {
      const id = camId || (camId = await find());
      if (id) c = { ...c, video: { ...(typeof c.video === "object" ? c.video : {}), deviceId: { exact: id } } };
    }
    return orig(c);
  };
})();"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CDP:
    """Minimal Chrome DevTools Protocol client for one page target."""

    def __init__(self) -> None:
        self.ws = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self._reader: asyncio.Task | None = None
        self.on_event = None  # hàm(method, params) nhận sự kiện của tab (vd Network.*), không được chờ trong hàm này
        self.on_message = None  # hàm(msg) nhận nguyên gói sự kiện (có sessionId) — dùng ở kết nối cấp trình duyệt

    async def open(self, ws_url: str) -> None:
        self.ws = await ws_connect(ws_url, max_size=None, open_timeout=10)
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                if "id" not in msg and self.on_message and msg.get("method"):
                    try:
                        self.on_message(msg)
                    except Exception:  # noqa: BLE001
                        pass
                    continue
                if "id" not in msg and self.on_event and msg.get("method"):
                    try:
                        self.on_event(msg["method"], msg.get("params") or {})
                    except Exception:  # noqa: BLE001
                        pass
                    continue
                fut = self._pending.pop(msg.get("id"), None)
                if fut and not fut.done():
                    fut.set_result(msg)
        except Exception:  # noqa: BLE001
            pass
        finally:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("Tab trình duyệt đã đóng."))
            self._pending.clear()

    async def send(self, method: str, params: dict | None = None, timeout: float = 15, session: str | None = None) -> dict:
        if self.ws is None:
            raise ConnectionError("Chưa kết nối tab.")
        i = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[i] = fut
        msg = {"id": i, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        await self.ws.send(json.dumps(msg))
        msg = await asyncio.wait_for(fut, timeout)
        if "error" in msg:
            raise RuntimeError(msg["error"].get("message", "CDP error"))
        return msg.get("result", {})

    async def evaluate(self, expr: str, timeout: float = 15):
        res = await self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                                    "awaitPromise": True}, timeout=timeout + 1)
        if res.get("exceptionDetails"):
            raise RuntimeError(res["exceptionDetails"].get("text", "Lỗi script trên trang"))
        return res.get("result", {}).get("value")

    async def close(self) -> None:
        if self._reader:
            self._reader.cancel()
        if self.ws is not None:
            await self.ws.close()
        self.ws = None


class WebSource:
    def __init__(self, handler: Handler, settings) -> None:
        self._handler = handler
        self.settings = settings
        self.port: int | None = None
        self.proc: subprocess.Popen | None = None
        self._task: asyncio.Task | None = None
        self._cdp: CDP | None = None
        self.profile: str | None = None
        self._cam_task: asyncio.Task | None = None
        self.cam_label = VCAM_LABEL

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def browser_open(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @staticmethod
    def profile_dir(account: str = "") -> Path:
        """Mỗi tài khoản 1 hồ sơ trình duyệt riêng (cookie đăng nhập không lẫn nhau). '' = hồ sơ chung cũ."""
        if not account:
            return config_dir() / "browser-profile"
        safe = "".join(ch for ch in account if ch.isalnum() or ch in "-_")[:40] or "acc"
        return config_dir() / "browser-profiles" / safe

    async def open_browser(self, url: str = "", account: str | None = None) -> None:
        want = (self.profile or "") if account is None else account
        if self.browser_open and getattr(self, "profile", "") != want:
            await self.close_browser()  # đổi tài khoản: đóng hồ sơ cũ, mở hồ sơ của tài khoản mới
        if self.browser_open:
            if url:
                await self._http("PUT", f"/json/new?{url}")
            return
        exe = find_browser()
        if not exe:
            raise RuntimeError("Không tìm thấy Microsoft Edge hoặc Google Chrome trên máy.")
        self.port = _free_port()
        self.profile = want
        profile = self.profile_dir(want)
        profile.mkdir(parents=True, exist_ok=True)
        args = [exe, f"--remote-debugging-port={self.port}", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check"]
        if self.settings.get("browser_incognito"):
            args.append("--inprivate" if "msedge" in exe.lower() else "--incognito")
        args.append(url or "about:blank")
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(40):
            await asyncio.sleep(0.25)
            try:
                await self._http("GET", "/json/version")
            except Exception:  # noqa: BLE001
                continue
            if self.settings.get("browser_use_vcam"):
                await self.start_cam_guard()
            return
        raise RuntimeError("Mở trình duyệt nhưng không kết nối được.")

    async def start_cam_guard(self) -> None:
        """Mọi tab của cửa sổ này: cho phép camera và tự chọn camera ảo (hình avatar) khi trang live bật camera."""
        if self._cam_task and not self._cam_task.done():
            return
        ready = asyncio.get_running_loop().create_future()
        self._cam_task = asyncio.create_task(self._cam_guard(ready))
        try:
            await asyncio.wait_for(asyncio.shield(ready), 8)
        except Exception:  # noqa: BLE001
            pass  # không gác được camera thì trình duyệt vẫn chạy bình thường

    async def _cam_guard(self, ready: asyncio.Future) -> None:
        cdp = CDP()
        js = CAM_JS % json.dumps(self.cam_label)
        try:
            ver = await self._http("GET", "/json/version")
            await cdp.open(ver["webSocketDebuggerUrl"])
            try:  # cho phép camera trên mọi trang của cửa sổ này (mic vẫn để trang hỏi người dùng)
                await cdp.send("Browser.grantPermissions", {"permissions": ["videoCapture"]})
            except Exception:  # noqa: BLE001
                pass

            async def setup(session: str) -> None:
                try:
                    await cdp.send("Page.enable", session=session, timeout=5)
                    await cdp.send("Page.addScriptToEvaluateOnNewDocument", {"source": js}, session=session, timeout=5)
                    await cdp.send("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False,
                                                            "flatten": True}, session=session, timeout=5)
                    await cdp.send("Runtime.evaluate", {"expression": js}, session=session, timeout=5)
                except Exception:  # noqa: BLE001
                    pass

            def on_msg(msg: dict) -> None:
                if msg.get("method") == "Target.attachedToTarget":
                    p = msg.get("params") or {}
                    if (p.get("targetInfo") or {}).get("type") in ("page", "iframe"):
                        asyncio.ensure_future(setup(p["sessionId"]))
            cdp.on_message = on_msg
            await cdp.send("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True})
            if not ready.done():
                ready.set_result(True)
            while self.browser_open and cdp.ws is not None and cdp._reader and not cdp._reader.done():
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            pass
        finally:
            if not ready.done():
                ready.set_result(False)
            try:
                await cdp.close()
            except Exception:  # noqa: BLE001
                pass

    async def close_browser(self) -> None:
        await self.stop()
        if self._cam_task:
            self._cam_task.cancel()
            self._cam_task = None
        if self.proc and self.proc.poll() is None and self.port:
            try:  # đóng êm để trình duyệt kịp ghi cookie đăng nhập xuống hồ sơ (tắt cứng có thể mất phiên vừa đăng nhập)
                ver = await self._http("GET", "/json/version")
                cdp = CDP()
                await cdp.open(ver["webSocketDebuggerUrl"])
                try:
                    await cdp.send("Browser.close", timeout=5)
                except Exception:  # noqa: BLE001
                    pass
                await cdp.close()
                for _ in range(40):
                    if self.proc.poll() is not None:
                        break
                    await asyncio.sleep(0.25)
            except Exception:  # noqa: BLE001
                pass
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        self.port = None

    async def _http(self, method: str, path: str):
        if not self.port:
            raise RuntimeError("Chưa mở trình duyệt của app.")
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.request(method, f"http://127.0.0.1:{self.port}{path}")
            r.raise_for_status()
            return r.json()

    async def tabs(self) -> list[dict]:
        if not self.browser_open:
            return []
        items = await self._http("GET", "/json/list")
        return [{"id": t["id"], "title": t.get("title") or t.get("url"), "url": t.get("url", "")}
                for t in items if t.get("type") == "page" and not t.get("url", "").startswith("devtools://")]

    async def _attach(self, tab_id: str) -> CDP:
        items = await self._http("GET", "/json/list")
        target = next((t for t in items if t["id"] == tab_id), None)
        if not target:
            raise RuntimeError("Tab đã đóng. Bấm ↻ để chọn lại.")
        cdp = CDP()
        await cdp.open(target["webSocketDebuggerUrl"])
        return cdp

    async def page_text(self, url: str) -> str:
        """Visible text of a product page. Uses the app browser (logged in) if open, else a hidden one."""
        if self.browser_open:
            target = await self._http("PUT", f"/json/new?{url}")
            cdp = CDP()
            try:
                await cdp.open(target["webSocketDebuggerUrl"])
                return await _load_text(cdp)
            finally:
                await cdp.close()
                try:
                    async with httpx.AsyncClient(timeout=5) as c:
                        await c.get(f"http://127.0.0.1:{self.port}/json/close/{target['id']}")
                except Exception:  # noqa: BLE001
                    pass
        exe = find_browser()
        if not exe:
            raise RuntimeError("Không tìm thấy Microsoft Edge hoặc Google Chrome trên máy.")
        port = _free_port()
        profile = tempfile.mkdtemp(prefix="lsai-headless-")
        proc = subprocess.Popen([exe, "--headless=new", f"--remote-debugging-port={port}",
                                 f"--user-data-dir={profile}", "--no-first-run", "--window-size=1280,2000", url],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cdp = CDP()
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                for _ in range(40):
                    await asyncio.sleep(0.25)
                    try:
                        pages = (await c.get(f"http://127.0.0.1:{port}/json/list")).json()
                        page = next((p for p in pages if p.get("type") == "page"), None)
                        if page:
                            break
                    except Exception:  # noqa: BLE001
                        continue
                else:
                    raise RuntimeError("Không mở được trình duyệt ẩn.")
            await cdp.open(page["webSocketDebuggerUrl"])
            return await _load_text(cdp)
        finally:
            await cdp.close()
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
            shutil.rmtree(profile, ignore_errors=True)

    async def teach(self, tab_id: str) -> dict | None:
        cdp = await self._attach(tab_id)
        try:
            await cdp.send("Page.bringToFront")
            await cdp.evaluate(PAGE_JS)
            cfg = await cdp.evaluate("window.__lsai.teach()", timeout=300)
        finally:
            await cdp.close()
        if cfg:
            sel = dict(self.settings.get("web_selectors") or {})
            sel[cfg["host"]] = {k: cfg[k] for k in ("item", "name", "text")}
            self.settings.update({"web_selectors": sel})
        return cfg

    async def teach_pin(self, tab_id: str) -> dict | None:
        cdp = await self._attach(tab_id)
        try:
            await cdp.send("Page.bringToFront")
            await cdp.evaluate(PAGE_JS)
            cfg = await cdp.evaluate("window.__lsai.teachPin()", timeout=300)
        finally:
            await cdp.close()
        if cfg:
            sel = dict(self.settings.get("pin_selectors") or {})
            sel[cfg["host"]] = {"row": cfg["row"], "button": cfg["button"]}
            self.settings.update({"pin_selectors": sel})
        return cfg

    async def teach_box(self, tab_id: str) -> dict | None:
        cdp = await self._attach(tab_id)
        try:
            await cdp.send("Page.bringToFront")
            await cdp.evaluate(PAGE_JS)
            cfg = await cdp.evaluate("window.__lsai.teachBox()", timeout=300)
        finally:
            await cdp.close()
        if cfg:
            sel = dict(self.settings.get("reply_selectors") or {})
            sel[cfg["host"]] = {"box": cfg["box"]}
            self.settings.update({"reply_selectors": sel})
        return cfg

    async def post_text(self, text: str) -> dict:
        """Gõ chữ vào ô bình luận đã dạy rồi bấm Enter (trên tab đang mở trang live)."""
        if not self.browser_open:
            return {"ok": False, "error": "Trình duyệt của app chưa mở."}
        sel = self.settings.get("reply_selectors") or {}
        tab = next(((t, sel[urlparse(t["url"]).netloc]) for t in await self.tabs()
                    if urlparse(t["url"]).netloc in sel), None)
        if not tab:
            return {"ok": False, "error": "Chưa mở trang live đã dạy ô bình luận."}
        (t, cfg) = tab
        cdp = await self._attach(t["id"])
        try:
            await cdp.evaluate(PAGE_JS)
            if await cdp.evaluate("window.__lsai.captcha()"):
                return {"ok": False, "error": "Trang đang hiện captcha/xác minh — hãy tự giải trên trình duyệt.", "captcha": True,
                        "host": urlparse(t["url"]).netloc, "tab": t["id"]}
            res = await cdp.evaluate(f"window.__lsai.findBox({json.dumps(cfg)})")
            if not res or not res.get("ok"):
                return res or {"ok": False, "error": "Không thấy ô bình luận."}
            await cdp.send("Input.insertText", {"text": text})
            await asyncio.sleep(0.15)
            for typ in ("keyDown", "keyUp"):
                await cdp.send("Input.dispatchKeyEvent", {"type": typ, "key": "Enter", "code": "Enter",
                                                          "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
                                                          **({"text": "\r"} if typ == "keyDown" else {})})
            return {"ok": True, "host": urlparse(t["url"]).netloc}
        finally:
            await cdp.close()

    async def tab_text(self, tab_id: str) -> str:
        """Chữ trên tab đang mở (vd giỏ hàng / danh sách sản phẩm của phiên live) — cuộn để tải thêm."""
        cdp = await self._attach(tab_id)
        try:
            await cdp.evaluate(PAGE_JS)
            chunks = []
            for _ in range(6):
                chunks.append(await cdp.evaluate("(document.body ? document.body.innerText : '').slice(0, 40000)") or "")
                moved = await cdp.evaluate(
                    "(() => { const els = [document.scrollingElement, ...document.querySelectorAll('*')]"
                    ".filter((e) => e && e.scrollHeight > e.clientHeight + 40 && /auto|scroll/.test(getComputedStyle(e).overflowY || '') || e === document.scrollingElement);"
                    " let m = false; for (const e of els) { const b = e.scrollTop; e.scrollTop += e.clientHeight * 0.9; if (e.scrollTop !== b) m = true; } return m; })()")
                if not moved:
                    break
                await asyncio.sleep(0.8)
            seen, out = set(), []
            for c in chunks:
                for ln in c.splitlines():
                    ln = ln.strip()
                    if ln and ln not in seen:
                        seen.add(ln)
                        out.append(ln)
            title = await cdp.evaluate("document.title") or ""
            return f"TITLE: {title}\n" + "\n".join(out)[:30000]
        finally:
            await cdp.close()

    async def grab_cart(self, url: str, account: str) -> dict:
        """Mở trang giỏ live/quản lý sản phẩm trong một tab nền của trình duyệt đã đăng nhập, đọc dữ liệu sản phẩm
        mà trang tải về (đúng thứ tự trên trang). Trả {products, page_text, url, login}."""
        from .cart_grab import looks_like_login, products_from_responses
        if not self.browser_open or (self.profile or "") != account:
            await self.open_browser("", account)
        ver = await self._http("GET", "/json/version")
        root = CDP()
        await root.open(ver["webSocketDebuggerUrl"])
        try:
            tid = (await root.send("Target.createTarget", {"url": "about:blank", "background": True}))["targetId"]
        finally:
            await root.close()
        keep_open = False
        cdp = await self._attach(tid)
        try:
            wanted: dict[str, str] = {}
            bodies: list[tuple[int, str, object]] = []
            tasks: list[asyncio.Task] = []
            last = [time.monotonic()]
            order = itertools.count()

            async def fetch(rid: str, rurl: str, n: int):
                try:
                    res = await cdp.send("Network.getResponseBody", {"requestId": rid}, timeout=10)
                    body = res.get("body") or ""
                    if res.get("base64Encoded"):
                        import base64
                        body = base64.b64decode(body).decode("utf-8", "replace")
                    body = body.strip()
                    if body[:1] in "{[" and len(body) < 8_000_000:
                        bodies.append((n, rurl, json.loads(body)))
                except Exception:  # noqa: BLE001
                    pass

            def on_event(method: str, p: dict):
                if method == "Network.responseReceived":
                    r = p.get("response") or {}
                    if "json" in (r.get("mimeType") or "") or p.get("type") in ("XHR", "Fetch"):
                        wanted[p["requestId"]] = r.get("url", "")
                elif method == "Network.loadingFinished" and p.get("requestId") in wanted:
                    last[0] = time.monotonic()
                    rid = p["requestId"]
                    tasks.append(asyncio.create_task(fetch(rid, wanted.pop(rid), next(order))))

            cdp.on_event = on_event
            await cdp.send("Network.enable", {"maxTotalBufferSize": 64_000_000, "maxResourceBufferSize": 16_000_000})
            await cdp.send("Page.enable")
            await cdp.send("Page.navigate", {"url": url})
            start = time.monotonic()
            while time.monotonic() - start < 25:  # chờ trang tải xong dữ liệu (yên 3 giây hoặc tối đa 25 giây)
                await asyncio.sleep(0.5)
                if time.monotonic() - start > 6 and time.monotonic() - last[0] > 3:
                    break
            cur = await cdp.evaluate("location.href") or url
            if looks_like_login(cur):
                keep_open = True  # để người bán đăng nhập ngay trong tab này
                return {"products": [], "page_text": "", "url": cur, "login": True}
            for _ in range(5):  # cuộn để trang tải thêm sản phẩm (giỏ dài)
                moved = await cdp.evaluate(
                    "(() => { const els = [document.scrollingElement, ...document.querySelectorAll('*')]"
                    ".filter((e) => e && e.scrollHeight > e.clientHeight + 40 && /auto|scroll/.test(getComputedStyle(e).overflowY || '') || e === document.scrollingElement);"
                    " let m = false; for (const e of els) { const b = e.scrollTop; e.scrollTop += e.clientHeight * 0.9; if (e.scrollTop !== b) { m = true;"
                    " (e === document.scrollingElement ? window : e).dispatchEvent(new Event('scroll')); } } return m; })()")
                if not moved:
                    break
                await asyncio.sleep(1.5)
            await asyncio.sleep(1)
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            bodies.sort(key=lambda b: b[0])
            products = products_from_responses([(u, d) for _, u, d in bodies])
            text = ""
            if not products:
                text = (await cdp.evaluate("(document.body ? document.body.innerText : '').slice(0, 30000)") or "")
                text = f"TITLE: {await cdp.evaluate('document.title') or ''}\n{text}"
            return {"products": products, "page_text": text, "url": cur, "login": False}
        finally:
            cdp.on_event = None
            await cdp.close()
            if not keep_open:
                try:
                    await self._http("GET", f"/json/close/{tid}")
                except Exception:  # noqa: BLE001
                    pass

    async def bring_front(self, tab_id: str) -> None:
        """Đưa tab lên trước và nháy cửa sổ trình duyệt trên thanh tác vụ (không giành bàn phím của game/app khác)."""
        try:
            cdp = await self._attach(tab_id)
            try:
                await cdp.send("Page.bringToFront")
            finally:
                await cdp.close()
        except Exception:  # noqa: BLE001
            pass
        if sys.platform == "win32" and self.proc:
            try:
                _flash_windows(self.proc.pid)
            except Exception:  # noqa: BLE001
                pass

    async def captcha_tabs(self) -> list[dict]:
        """Các trang đang mở có captcha/xác minh (người bán tự giải): [{host, id}]."""
        if not self.browser_open:
            return []
        hits = []
        for t in await self.tabs():
            if not t["url"].startswith("http"):
                continue
            try:
                cdp = await self._attach(t["id"])
                try:
                    await cdp.evaluate(PAGE_JS, timeout=5)
                    if await cdp.evaluate("window.__lsai.captcha()", timeout=5):
                        hits.append({"host": urlparse(t["url"]).netloc, "id": t["id"]})
                finally:
                    await cdp.close()
            except Exception:  # noqa: BLE001
                continue
        return hits

    async def login_status(self, account: str, plat: str, domain: str) -> dict:
        """Đã đăng nhập sàn trong hồ sơ trình duyệt của tài khoản này chưa (đọc cookie phiên của chính hồ sơ app,
        không gửi đi đâu). Trình duyệt đang mở đúng hồ sơ thì hỏi thẳng; chưa mở thì mở ẩn rồi đóng."""
        proc = None
        tmp_port = None
        try:
            if self.browser_open and (self.profile or "") == account:
                port = self.port
            else:
                if self.browser_open and (self.profile or "") != account:
                    pass  # hồ sơ khác đang mở: hồ sơ cần kiểm tra không bị khóa, mở ẩn bình thường
                profile = self.profile_dir(account)
                if not (profile / "Default").exists():
                    return {"logged": False, "name": "", "detail": "Chưa đăng nhập lần nào"}
                exe = find_browser()
                if not exe:
                    raise RuntimeError("Không tìm thấy Microsoft Edge hoặc Google Chrome trên máy.")
                tmp_port = port = _free_port()
                proc = subprocess.Popen([exe, "--headless=new", f"--remote-debugging-port={port}",
                                         f"--user-data-dir={profile}", "--no-first-run", "about:blank"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            async with httpx.AsyncClient(timeout=3) as c:
                ver = None
                for _ in range(40):
                    try:
                        ver = (await c.get(f"http://127.0.0.1:{port}/json/version")).json()
                        break
                    except Exception:  # noqa: BLE001
                        await asyncio.sleep(0.25)
                if not ver:
                    raise RuntimeError("Hồ sơ đang bị trình duyệt khác giữ — đóng trình duyệt đó rồi kiểm tra lại.")
            cdp = CDP()
            await cdp.open(ver["webSocketDebuggerUrl"])
            try:
                cookies = (await cdp.send("Storage.getCookies")).get("cookies", [])
            finally:
                await cdp.close()
            def has(name, dom, bad=("", "-", "0")):
                for ck in cookies:
                    if ck.get("name") == name and dom in (ck.get("domain") or "") and (ck.get("value") or "") not in bad:
                        return ck["value"]
                return None
            if plat == "tiktok":
                sid = has("sessionid", "tiktok.com") or has("sessionid_ss", "tiktok.com")
                name = ""
                if sid and tmp_port:  # hỏi tên tài khoản bằng chính phiên đăng nhập (trang ẩn)
                    try:
                        async with httpx.AsyncClient(timeout=5) as c:
                            tgt = (await c.put(f"http://127.0.0.1:{port}/json/new?"
                                               "https://www.tiktok.com/passport/web/account/info/?aid=1459")).json()
                        pg = CDP()
                        await pg.open(tgt["webSocketDebuggerUrl"])
                        try:
                            for _ in range(20):
                                await asyncio.sleep(0.4)
                                txt = await pg.evaluate("document.body ? document.body.innerText : ''") or ""
                                if txt.strip().startswith("{"):
                                    d = (json.loads(txt).get("data") or {})
                                    name = d.get("username") or d.get("screen_name") or ""
                                    break
                        finally:
                            await pg.close()
                    except Exception:  # noqa: BLE001
                        pass
                return {"logged": bool(sid), "name": name, "detail": "" if sid else "Chưa đăng nhập TikTok"}
            if plat == "shopee":
                uid = has("SPC_U", domain.replace("https://", "").replace("www.", ""))
                return {"logged": bool(uid), "name": f"ID {uid}" if uid else "", "detail": "" if uid else "Chưa đăng nhập Shopee"}
            uid = has("c_user", "facebook.com")
            return {"logged": bool(uid), "name": f"ID {uid}" if uid else "", "detail": "" if uid else "Chưa đăng nhập Facebook"}
        finally:
            if proc:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()

    async def _pin_tab(self) -> tuple[str, dict] | None:
        """The open tab whose site we were taught a pin button for."""
        sel = self.settings.get("pin_selectors") or {}
        for t in await self.tabs():
            host = urlparse(t["url"]).netloc
            if host in sel:
                return t["id"], sel[host]
        return None

    async def pin(self, name: str) -> dict:
        """Click the platform's pin button for the product whose row text best matches `name`."""
        if not self.browser_open:
            return {"ok": False, "error": "Trình duyệt của app chưa mở."}
        found = await self._pin_tab()
        if not found:
            return {"ok": False, "error": "Chưa mở trang quản lý live đã dạy nút Ghim."}
        tab_id, cfg = found
        cdp = await self._attach(tab_id)
        try:
            await cdp.evaluate(PAGE_JS)
            res = await cdp.evaluate(f"window.__lsai.findPin({json.dumps(cfg)}, {json.dumps(name)})")
            if not res or not res.get("ok"):
                return res or {"ok": False, "error": "Không bấm được nút Ghim."}
            await asyncio.sleep(0.4)  # let the scroll settle
            res = await cdp.evaluate(f"window.__lsai.findPin({json.dumps(cfg)}, {json.dumps(name)})")
            x, y = res["x"], res["y"]
            await cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
            await cdp.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y,
                                                        "button": "left", "clickCount": 1})
            await cdp.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y,
                                                        "button": "left", "clickCount": 1})
            return res
        finally:
            await cdp.close()

    async def start(self, tab_id: str) -> None:
        await self.stop()
        self._task = asyncio.create_task(self._run(tab_id))

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def _run(self, tab_id: str) -> None:
        h = self._handler
        try:
            cdp = self._cdp = await self._attach(tab_id)
            await cdp.evaluate(PAGE_JS)
            host = await cdp.evaluate("location.host")
            cfg = (self.settings.get("web_selectors") or {}).get(host)
            if not cfg:
                raise RuntimeError(f"Chưa dạy app nhận bình luận cho {host}. Bấm 'Dạy app nhận bình luận' trước.")
            plat = platform_of(host)
            count = await cdp.evaluate(f"window.__lsai.start({json.dumps(cfg)})")
            await h("connected", {"username": host, "platform": plat, "count": count})
            while True:
                await asyncio.sleep(0.7)
                ready = await cdp.evaluate("!!(window.__lsai && window.__lsai.cfg)")
                if not ready:  # page reloaded or navigated: inject again
                    await cdp.evaluate(PAGE_JS)
                    host = await cdp.evaluate("location.host")
                    cfg = (self.settings.get("web_selectors") or {}).get(host)
                    if not cfg:
                        raise RuntimeError(f"Tab đã chuyển sang trang khác ({host}).")
                    await cdp.evaluate(f"window.__lsai.start({json.dumps(cfg)})")
                    continue
                for c in await cdp.evaluate("window.__lsai.drain()") or []:
                    await h("comment", {"name": c.get("name") or "Khách", "text": c["text"], "platform": plat})
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            await h("error", {"message": f"Web: {exc}"})
        finally:
            if self._cdp:
                try:
                    await self._cdp.evaluate("window.__lsai && window.__lsai.stop()", timeout=3)
                except Exception:  # noqa: BLE001
                    pass
                await self._cdp.close()
                self._cdp = None
            await h("disconnected", {})


def _flash_windows(root_pid: int) -> None:
    """Khôi phục (nếu thu nhỏ, không kích hoạt) + nháy các cửa sổ của trình duyệt app (tiến trình con cùng cây)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    pids = {root_pid}
    try:  # tiến trình con (cửa sổ có thể thuộc tiến trình con) — duyệt bằng Toolhelp, không cần wmic
        class PE(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                        ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
        k32 = ctypes.windll.kernel32
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snap = k32.CreateToolhelp32Snapshot(2, 0)
        pairs, pe = [], PE()
        pe.dwSize = ctypes.sizeof(PE)
        ok = k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            pairs.append((pe.th32ParentProcessID, pe.th32ProcessID))
            ok = k32.Process32NextW(snap, ctypes.byref(pe))
        k32.CloseHandle(snap)
        changed = True
        while changed:
            changed = False
            for ppid, pid in pairs:
                if ppid in pids and pid not in pids:
                    pids.add(pid)
                    changed = True
    except Exception:  # noqa: BLE001
        pass

    class FLASHWINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                    ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]

    def cb(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
            fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 3 | 12, 0, 0)  # FLASHW_ALL | FLASHW_TIMERNOFG
            user32.FlashWindowEx(ctypes.byref(fi))
        return True

    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(proto(cb), 0)


def host_of(url: str) -> str:
    return urlparse(url).netloc
