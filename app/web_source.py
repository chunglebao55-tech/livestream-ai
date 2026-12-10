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
      'background:#ff2d6f;color:#fff;text-align:center;box-shadow:0 2px 12px #0006';
    bar.textContent = 'Livestream AI: bấm vào TÊN người bình luận (Esc để hủy)';
    document.documentElement.appendChild(bar);
    let step = 0, nameEl = null, hovered = null;
    const over = (e) => { if (hovered) hovered.style.outline = ''; hovered = e.target; if (hovered !== bar) hovered.style.outline = '2px solid #25f4ee'; };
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
      'background:#7b2dff;color:#fff;text-align:center;box-shadow:0 2px 12px #0006';
    bar.textContent = 'Livestream AI: bấm vào nút GHIM của một sản phẩm bất kỳ (Esc để hủy)';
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

    async def open(self, ws_url: str) -> None:
        self.ws = await ws_connect(ws_url, max_size=None, open_timeout=10)
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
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

    async def send(self, method: str, params: dict | None = None, timeout: float = 15) -> dict:
        if self.ws is None:
            raise ConnectionError("Chưa kết nối tab.")
        i = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[i] = fut
        await self.ws.send(json.dumps({"id": i, "method": method, "params": params or {}}))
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

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def browser_open(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    async def open_browser(self, url: str = "") -> None:
        if self.browser_open:
            if url:
                await self._http("PUT", f"/json/new?{url}")
            return
        exe = find_browser()
        if not exe:
            raise RuntimeError("Không tìm thấy Microsoft Edge hoặc Google Chrome trên máy.")
        self.port = _free_port()
        profile = config_dir() / "browser-profile"
        args = [exe, f"--remote-debugging-port={self.port}", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check", url or "about:blank"]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(40):
            await asyncio.sleep(0.25)
            try:
                await self._http("GET", "/json/version")
                return
            except Exception:  # noqa: BLE001
                continue
        raise RuntimeError("Mở trình duyệt nhưng không kết nối được.")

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


def host_of(url: str) -> str:
    return urlparse(url).netloc
