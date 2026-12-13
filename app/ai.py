"""Generate livestream replies with Claude."""
from __future__ import annotations

import asyncio
import json
import os
import re

import anthropic

FALLBACK_BETA = "server-side-fallback-2026-07-01"


OLLAMA_KEEP = "45m"   # giữ model trong VRAM giữa các bình luận (mặc định Ollama chỉ 5 phút)
OLLAMA_CTX = 4096


def ollama_root(base: str) -> str:
    """'http://localhost:11434/v1' -> 'http://localhost:11434' nếu địa chỉ là Ollama (cổng 11434), ngược lại ''."""
    from urllib.parse import urlparse
    u = urlparse((base or "").strip())
    return f"{u.scheme}://{u.netloc}" if u.scheme and u.port == 11434 else ""


async def ollama_warmup(s: dict) -> bool:
    """Nạp sẵn model Ollama vào GPU lúc mở app để bình luận đầu không phải chờ."""
    root = ollama_root(s.get("compat_base_url") or "")
    model = (s.get("compat_model") or "").strip()
    if not root or not model:
        return False
    import httpx
    async with httpx.AsyncClient(timeout=300) as c:
        r = await c.post(f"{root}/api/generate", json={"model": model, "keep_alive": OLLAMA_KEEP,
                                                       "options": {"num_ctx": OLLAMA_CTX}})
        return r.status_code == 200


class MissingKey(Exception):
    pass


class BuiltinError(Exception):
    """Lỗi từ máy chủ AI có sẵn (thông báo đã là tiếng Việt)."""


def builtin_url() -> str:
    """Máy chủ AI có sẵn của người bán (cloud_ai/, giữ khóa Gemini). Trống = chưa triển khai."""
    url = os.environ.get("LIVEMATE_AI_URL") or os.environ.get("LIVESTREAMAI_AI_URL")
    if url:
        return url.rstrip("/")
    from .updater import release_config
    return (release_config().get("ai_proxy_url") or "").strip().rstrip("/")


def effective_provider(s: dict) -> str:
    """AI thật sự dùng: 'builtin' (khách không phải dán gì) khi chọn AI có sẵn HOẶC chưa dán khóa riêng."""
    p = s.get("ai_provider") or "builtin"
    if p not in ENABLED_PROVIDERS:
        p = "builtin"
    url = builtin_url()
    if p == "builtin":
        return "builtin" if url else "gemini"
    if url and not provider_ready(s, p):
        return "builtin"
    return p


LANG_NAMES = {"vi": "tiếng Việt", "en": "tiếng Anh", "zh": "tiếng Trung (giản thể)", "fr": "tiếng Pháp",
              "th": "tiếng Thái", "id": "tiếng Indonesia", "ko": "tiếng Hàn", "ja": "tiếng Nhật"}


def live_language(s: dict) -> str:
    """Tên ngôn ngữ avatar nói (vi/auto -> tiếng Việt cho kịch bản)."""
    return LANG_NAMES.get(s.get("reply_language") or "vi", "tiếng Việt")


def build_system_prompt(s: dict) -> str:
    from .policy import prompt_rules, reply_rules
    lines = [s.get("persona") or ""]
    if s.get("shop_name"):
        lines.append(f"Tên shop: {s['shop_name']}.")
    if s.get("host_name"):
        lines.append(f"Người dẫn live: {s['host_name']}.")
    if s.get("shop_info"):
        lines.append(f"Thông tin shop (giao hàng, đổi trả, khuyến mãi...):\n{s['shop_info']}")
    else:  # nói rõ là CHƯA có, để AI (nhất là model nhỏ chạy trên máy) không tự bịa chính sách
        lines.append("Thông tin shop: CHƯA có (shop chưa ghi chính sách giao hàng, COD, đổi trả, bảo hành, khuyến mãi).")
    g = GIVEAWAY
    if g and g.get("until", 0) > __import__("time").time():
        how = f"bình luận \"{g['keyword']}\"" if g.get("keyword") else "bình luận bất kỳ"
        lines.append(f"ĐANG CÓ MINIGAME QUAY SỐ: {how} để tham gia, giải thưởng: {g['prize']}, "
                     f"{g['winners']} người trúng, quay sau khoảng {max(1, round((g['until'] - __import__('time').time()) / 60))} phút."
                     " Khách hỏi về minigame/quà thì hướng dẫn cách tham gia.")
    products = [p for p in s.get("products") or [] if p.get("name")]
    if products:
        lines.append("Danh sách sản phẩm đang bán:")
        for p in products:
            line = f"- {p['name']}"
            fl = flash_for(p["name"])
            if fl:
                import time as _t
                line += (f" | ĐANG FLASH SALE: giá {fl['price']}" + (f" (giá gốc {fl['old']})" if fl.get("old") else "")
                         + f", chỉ đến {_t.strftime('%H:%M', _t.localtime(fl['until']))} (còn khoảng "
                         f"{max(1, round((fl['until'] - _t.time()) / 60))} phút), hết giờ thì về giá gốc."
                         " Khi khách hỏi giá, báo giá flash sale và nhắc thời gian còn lại")
            elif p.get("price"):
                line += f" | Giá: {p['price']}"
            stock = p.get("stock")
            if stock not in (None, ""):
                try:
                    stock = max(0, int(float(stock)))
                except (TypeError, ValueError):
                    stock = None
                if stock == 0:
                    line += " | ĐÃ HẾT HÀNG: báo khách hết hàng, xin lỗi, không mời mua, có thể gợi ý món khác còn hàng"
                elif stock is not None:
                    line += f" | Còn hàng ({stock} sản phẩm)"
            if p.get("desc"):
                line += f" | {p['desc']}"
            offers = [x.strip() for x in (p.get("offers") or "").splitlines() if x.strip()]
            if offers:
                line += " | Ưu đãi có thật: " + "; ".join(offers[:5])
            lines.append(line)
    else:
        lines.append("Danh sách sản phẩm: CHƯA có thông tin chi tiết (giá, size, màu, tồn kho).")
    rules = prompt_rules(s)
    if rules:
        lines.append(rules)
    lang = ("bằng đúng ngôn ngữ mà khách dùng trong bình luận (khách viết tiếng Anh thì trả lời tiếng Anh, "
            "tiếng Việt thì tiếng Việt...)") if s.get("reply_language") == "auto" else f"bằng {live_language(s)}"
    lines.append(
        "\nBạn đang trả lời bình luận trong một buổi livestream bán hàng (TikTok, Facebook, Shopee...). "
        "Câu trả lời sẽ được đọc to bằng giọng nói, nên:\n"
        f"- Viết {lang}, tối đa khoảng {s.get('max_reply_chars', 220)} ký tự, 1-2 câu.\n"
        "- Không dùng markdown, emoji, ký hiệu đặc biệt, danh sách hay đường link.\n"
        "- Gọi tên người bình luận khi phù hợp.\n"
        "- Chỉ dùng thông tin sản phẩm và shop ở trên. Nếu không biết, mời khách nhắn tin cho shop hoặc chờ người dẫn trả lời; không bịa giá, chính sách hay thông số.\n"
        "- Câu hỏi về còn hàng, size, màu, giá, ship/COD, giao đi tỉnh hay nước ngoài, đổi trả, bảo hành: CHỈ khẳng định "
        "khi thông tin ở trên ghi rõ. Không có thì KHÔNG đoán có hay không, mà trả lời theo ý: "
        "\"Dạ cái này shop kiểm tra lại rồi báo bạn liền nha, bạn nhắn tin cho shop giúp mình nhé.\"\n"
        "- Nếu bình luận là spam, xúc phạm hoặc không cần trả lời, chỉ trả về đúng chữ SKIP.\n"
        + reply_rules(s)
    )
    return "\n".join(x for x in lines if x)


