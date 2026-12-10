"""Read live events (comments, gifts, likes, follows...) from a TikTok LIVE room."""
from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

from TikTokLive import TikTokLiveClient
from TikTokLive.events import (
    CommentEvent,
    ConnectEvent,
    DisconnectEvent,
    FollowEvent,
    GiftEvent,
    JoinEvent,
    LikeEvent,
    LiveEndEvent,
    RoomUserSeqEvent,
)

Handler = Callable[[str, dict], Awaitable[None]]


def _name(user) -> str:
    if user is None:
        return "bạn"
    for attr in ("nickname", "nick_name", "unique_id", "username"):
        v = getattr(user, attr, None)
        if v:
            return str(v)
    return "bạn"


class TikTokSource:
    def __init__(self, handler: Handler) -> None:
        self._handler = handler
        self._client: TikTokLiveClient | None = None
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self, username: str) -> None:
        await self.stop()
        username = username.strip()
        if not username.startswith("@"):
            username = "@" + username
        client = TikTokLiveClient(unique_id=username)
        h = self._handler

        @client.on(ConnectEvent)
        async def _on_connect(evt: ConnectEvent):
            await h("connected", {"username": username, "room_id": getattr(evt, "room_id", None)})

        @client.on(DisconnectEvent)
        async def _on_disconnect(_evt):
            await h("disconnected", {})

        @client.on(LiveEndEvent)
        async def _on_end(_evt):
            await h("live_end", {})

        @client.on(CommentEvent)
        async def _on_comment(evt: CommentEvent):
            text = getattr(evt, "comment", None) or getattr(evt, "content", "") or ""
            await h("comment", {"name": _name(evt.user), "text": text})

        @client.on(GiftEvent)
        async def _on_gift(evt: GiftEvent):
            gift = getattr(evt, "gift", None)
            gift_name = getattr(gift, "name", None) or "quà"
            # Streakable gifts fire many times; only report when the streak ends.
            streakable = getattr(gift, "streakable", False)
            if streakable and getattr(evt, "streaking", False):
                return
            count = getattr(evt, "repeat_count", 1) or 1
            diamonds = (getattr(gift, "diamond_count", 0) or 0) * count
            await h("gift", {"name": _name(evt.user), "gift": gift_name, "count": count, "diamonds": diamonds})

        @client.on(LikeEvent)
        async def _on_like(evt: LikeEvent):
            await h("like", {"name": _name(evt.user), "count": getattr(evt, "count", 1), "total": getattr(evt, "total", None)})

        @client.on(FollowEvent)
        async def _on_follow(evt: FollowEvent):
            await h("follow", {"name": _name(evt.user)})

        @client.on(JoinEvent)
        async def _on_join(evt: JoinEvent):
            await h("join", {"name": _name(evt.user)})

        @client.on(RoomUserSeqEvent)
        async def _on_viewers(evt: RoomUserSeqEvent):
            await h("viewers", {"count": getattr(evt, "total", None) or getattr(evt, "m_total", None)})

        self._client = client
        self._task = asyncio.create_task(self._run(client, username))

    async def _run(self, client: TikTokLiveClient, username: str) -> None:
        try:
            task = await client.start(fetch_room_info=False)
            await task
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - library raises many custom types
            msg = str(exc) or exc.__class__.__name__
            if "offline" in exc.__class__.__name__.lower() or "offline" in msg.lower():
                msg = f"{username} hiện không livestream."
            elif "notfound" in exc.__class__.__name__.lower():
                msg = f"Không tìm thấy tài khoản {username}."
            await self._handler("error", {"message": f"TikTok: {msg}"})
        finally:
            await self._handler("disconnected", {})

    async def stop(self) -> None:
        client, task = self._client, self._task
        self._client, self._task = None, None
        if client is not None:
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                pass
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
