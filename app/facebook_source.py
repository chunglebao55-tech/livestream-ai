"""Read comments of a Facebook Page live video through the official Graph API (Server-Sent Events)."""
from __future__ import annotations

import asyncio
import json
import re
from typing import Awaitable, Callable

import httpx

Handler = Callable[[str, dict], Awaitable[None]]
GRAPH = "https://graph.facebook.com"
STREAM = "https://streaming-graph.facebook.com"


def parse_live_id(text: str) -> str:
    """Accept a raw id or a facebook.com/.../videos/<id> link."""
    text = (text or "").strip()
    m = re.search(r"/videos/(?:[\w.-]+/)?(\d{6,})", text) or re.search(r"[?&]v=(\d{6,})", text)
    if m:
        return m.group(1)
    return text if text.isdigit() else ""


class FacebookError(Exception):
    pass


async def _graph(client: httpx.AsyncClient, path: str, token: str, **params) -> dict:
    r = await client.get(f"{GRAPH}/{path}", params={**params, "access_token": token})
    data = r.json()
    if "error" in data:
        err = data["error"]
        if err.get("code") == 190:
            raise FacebookError("Token Facebook hết hạn hoặc không hợp lệ. Tạo token Trang mới.")
        if err.get("code") in (10, 200) or "permission" in str(err.get("message", "")).lower():
            raise FacebookError("Token thiếu quyền. Cần quyền pages_read_engagement và pages_read_user_content.")
        raise FacebookError(f"Facebook: {err.get('message', 'lỗi không rõ')}")
    return data


class FacebookSource:
    def __init__(self, handler: Handler) -> None:
        self._handler = handler
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self, token: str, live: str = "") -> None:
        await self.stop()
        self._task = asyncio.create_task(self._run(token.strip(), parse_live_id(live)))

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def _run(self, token: str, live_id: str) -> None:
        h = self._handler
        try:
            if not token:
                raise FacebookError("Chưa nhập token Trang Facebook.")
            async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, read=None)) as client:
                page = await _graph(client, "me", token, fields="id,name")
                if not live_id:
                    lives = await _graph(client, f"{page['id']}/live_videos", token,
                                         broadcast_status='["LIVE"]', fields="id,title")
                    if not lives.get("data"):
                        raise FacebookError(f"Trang {page.get('name')} hiện không có video đang live.")
                    live_id = lives["data"][0]["id"]
                await h("connected", {"username": page.get("name", "Facebook")})
                await self._stream(client, token, live_id)
        except asyncio.CancelledError:
            raise
        except FacebookError as exc:
            await h("error", {"message": str(exc)})
        except Exception as exc:  # noqa: BLE001
            await h("error", {"message": f"Facebook: {exc}"})
        finally:
            await h("disconnected", {})

    async def _stream(self, client: httpx.AsyncClient, token: str, live_id: str) -> None:
        params = {
            "access_token": token,
            "comment_rate": "ten_per_second",
            "fields": "from{name,id},message",
        }
        failures = 0
        while True:
            try:
                async with client.stream("GET", f"{STREAM}/{live_id}/live_comments", params=params) as r:
                    if r.status_code != 200:
                        body = (await r.aread()).decode("utf-8", "replace")
                        raise FacebookError(f"Facebook từ chối luồng bình luận ({r.status_code}): {body[:200]}")
                    failures = 0
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        try:
                            obj = json.loads(line[5:].strip())
                        except json.JSONDecodeError:
                            continue
                        if "error" in obj:
                            raise FacebookError(f"Facebook: {obj['error'].get('message', obj['error'])}")
                        message = (obj.get("message") or "").strip()
                        if message:
                            name = (obj.get("from") or {}).get("name") or "Khách Facebook"
                            await self._handler("comment", {"name": name, "text": message})
            except (httpx.TransportError, httpx.StreamError):
                failures += 1
                if failures > 5:
                    raise FacebookError("Mất kết nối tới Facebook nhiều lần.")
                await asyncio.sleep(min(30, 2 ** failures))
                continue
            # Stream ended normally: the live has finished.
            await self._handler("live_end", {})
            return