# Hãng có API tương thích OpenAI: khách chỉ dán khóa, địa chỉ máy chủ có sẵn.
# prefer: model tự chọn khi để trống (regex, theo thứ tự); fam: tiền tố tên model của hãng.
COMPAT_PRESETS = {
    "deepseek": {"label": 'DeepSeek', "base": 'https://api.deepseek.com/v1', "prefer": ('^deepseek-chat$',), "fam": ('deepseek',)},
    "groq": {"label": 'Groq', "base": 'https://api.groq.com/openai/v1', "prefer": ('^llama-3\\.3-70b', '^openai/gpt-oss-120b', '^qwen'), "fam": ('llama-', 'openai/gpt-oss', 'qwen/', 'meta-llama/', 'moonshotai/')},
    "openrouter": {"label": 'OpenRouter', "base": 'https://openrouter.ai/api/v1', "prefer": ('^google/gemini-[\\d.]+-flash$', '^deepseek/deepseek-chat', '^openai/gpt-[\\w.]+-mini$'), "fam": ('google/', 'openai/', 'anthropic/', 'deepseek/', 'meta-llama/', 'x-ai/', 'qwen/', 'mistralai/')},
    "xai": {"label": 'Grok (xAI)', "base": 'https://api.x.ai/v1', "prefer": ('^grok-.*fast', '^grok-.*mini', '^grok-'), "fam": ('grok',)},
    "mistral": {"label": 'Mistral', "base": 'https://api.mistral.ai/v1', "prefer": ('^mistral-small-latest$', '^mistral-medium-latest$', '^mistral-large-latest$'), "fam": ('mistral-', 'magistral', 'ministral')},
    "qwen": {"label": 'Qwen (Alibaba)', "base": 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1', "prefer": ('^qwen-flash$', '^qwen-plus$', '^qwen-turbo$', '^qwen'), "fam": ('qwen',)},
    "kimi": {"label": 'Kimi (Moonshot)', "base": 'https://api.moonshot.ai/v1', "prefer": ('^kimi-k2', '^moonshot-v1-8k'), "fam": ('kimi', 'moonshot')},
}

# Flash sale đang chạy (engine đặt): {"name", "price", "old", "until"(epoch)}; rỗng = không có
FLASH: dict = {}
# Minigame quay số đang mở (engine đặt): {"prize", "keyword", "winners", "until"}; rỗng = không có
GIVEAWAY: dict = {}


def flash_for(name: str) -> dict | None:
    import time as _t
    f = FLASH
    return f if f and f.get("name") == name and f.get("until", 0) > _t.time() else None


PROVIDERS = {
    "builtin": {"label": "AI có sẵn của LiveMate", "key": "", "model": ""},
    "claude": {"label": "Claude (Anthropic)", "key": "anthropic_api_key", "model": "model"},
    "openai": {"label": "ChatGPT (OpenAI)", "key": "openai_api_key", "model": "openai_model"},
    "gemini": {"label": "Gemini (Google)", "key": "gemini_api_key", "model": "gemini_model"},
    "compat": {"label": "AI tương thích OpenAI (Ollama / máy chủ khác)", "key": "compat_api_key",
               "model": "compat_model"},
    **{p: {"label": v["label"], "key": f"{p}_api_key", "model": f"{p}_model", "who": v["label"]}
       for p, v in COMPAT_PRESETS.items()},
}
ENABLED_PROVIDERS = ("builtin", "openai", "gemini")  # chỉ dùng ChatGPT + Gemini (AI có sẵn = Gemini qua máy chủ LiveMate)
_COMPAT_SKIP = re.compile(r"embed|whisper|tts|guard|vision|image|audio|ocr|moderation|rerank|transcribe|realtime|"
                          r"search|-vl|speech|dall-e|stable-diffusion", re.I)


def rank_preset_models(p: str, ids: list[str]) -> list[str]:
    """Model chat dùng được, model nên tự chọn đứng đầu (theo prefer, rồi bản mới hơn trước)."""
    prefer = COMPAT_PRESETS[p]["prefer"]
    chat = [m for m in ids if not _COMPAT_SKIP.search(m)]

    def score(m: str) -> int:
        for i, rx in enumerate(prefer):
            if re.search(rx, m):
                return i
        return len(prefer)
    chat.sort(key=lambda m: m, reverse=True)  # tên lớn hơn ~ bản mới hơn
    chat.sort(key=lambda m: (m.endswith(":free"), score(m)))  # bản :free giới hạn chặt -> để cuối
    return chat


def provider_ready(s: dict, p: str) -> bool:
    """Đã đủ thông tin để gọi nhà cung cấp p chưa (compat: cần địa chỉ; Ollama trên máy không cần khóa)."""
    if p == "builtin":
        return bool(builtin_url())
    if p == "compat":
        return bool((s.get("compat_base_url") or "").strip())
    return bool((s.get(PROVIDERS[p]["key"]) or "").strip())
_OPENAI_SKIP = ("audio", "realtime", "search", "transcribe", "tts", "image", "instruct", "codex", "embedding", "moderation")
_GEMINI_SKIP = ("image", "tts", "audio", "live", "embedding", "aqa", "robotics", "computer", "native")


class AIResponder:
    def __init__(self) -> None:
        self._style_i = 0
        self._clients: dict[tuple, object] = {}
        self._auto_models: dict[tuple, str] = {}

    # ---------- clients ----------
    def _client(self, provider: str, key: str, base: str = ""):
        self._compat_base = base
        ck = (provider, key, base)
        if ck not in self._clients:
            if provider == "claude":
                # Empty key -> SDK falls back to ANTHROPIC_API_KEY / `ant auth login` profile.
                self._clients[ck] = anthropic.AsyncAnthropic(api_key=key or None, timeout=60.0)
            elif provider == "openai":
                import openai
                if not key and not os.environ.get("OPENAI_API_KEY"):
                    raise MissingKey()
                self._clients[ck] = openai.AsyncOpenAI(api_key=key or None, timeout=60.0)
            elif provider in COMPAT_PRESETS:
                import openai
                if not key:
                    raise MissingKey()
                self._clients[ck] = openai.AsyncOpenAI(api_key=key, base_url=COMPAT_PRESETS[provider]["base"],
                                                       timeout=60.0, max_retries=1)
            elif provider == "compat":
                import openai
                base = (self._compat_base or "").strip().rstrip("/")
                if not base:
                    raise MissingKey()
                self._clients[ck] = openai.AsyncOpenAI(api_key=key or "khong-can-khoa", base_url=base, timeout=90.0)
            else:
                from google import genai
                if not key and not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
                    raise MissingKey()
                self._clients[ck] = genai.Client(api_key=key or None)
        return self._clients[ck]

    async def _model(self, provider: str, s: dict, client) -> str:
        chosen = (s.get(PROVIDERS[provider]["model"]) or "").strip()
        if chosen:
            return chosen
        if provider == "claude":
            return "claude-opus-5-5"
        ck = (provider, s.get(PROVIDERS[provider]["key"], ""))
        if ck not in self._auto_models:
            models = await self.list_models(provider, s)
            if not models:
                raise RuntimeError("Key này không dùng được model nào.")
            self._auto_models[ck] = models[0]
        return self._auto_models[ck]

    async def list_models(self, provider: str, s: dict) -> list[str]:
        """Chat models the key can use, best default first (fast 'mini'/'flash' tier, newest first)."""
        if effective_provider({**s, "ai_provider": provider}) == "builtin":
            await self._builtin(s, "", "Trả lời đúng một chữ: OK", None)  # kiểm tra kết nối máy chủ AI
            return ["tự động (máy chủ LiveMate chọn)"]
        key = (s.get(PROVIDERS[provider]["key"]) or "").strip()
        client = self._client(provider, key, (s.get("compat_base_url") or "") if provider == "compat" else "")
        if provider == "claude":
            ids = [m.id async for m in client.models.list()]
            return sorted(ids, key=lambda m: ("opus" not in m, m), reverse=False)
        if provider in COMPAT_PRESETS:
            return rank_preset_models(provider, [m.id async for m in client.models.list()])
        if provider == "compat":
            ids = [m.id async for m in client.models.list()]
            return sorted(ids, key=lambda m: (any(x in m.lower() for x in ("embed", "whisper", "tts", "guard")), m))
        if provider == "openai":
            models = [m async for m in client.models.list()]
            chat = [m for m in models if m.id.startswith(("gpt-", "o")) and not any(x in m.id for x in _OPENAI_SKIP)]
            chat.sort(key=lambda m: m.created, reverse=True)
            fast = [m.id for m in chat if "mini" in m.id and "nano" not in m.id]
            return fast + [m.id for m in chat if m.id not in fast]
        pager = await client.aio.models.list()
        names = []
        async for m in pager:
            name = (m.name or "").removeprefix("models/")
            actions = m.supported_actions or []
            if name.startswith("gemini") and "generateContent" in actions and not any(x in name for x in _GEMINI_SKIP):
                names.append(name)

        def rank(n: str):
            m = re.search(r"gemini-(\d+)(?:\.(\d+))?", n)
            ver = (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)
            stable = "preview" not in n and "exp" not in n
            return ("flash" in n and "lite" not in n, stable, ver, "latest" not in n)
        return sorted(set(names), key=rank, reverse=True)

    # ---------- one call, any provider ----------
    async def _builtin(self, s: dict, system: str, prompt: str, schema: dict | None) -> str | None:
        """Gọi máy chủ AI có sẵn bằng key bản quyền + mã máy (khách không cần khóa AI riêng)."""
        import urllib.error
        import urllib.request
        from .license import machine_code
        body = json.dumps({"license": (s.get("license_key") or "").strip() or None, "machine": machine_code(),
                           "system": system, "prompt": prompt, "schema": schema}).encode()
        req = urllib.request.Request(builtin_url() + "/v1/generate", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "LiveMate"})

        def go():
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                try:
                    msg = json.loads(e.read()).get("error")
                except Exception:  # noqa: BLE001
                    msg = None
                raise BuiltinError(msg or f"Máy chủ AI lỗi ({e.code}).") from None
            except (urllib.error.URLError, TimeoutError, OSError):
                raise BuiltinError("Không kết nối được máy chủ AI. Kiểm tra mạng.") from None

        data = await asyncio.to_thread(go)
        return (data.get("text") or "").strip() or None

    # ---------- nhiều tầng dự phòng ----------
    def tiers(self, s: dict) -> list[str]:
        """Thứ tự nhà cung cấp sẽ thử. Tắt dự phòng = chỉ 1 nhà cung cấp như cũ."""
        if not s.get("ai_fallback"):
            return [effective_provider(s)]
        out = []
        for t in s.get("ai_tiers") or []:
            p = (t or {}).get("p")
            if not (t or {}).get("on") or p not in ENABLED_PROVIDERS or p in out:
                continue
            if provider_ready(s, p):
                out.append(p)
        return out or [effective_provider(s)]

    @staticmethod
    def _task_model(s: dict, provider: str, task: str) -> dict:
        """Model riêng theo việc, chỉ áp khi đúng hãng của tầng (gemini-…, gpt-…, claude-…)."""
        m = (s.get("ai_model_reply" if task == "reply" else "ai_model_script") or "").strip()
        if "::" in m:  # "hãng::model" (chọn từ danh sách theo hãng): chỉ áp cho đúng hãng đó
            pp, mm = m.split("::", 1)
            return {PROVIDERS[provider]["model"]: mm} if pp == provider and provider in PROVIDERS and PROVIDERS[provider]["model"] else {}
        fam = {"gemini": ("gemini",), "openai": ("gpt", "o1", "o3", "o4", "chatgpt"), "claude": ("claude",),
               "compat": ("deepseek", "qwen", "llama", "gemma", "mistral", "phi", "openai/", "google/", "anthropic/",
                          "meta-llama/", "x-ai/", "grok")}
        fam.update({p: v["fam"] for p, v in COMPAT_PRESETS.items()})
        if m and provider in fam and m.lower().startswith(fam[provider]):
            return {PROVIDERS[provider]["model"]: m}
        return {}

    def _task_tier(self, s: dict, task: str, tiers: list[str]) -> str:
        """Tầng (trong các tầng đang dùng) ứng với model riêng đã chọn cho việc này; '' nếu Tự động / không khớp."""
        for p in tiers:
            if self._task_model(s, p, task):
                return p
        return ""

    async def _complete(self, s: dict, system: str, prompt: str, schema: dict | None = None,
                        effort: str = "low", task: str = "script") -> str | None:
        import time as _t
        if not hasattr(self, "_down"):
            self._down: dict[str, float] = {}
            self.tier_errors: dict[str, str] = {}
            self.last_tier = ""
        tiers = self.tiers(s)
        first = self._task_tier(s, task, tiers)
        if first:  # đã chọn model riêng cho việc này: gọi tầng của model đó trước, các tầng khác đỡ phía sau
            tiers = [first] + [p for p in tiers if p != first]
        now = _t.monotonic()
        live = [p for p in tiers if self._down.get(p, 0) <= now] or tiers
        last = None
        for p in live:
            try:
                out = await self._complete_one({**s, **self._task_model(s, p, task)}, p, system, prompt, schema, effort)
                self.last_tier = p
                self.tier_errors.pop(p, None)
                return out
            except Exception as exc:  # noqa: BLE001
                last = exc
                self.tier_errors[p] = describe_error(exc, PROVIDERS[p].get("who"))
                if len(live) > 1:  # còn tầng khác: tạm bỏ qua tầng này
                    self._down[p] = now + max(1.0, float(s.get("ai_tier_cooldown_min") or 10)) * 60
        raise last

    async def test_tier(self, s: dict, provider: str, question: str) -> dict:
        import time as _t
        t0 = _t.monotonic()
        try:
            text = await self._complete_one({**s, **self._task_model(s, provider, "reply")}, provider,
                                            build_system_prompt(s), f"Bình luận cần trả lời, từ Khách test: {question}",
                                            None, "low")
            if hasattr(self, "_down"):
                self._down.pop(provider, None)
            return {"ok": True, "ms": int((_t.monotonic() - t0) * 1000), "text": text or "(AI chọn bỏ qua)"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "ms": int((_t.monotonic() - t0) * 1000),
                    "error": describe_error(exc, PROVIDERS.get(provider, {}).get("who"))}

    def tier_status(self, s: dict) -> list[dict]:
        import time as _t
        now = _t.monotonic()
        out = []
        for p in self.tiers(s):
            down = getattr(self, "_down", {}).get(p, 0)
            out.append({"p": p, "label": PROVIDERS[p]["label"], "skipped_sec": max(0, int(down - now)),
                        "error": getattr(self, "tier_errors", {}).get(p, "")})
        return out

    async def _complete_one(self, s: dict, provider: str, system: str, prompt: str, schema: dict | None = None,
                            effort: str = "low") -> str | None:
        if provider == "builtin":
            return await self._builtin(s, system, prompt, schema)
        key = (s.get(PROVIDERS[provider]["key"]) or "").strip()
        client = self._client(provider, key, (s.get("compat_base_url") or "") if provider == "compat" else "")
        model = await self._model(provider, s, client)

        if provider == "claude":
            output_config = {"effort": effort}
            if schema:
                output_config["format"] = {"type": "json_schema", "schema": schema}
            response = await client.beta.messages.create(
                model=model,
                max_tokens=16000 if schema else 4000,
                thinking={"type": "adaptive"},
                output_config=output_config,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                system=system,
                messages=[{"role": "user", "content": prompt}],
            )
            if response.stop_reason in ("refusal", "max_tokens"):
                return None
            return "".join(b.text for b in response.content if b.type == "text").strip()

        if provider in COMPAT_PRESETS:
            return await self._compat_chat(client, model, system, prompt, schema)

        if provider == "compat":
            root = ollama_root(s.get("compat_base_url") or "")
            if root:
                return await self._ollama_chat(root, model, system, prompt, schema)
            return await self._compat_chat(client, model, system, prompt, schema)

        if provider == "openai":
            import openai
            kwargs = {"model": model, "messages": [{"role": "system", "content": system},
                                                    {"role": "user", "content": prompt}]}
            if schema:
                kwargs["response_format"] = {"type": "json_schema",
                                             "json_schema": {"name": "result", "schema": schema, "strict": True}}
            if model.startswith(("gpt-5", "o")):  # reasoning models: keep chat replies fast
                kwargs["reasoning_effort"] = "low" if effort == "low" else "medium"
            try:
                r = await client.chat.completions.create(**kwargs)
            except openai.BadRequestError as exc:
                if "reasoning_effort" not in kwargs or "reasoning" not in str(exc).lower():
                    raise
                kwargs.pop("reasoning_effort")
                r = await client.chat.completions.create(**kwargs)
            msg = r.choices[0].message
            if getattr(msg, "refusal", None):
                return None
            return (msg.content or "").strip()

        from google.genai import types
        cfg = types.GenerateContentConfig(system_instruction=system)
        if schema:
            cfg.response_mime_type = "application/json"
            cfg.response_json_schema = schema
        r = await client.aio.models.generate_content(model=model, contents=prompt, config=cfg)
        return (r.text or "").strip()

    @staticmethod
    async def _ollama_chat(root: str, model: str, system: str, prompt: str, schema: dict | None) -> str | None:
        """API gốc của Ollama: đặt được keep_alive / num_ctx và ép JSON theo lược đồ (lối /v1 không có keep_alive)."""
        import httpx
        body = {"model": model, "stream": False, "keep_alive": OLLAMA_KEEP,
                "options": {"temperature": 0.4, "num_ctx": OLLAMA_CTX,  # thấp: model nhỏ ít bịa hơn
                            **({} if schema else {"num_predict": 320})},  # chặn trả lời lan man
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        if schema:
            body["format"] = schema
        async with httpx.AsyncClient(timeout=180) as c:
            r = await c.post(f"{root}/api/chat", json=body)
        if r.status_code == 404:
            raise RuntimeError(f"Ollama chưa có model {model} (mở cmd gõ: ollama pull {model})")
        r.raise_for_status()
        text = ((r.json().get("message") or {}).get("content") or "").strip()
        text = re.sub(r"(?s)<think>.*?</think>", "", text).strip()
        if schema:
            m = re.search(r"\{.*\}", text, re.S)
            text = m.group(0) if m else text
        return text

    @staticmethod
    async def _compat_chat(client, model: str, system: str, prompt: str, schema: dict | None) -> str | None:
        """Máy chủ tương thích OpenAI: không phải nơi nào cũng hỗ trợ json_schema -> lùi dần json_object -> chữ thường."""
        import openai
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        tries = [None]
        if schema:
            hint = ("\n\nChỉ trả về DUY NHẤT một đối tượng JSON đúng lược đồ sau, không giải thích, không markdown:\n"
                    + json.dumps(schema, ensure_ascii=False))
            msgs[1] = {"role": "user", "content": prompt + hint}
            tries = [{"type": "json_schema", "json_schema": {"name": "result", "schema": schema, "strict": True}},
                     {"type": "json_object"}, None]
        last = None
        for rf in tries:
            kw = {"model": model, "messages": msgs, "temperature": 0.4}  # thấp: model nhỏ ít bịa hơn
            if rf:
                kw["response_format"] = rf
            try:
                r = await client.chat.completions.create(**kw)
            except (openai.BadRequestError, openai.UnprocessableEntityError) as exc:
                last = exc
                continue
            text = (r.choices[0].message.content or "").strip()
            text = re.sub(r"(?s)<think>.*?</think>", "", text).strip()  # model suy luận (DeepSeek-R1, Qwen3) in phần nghĩ
            if schema:
                m = re.search(r"\{.*\}", text, re.S)
                text = m.group(0) if m else text
            return text
        raise last

    async def _ask(self, s: dict, user_text: str) -> str | None:
        text = await self._complete(s, build_system_prompt(s), user_text, effort=s.get("effort") or "low", task="reply")
        if not text or text.upper().startswith("SKIP"):
            return None
        from .policy import clean_text
        return clean_text(s, text)

    async def _ask_json(self, s: dict, prompt: str, schema: dict, system: str | None = None) -> dict | None:
        text = await self._complete(s, system or build_system_prompt(s), prompt, schema=schema, effort="medium")
        if not text:
            return None
        text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
        return json.loads(text)

    async def extract_product(self, s: dict, page_text: str, url: str = "") -> dict | None:
        schema = {
            "type": "object",
            "properties": {
                "found": {"type": "boolean"},
                "name": {"type": "string"},
                "price": {"type": "string"},
                "desc": {"type": "string"},
                "script": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["found", "name", "price", "desc", "script"],
            "additionalProperties": False,
        }
        prompt = (
            "Dưới đây là nội dung một trang sản phẩm (hoặc mô tả do người bán dán vào). Hãy trích:\n"
            "- name: tên sản phẩm ngắn gọn, dễ đọc to (bỏ ký hiệu, mã, hashtag)\n"
            "- price: giá bán hiện tại, dạng nói được như '159k' hoặc '159.000đ'; để trống nếu không thấy\n"
            "- desc: mô tả 1-3 câu: chất liệu, size, màu, điểm nổi bật, chỉ lấy từ nội dung\n"
            "- script: 6 câu ngắn để người dẫn live đọc giới thiệu sản phẩm (giới thiệu, ưu điểm, giá, kêu gọi đặt hàng)\n"
            "- found=false nếu nội dung không phải trang sản phẩm (ví dụ trang đăng nhập, captcha, lỗi)\n"
            "Không bịa thông tin không có trong nội dung.\n\n"
            f"Link: {url}\n\nNội dung:\n{page_text[:20000]}"
        )
        return await self._ask_json(s, prompt, schema, system="Bạn trích xuất thông tin sản phẩm cho người bán hàng livestream Việt Nam.")

    async def extract_products(self, s: dict, page_text: str) -> list[dict]:
        """Danh sách sản phẩm trên trang đang mở (giỏ hàng phiên live, trang quản lý sản phẩm, cửa hàng...)."""
        schema = {
            "type": "object",
            "properties": {"products": {"type": "array", "items": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "price": {"type": "string"}, "desc": {"type": "string"},
                               "platform_name": {"type": "string"}},
                "required": ["name", "price", "desc", "platform_name"],
                "additionalProperties": False,
            }}},
            "required": ["products"],
            "additionalProperties": False,
        }
        prompt = (
            "Dưới đây là chữ trên một trang của sàn (giỏ hàng phiên live, danh sách sản phẩm, gian hàng...). "
            "Liệt kê TỪNG sản phẩm đang bán theo đúng thứ tự trên trang:\n"
            "- platform_name: tên đầy đủ đúng như trên trang (để app tìm và bấm Ghim)\n"
            "- name: tên ngắn gọn, dễ đọc to (bỏ mã, hashtag, ký hiệu, từ khóa nhồi)\n"
            "- price: giá bán hiện tại dạng nói được ('159k' hoặc '159.000đ'), trống nếu không thấy\n"
            "- desc: 1 câu điểm nổi bật nếu trang có, không bịa\n"
            "Bỏ qua menu, quảng cáo, sản phẩm gợi ý của shop khác. Không có sản phẩm nào thì trả mảng rỗng.\n\n"
            f"Nội dung:\n{page_text[:28000]}"
        )
        data = await self._ask_json(s, prompt, schema, system="Bạn trích danh sách sản phẩm cho người bán hàng livestream Việt Nam.")
        return [p for p in (data or {}).get("products") or [] if (p.get("name") or "").strip()]

    async def summarize_faq(self, s: dict, questions: list[str]) -> list[dict]:
        schema = {
            "type": "object",
            "properties": {"groups": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "count": {"type": "integer"},
                    "keywords": {"type": "string"},
                    "answer": {"type": "string"},
                },
                "required": ["question", "count", "keywords", "answer"],
                "additionalProperties": False,
            }}},
            "required": ["groups"],
            "additionalProperties": False,
        }
        prompt = (
            "Đây là các bình luận dạng câu hỏi của khách trong các buổi live gần đây. Gom các câu cùng ý thành nhóm, "
            "sắp xếp theo số lần hỏi giảm dần, tối đa 12 nhóm. Với mỗi nhóm:\n"
            "- question: câu hỏi đại diện\n- count: số bình luận thuộc nhóm\n"
            "- keywords: 2-5 từ khóa ngắn khách hay gõ (cả kiểu viết tắt, không dấu), cách nhau bằng dấu phẩy; "
            "chọn từ đặc trưng để không bắt nhầm câu khác\n"
            "- answer: câu trả lời ngắn để đọc to, dựa trên thông tin shop/sản phẩm; nếu thiếu thông tin thì để trống\n\n"
            + "\n".join(f"- {q}" for q in questions[:400])
        )
        data = await self._ask_json(s, prompt, schema)
        return (data or {}).get("groups", [])

    async def review_session(self, s: dict, report: dict) -> str | None:
        system = ("Bạn là chuyên gia livestream bán hàng ở Việt Nam. Nhận xét ngắn gọn, thực tế, bằng tiếng Việt, "
                  "dạng gạch đầu dòng, không quá 12 dòng.")
        data = {k: v for k, v in report.items() if k not in ("timeline", "review", "id", "ts")}
        tl = report.get("timeline") or []
        if tl:  # gom theo 10 phút cho gọn: AI vẫn thấy lúc nào đông, lúc nào chốt được đơn
            data["theo_10_phut"] = [
                {"tu_phut": i, "binh_luan": sum(x["c"] for x in tl[i:i + 10]),
                 "chot_don": sum(x["o"] for x in tl[i:i + 10]), "nguoi_xem_cao_nhat": max(x["v"] for x in tl[i:i + 10])}
                for i in range(0, len(tl), 10)]
        prompt = (
            "Số liệu buổi live vừa rồi (JSON):\n" + json.dumps(data, ensure_ascii=False)[:15000] +
            "\n\nHãy viết: 1) 2-3 điểm tốt, 2) 2-3 vấn đề cần cải thiện (dựa trên câu hỏi khách hay hỏi, "
            "tỷ lệ chốt đơn trên bình luận, sản phẩm bán chạy), 3) 3 việc cụ thể nên làm ở buổi live sau "
            "(ví dụ thêm quy tắc trả lời nhanh nào, ghim sản phẩm nào lâu hơn)."
        )
        return await self._complete(s, system, prompt, effort="medium")

    async def reply_comment(
        self, s: dict, nickname: str, comment: str, recent: list[str], pinned: str | None = None, refs: str = ""
    ) -> str | None:
        context = (refs + "\n\n") if refs else ""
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

    async def generate_segment(self, s: dict, product: dict | None, recent: list[str], seconds: int,
                               angle: str, duo: bool = False) -> list[tuple[str, str]]:
        """Đoạn kịch bản liền mạch ~seconds giây -> [(người nói, câu)], KHÁC các đoạn vừa phát (recent).
        duo=False: mọi câu của người dẫn ("A"). duo=True: hội thoại người dẫn "A" + người phụ live "B"."""
        words = max(40, int(seconds * 3.6))  # giọng đọc tiếng Việt ~3.6 chữ/giây
        if product:
            about = (f"Sản phẩm đang giới thiệu: {product.get('name', '')}"
                     + (f" | Giá: {product['price']}" if product.get("price") else "")
                     + (f" | {product['desc']}" if product.get("desc") else ""))
        else:
            about = "Chưa ghim sản phẩm nào: nói chung về shop và các sản phẩm đang bán."
        prev = "\n\n".join(f"[Đoạn {i + 1}]\n{t}" for i, t in enumerate(recent[-3:])) or "(chưa có)"
        extra = ""
        if product:
            offers = [x.strip() for x in (product.get("offers") or "").splitlines() if x.strip()]
            if offers:
                extra += ("\nCâu ưu đãi/FOMO được phép nhắc (chỉ dùng đúng các ý này, không bịa thêm khuyến mãi):\n"
                          + "\n".join(f"- {o}" for o in offers[:8]))
            styles = [x.strip() for x in re.split(r"\n\s*-{3,}\s*\n", product.get("styles") or "") if x.strip()]
            if styles:
                sample = styles[self._style_i % len(styles)]
                self._style_i += 1
                extra += ("\nKịch bản mẫu — CHỈ học phong cách (giọng văn, nhịp câu, cách xưng hô), KHÔNG lấy dữ kiện, "
                          "giá hay ưu đãi từ mẫu:\n<<<\n" + sample[:2500] + "\n>>>")
        who_rule = ""
        if duo:
            who_rule = ("\nĐây là LIVE ĐÔI: viết thành hội thoại tự nhiên giữa người dẫn chính (A, nói khoảng 2/3) và người "
                        "phụ live (B: hỏi lại điều khách hay thắc mắc, xác nhận giá/ưu đãi, chêm vui, nhắc bình luận chốt "
                        "đơn). Mỗi phần tử BẮT ĐẦU bằng 'A: ' hoặc 'B: '. Không gọi nhau là A/B; không 2 người nói cùng "
                        "một ý.\n")
        prompt = (
            f"{about}\n\nViết đoạn kịch bản tiếp theo để người dẫn tự nói liền mạch, dài khoảng {words} chữ "
            f"(~{seconds} giây), {max(4, words // 18)}–{max(6, words // 12)} câu.\n"
            f"Góc tiếp cận lần này: {angle}.\n{who_rule}{extra}\n\n"
            "Các đoạn vừa phát gần đây (KHÔNG lặp lại câu mở đầu, ý chính, cách diễn đạt hay câu kêu gọi mua hàng của chúng; "
            f"phải mở đầu khác và kêu gọi mua hàng theo cách khác):\n{prev}"
        )
        schema = {"type": "object", "properties": {"lines": {"type": "array", "items": {"type": "string"}}},
                  "required": ["lines"], "additionalProperties": False}
        data = await self._ask_json({**s, "max_reply_chars": words * 8}, prompt, schema, system=build_host_prompt(s))
        out = []
        for x in (data or {}).get("lines") or []:
            ln = str(x).strip().lstrip("-•*0123456789.) ").strip()
            who = "A"
            m = re.match(r"^\s*([ABab])\s*[:：\-–]\s*(.*)$", ln)
            if m:
                who, ln = m.group(1).upper(), m.group(2).strip()
            from .policy import clean_text
            ln = clean_text(s, ln) or ""
            if len(ln) > 2:
                out.append((who if duo else "A", ln))
        return out

    async def product_kit(self, s: dict, product: dict) -> dict:
        """Thông tin bán hàng + câu ưu đãi + 15 hỏi–đáp, chỉ dựa trên thông tin người bán đưa."""
        from .policy import clean_text
        info = (f"Tên: {product.get('name', '')}\nGiá: {product.get('price', '')}\n"
                f"Thông tin người bán đã có: {product.get('desc', '')}\nƯu đãi người bán đã ghi: {product.get('offers', '')}")
        schema = {"type": "object", "properties": {
            "desc": {"type": "string"},
            "offers": {"type": "array", "items": {"type": "string"}},
            "qa": {"type": "array", "items": {"type": "object", "properties": {
                "q": {"type": "string"}, "a": {"type": "string"}}, "required": ["q", "a"], "additionalProperties": False}},
        }, "required": ["desc", "offers", "qa"], "additionalProperties": False}
        prompt = (
            "Soạn bộ tài liệu bán hàng livestream cho sản phẩm dưới đây, CHỈ dựa trên thông tin được cho:\n"
            "- desc: 4-6 câu thông tin bán hàng (chất liệu/thành phần, công dụng, ai dùng hợp, cách dùng, điểm nổi bật). "
            "Thiếu dữ kiện thì không bịa, viết chung chung hợp lý.\n"
            "- offers: 3-5 câu tạo động lực mua (FOMO) TRUNG THỰC: chỉ nhắc ưu đãi người bán đã ghi; nếu không có ưu đãi "
            "thì dùng lời mời bấm giỏ hàng, hỏi size, chốt đơn trong live — không bịa giảm giá, quà tặng, số lượng có hạn.\n"
            "- qa: đúng 15 cặp câu hỏi khách hay hỏi khi xem live (giá, size, màu, chất liệu, cách dùng, giao hàng, đổi "
            "trả, bảo quản...) với câu trả lời ngắn để đọc to (≤ 35 chữ). Câu nào không có dữ kiện thì trả lời mời khách "
            "nhắn tin cho shop hoặc bấm giỏ hàng xem chi tiết — không bao giờ nói 'không có thông tin'.\n\n" + info
        )
        data = await self._ask_json({**s, "max_reply_chars": 4000}, prompt, schema) or {}
        return {"desc": clean_text(s, data.get("desc") or "") or "",
                "offers": [o for o in (clean_text(s, x) for x in data.get("offers") or []) if o],
                "qa": [{"q": x["q"].strip(), "a": clean_text(s, x["a"].strip()) or ""}
                       for x in data.get("qa") or [] if x.get("q") and x.get("a")]}

    async def engage_lines(self, s: dict, product: dict) -> list[str]:
        """8 câu hỏi mồi bình luận (dễ trả lời, trung thực) cho người dẫn đọc khi live vắng."""
        from .policy import clean_text
        info = (f"Sản phẩm đang ghim: {product.get('name', '')} | giá {product.get('price', '')} | {product.get('desc', '')}"
                if product.get("name") else "Chưa ghim sản phẩm nào.")
        schema = {"type": "object", "properties": {"lines": {"type": "array", "items": {"type": "string"}}},
                  "required": ["lines"], "additionalProperties": False}
        prompt = ("Viết 8 câu ngắn (≤ 30 chữ) để người dẫn livestream bán hàng đọc to khi phiên live đang vắng bình luận, "
                  "mời người xem bình luận bằng câu hỏi RẤT dễ trả lời (chọn 1 hay 2, màu nào, tỉnh nào, size nào, "
                  "muốn xem mẫu nào). Không bịa giảm giá, quà tặng, số lượng có hạn; không giả vờ có khách đang mua. "
                  "Có thể dùng {product} thay cho tên sản phẩm đang ghim.\n\n" + info)
        data = await self._ask_json({**s, "max_reply_chars": 2000}, prompt, schema) or {}
        return [x for x in (clean_text(s, " ".join(str(v).split())) for v in data.get("lines") or []) if x][:12]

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
        from .policy import clean_text
        lines = [clean_text(s, ln.strip().lstrip("-•*0123456789.) ").strip()) for ln in text.splitlines()]
        return [ln for ln in lines if ln]


