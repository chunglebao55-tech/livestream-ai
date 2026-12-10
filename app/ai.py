"""Generate livestream replies with Claude."""
from __future__ import annotations

import anthropic

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def build_system_prompt(s: dict) -> str:
    lines = [s.get("persona") or ""]
    if s.get("shop_name"):
        lines.append(f"Tên shop: {s['shop_name']}.")
    if s.get("host_name"):
        lines.append(f"Người dẫn live: {s['host_name']}.")
    if s.get("shop_info"):
        lines.append(f"Thông tin shop (giao hàng, đổi trả, khuyến mãi...):\n{s['shop_info']}")
    products = [p for p in s.get("products") or [] if p.get("name")]
    if products:
        lines.append("Danh sách sản phẩm đang bán:")
        for p in products:
            line = f"- {p['name']}"
            if p.get("price"):
                line += f" | Giá: {p['price']}"
            if p.get("desc"):
                line += f" | {p['desc']}"
            lines.append(line)
    lines.append(
        "\nBạn đang trả lời bình luận trong một buổi livestream bán hàng (TikTok, Facebook, Shopee...). "
        "Câu trả lời sẽ được đọc to bằng giọng nói, nên:\n"
        f"- Viết bằng tiếng Việt, tối đa khoảng {s.get('max_reply_chars', 220)} ký tự, 1-2 câu.\n"
        "- Không dùng markdown, emoji, ký hiệu đặc biệt, danh sách hay đường link.\n"
        "- Gọi tên người bình luận khi phù hợp.\n"
        "- Chỉ dùng thông tin sản phẩm và shop ở trên. Nếu không biết, mời khách nhắn tin cho shop hoặc chờ người dẫn trả lời; không bịa giá, chính sách hay thông số.\n"
        "- Nếu bình luận là spam, xúc phạm hoặc không cần trả lời, chỉ trả về đúng chữ SKIP."
    )
    return "\n".join(x for x in lines if x)


class AIResponder:
    def __init__(self) -> None:
        self._client: anthropic.AsyncAnthropic | None = None
        self._key: str | None = None

    def _get_client(self, api_key: str) -> anthropic.AsyncAnthropic:
        if self._client is None or self._key != api_key:
            # Empty key -> SDK falls back to ANTHROPIC_API_KEY / `ant auth login` profile.
            self._client = anthropic.AsyncAnthropic(api_key=api_key or None, timeout=60.0)
            self._key = api_key
        return self._client

    async def _ask(self, s: dict, user_text: str) -> str | None:
        client = self._get_client(s.get("anthropic_api_key", "").strip())
        response = await client.beta.messages.create(
            model=s.get("model") or "claude-opus-5-5",
            max_tokens=4000,
            thinking={"type": "adaptive"},
            output_config={"effort": s.get("effort") or "low"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
            system=build_system_prompt(s),
            messages=[{"role": "user", "content": user_text}],
        )
        if response.stop_reason == "refusal":
            return None
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        if not text or text.upper().startswith("SKIP"):
            return None
        return text

    async def reply_comment(
        self, s: dict, nickname: str, comment: str, recent: list[str], pinned: str | None = None
    ) -> str | None:
        context = ""
        if pinned:
            context += f"Sản phẩm đang được ghim và giới thiệu trên live: {pinned}. Nếu khách hỏi chung chung (giá, size, chất liệu...) thì hiểu là hỏi về sản phẩm này.\n\n"
        if recent:
            context += "Vài bình luận gần đây (để hiểu ngữ cảnh):\n" + "\n".join(recent[-8:]) + "\n\n"
        prompt = f"{context}Bình luận cần trả lời, từ {nickname}: {comment}"
        return await self._ask(s, prompt)

    async def rewrite(self, s: dict, line: str, pinned: str | None = None) -> str | None:
        about = f" (đang giới thiệu: {pinned})" if pinned else ""
        return await self._ask(
            s,
            f"Bạn đang tự nói trên live{about}, không trả lời bình luận nào. Hãy diễn đạt lại câu sau "
            "cho tự nhiên và khác đi một chút, giữ nguyên thông tin, không thêm giá hay chính sách mới. "
            f"Chỉ trả về câu đã viết lại.\n\nCâu gốc: {line}",
        )

    async def generate_script(self, s: dict, product: dict) -> list[str]:
        info = f"Tên: {product.get('name', '')}\nGiá: {product.get('price', '')}\nMô tả: {product.get('desc', '')}"
        text = await self._ask(
            {**s, "max_reply_chars": 1500},
            "Viết kịch bản để người dẫn live đọc khi giới thiệu sản phẩm dưới đây: 6 câu nói ngắn, "
            "mỗi câu một dòng, không đánh số, không gạch đầu dòng. Có câu giới thiệu, câu nói ưu điểm, "
            "câu nói giá, câu kêu gọi bình luận hoặc đặt hàng. Chỉ dùng thông tin được cho.\n\n" + info,
        )
        if not text:
            return []
        lines = [ln.strip().lstrip("-•*0123456789.) ").strip() for ln in text.splitlines()]
        return [ln for ln in lines if ln]


def describe_error(exc: Exception) -> str:
    if isinstance(exc, anthropic.AuthenticationError):
        return "API key Claude không hợp lệ. Kiểm tra lại trong Cài đặt."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "API key không có quyền dùng model này."
    if isinstance(exc, anthropic.NotFoundError):
        return "Không tìm thấy model. Kiểm tra tên model trong Cài đặt."
    if isinstance(exc, anthropic.RateLimitError):
        return "Claude đang giới hạn tốc độ (rate limit), thử lại sau."
    if isinstance(exc, anthropic.APIStatusError):
        return f"Lỗi Claude API ({exc.status_code}): {exc.message}"
    if isinstance(exc, anthropic.APIConnectionError):
        return "Không kết nối được tới Claude API. Kiểm tra mạng."
    if "authentication" in str(exc).lower():
        return "Chưa có Claude API key. Vào Cài đặt > AI để nhập key."
    return f"Lỗi AI: {exc}"