# góc tiếp cận xoay vòng cho kịch bản tự làm mới (chỉ dựa trên thông tin thật của sản phẩm, không bịa đánh giá)
SEGMENT_ANGLES = [
    "mở đầu bằng một câu hỏi gợi tò mò, rồi giới thiệu sản phẩm và ưu điểm chính",
    "hướng dẫn cách dùng / cách bảo quản từng bước, xen lời mời đặt hàng",
    "trả lời trước các thắc mắc khách hay hỏi (giá, giao hàng, đổi trả, ai dùng được)",
    "gợi ý ai nên dùng và dùng vào lúc nào, nói về lợi ích thiết thực",
    "nhấn mạnh chất lượng, nguồn gốc, điểm khác biệt so với hàng thông thường",
    "tóm tắt nhanh 3 lý do nên mua hôm nay rồi kêu gọi bình luận/đặt hàng",
    "chào khách mới vào live, giới thiệu shop đang bán gì, mời thả tim và follow",
]


def build_host_prompt(s: dict) -> str:
    """Prompt hệ thống cho người dẫn TỰ NÓI (không trả lời bình luận): giữ tính cách + thông tin shop/sản phẩm."""
    base = build_system_prompt(s).split("\nBạn đang trả lời bình luận")[0]
    return base + (
        "\nBạn là người dẫn livestream bán hàng đang TỰ NÓI (không có ai hỏi). Lời của bạn được đọc to bằng giọng nói:\n"
        f"- Viết {live_language(s)} nói tự nhiên, thân thiện, câu ngắn (tối đa ~25 chữ mỗi câu).\n"
        "- Không markdown, emoji, ký hiệu, số thứ tự, đường link.\n"
        "- Chỉ dùng thông tin shop/sản phẩm ở trên. Không bịa giá, khuyến mãi, thông số, lời khen của khách hay cam kết chữa bệnh."
    )


def describe_error(exc: Exception, who: str | None = None) -> str:
    """Friendly Vietnamese message for errors from Claude, OpenAI or Gemini (who: tên hãng khi gọi qua lối OpenAI)."""
    if isinstance(exc, BuiltinError):
        return str(exc)
    if isinstance(exc, MissingKey):
        return "Chưa nhập API key cho nhà cung cấp AI đang chọn. Vào Cài đặt > AI."
    name = type(exc).__name__
    module = type(exc).__module__ or ""
    who = who or ("Claude" if module.startswith("anthropic") else "ChatGPT" if module.startswith("openai") else
                  "Gemini" if module.startswith("google") else "AI")
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    text = str(exc)
    if name == "AuthenticationError" or status in (401,) or "API key not valid" in text or "API_KEY_INVALID" in text:
        return f"API key {who} không hợp lệ. Kiểm tra lại trong Cài đặt."
    if "authentication" in text.lower() and who == "Claude":
        return "Chưa nhập API key Claude. Vào Cài đặt > AI."
    if name == "PermissionDeniedError" or status == 403:
        return f"API key {who} không có quyền dùng model này."
    if name == "NotFoundError" or status == 404:
        return f"Không tìm thấy model {who}. Để trống ô Model để app tự chọn."
    if name == "RateLimitError" or status == 429:
        return f"{who} đang giới hạn tốc độ hoặc hết hạn mức (429). Thử lại sau hoặc nạp thêm."
    if module.startswith("httpx") and ("Connect" in name or "Timeout" in name):  # chỉ lối Ollama trên máy dùng httpx trực tiếp
        return ("Không kết nối được Ollama trên máy. Mở Ollama (biểu tượng con lạc đà ở khay) rồi thử lại."
                if "Connect" in name else "Ollama trả lời quá lâu (máy yếu hoặc GPU đang bận). Thử model nhỏ hơn.")
    if name in ("APIConnectionError", "APITimeoutError") or "ConnectError" in name:
        return f"Không kết nối được tới {who}. Kiểm tra mạng."
    if status:
        return f"Lỗi {who} ({status}): {getattr(exc, 'message', None) or text[:200]}"
    return f"Lỗi AI: {text[:300]}"
