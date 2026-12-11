// Máy chủ AI trung gian của Livestream AI (Cloudflare Worker).
//
// App của khách KHÔNG chứa khóa Gemini. App gửi key bản quyền + mã máy -> Worker kiểm chữ ký Ed25519 của key
// (bằng khóa CÔNG KHAI, giống hệt app), giới hạn số lượt, rồi gọi Gemini bằng khóa của chủ shop (biến bí mật
// GEMINI_API_KEY, chỉ nằm trên Cloudflare). Người dùng thử (chưa có key) được hạn mức thấp hơn.
//
//   POST /v1/generate  {license?, machine, system, prompt, schema?}  -> {text}
//   GET  /v1/health                                                   -> {ok, model}

const MAX_INPUT = 24000; // ký tự system + prompt: chặn dùng chùa làm "Gemini miễn phí"
const MAX_OUTPUT_TOKENS = 4096;
const SKIP = ["image", "tts", "audio", "live", "embedding", "aqa", "robotics", "computer", "native", "thinking-exp", "lite"];

let modelCache = { name: null, at: 0 };

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json; charset=utf-8" },
  });
}

function b64urlToBytes(s) {
  s = s.replace(/-/g, "+").replace(/_/g, "/");
  s += "=".repeat((4 - (s.length % 4)) % 4);
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function importPublicKey(env) {
  const raw = b64urlToBytes((env.LICENSE_PUBLIC_KEY || "").trim());
  try {
    return await crypto.subtle.importKey("raw", raw, { name: "Ed25519" }, false, ["verify"]);
  } catch {
    return await crypto.subtle.importKey("raw", raw, { name: "NODE-ED25519", namedCurve: "NODE-ED25519" }, false, ["verify"]);
  }
}

// Key: LSAI-<b64url(payload)>.<b64url(sig)>, payload {"m": mã máy hoặc "*", "n": tên, "e": hết hạn (0 = vĩnh viễn)}
async function verifyLicense(env, key, machine) {
  key = (key || "").replace(/\s+/g, "");
  if (!key.startsWith("LSAI-") || !key.includes(".")) return null;
  const [body, sig] = key.slice(5).split(".", 2);
  let payloadBytes, data;
  try {
    payloadBytes = b64urlToBytes(body);
    const pub = await importPublicKey(env);
    const alg = pub.algorithm.name === "Ed25519" ? { name: "Ed25519" } : { name: "NODE-ED25519" };
    if (!(await crypto.subtle.verify(alg, pub, b64urlToBytes(sig), payloadBytes))) return null;
    data = JSON.parse(new TextDecoder().decode(payloadBytes));
  } catch {
    return null;
  }
  if (data.m !== "*" && data.m !== machine) return null;
  if (data.e && data.e < Date.now() / 1000) return null;
  return data;
}

async function limited(binding, key) {
  if (!binding) return false; // chưa cấu hình giới hạn (chạy thử) -> cho qua
  const { success } = await binding.limit({ key });
  return !success;
}

function versionKey(name) {
  // "models/gemini-2.5-flash" -> [2, 5]; bản preview xếp sau bản chính thức cùng số
  const m = name.match(/gemini-(\d+)(?:\.(\d+))?/);
  const v = m ? [parseInt(m[1], 10), parseInt(m[2] || "0", 10)] : [0, 0];
  return [...v, /preview|exp/.test(name) ? 0 : 1];
}

async function pickModel(env) {
  if (env.GEMINI_MODEL) return env.GEMINI_MODEL;
  if (modelCache.name && Date.now() - modelCache.at < 3600_000) return modelCache.name;
  const base = env.GEMINI_BASE || "https://generativelanguage.googleapis.com";
  const r = await fetch(`${base}/v1beta/models?pageSize=200`, { headers: { "x-goog-api-key": env.GEMINI_API_KEY } });
  if (!r.ok) throw new Error(`list models ${r.status}`);
  const names = ((await r.json()).models || [])
    .filter((m) => (m.supportedGenerationMethods || []).includes("generateContent"))
    .map((m) => m.name)
    .filter((n) => n.includes("flash") && !SKIP.some((k) => n.includes(k)));
  if (!names.length) throw new Error("không tìm thấy mô hình Flash");
  names.sort((a, b) => {
    const x = versionKey(a), y = versionKey(b);
    for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return y[i] - x[i];
    return a.length - b.length;
  });
  modelCache = { name: names[0], at: Date.now() };
  return names[0];
}

async function generate(env, system, prompt, schema) {
  const model = await pickModel(env);
  const base = env.GEMINI_BASE || "https://generativelanguage.googleapis.com";
  const gen = { maxOutputTokens: MAX_OUTPUT_TOKENS };
  if (schema) {
    gen.responseMimeType = "application/json";
    gen.responseJsonSchema = schema;
  }
  const body = {
    contents: [{ role: "user", parts: [{ text: prompt }] }],
    generationConfig: gen,
  };
  if (system) body.systemInstruction = { parts: [{ text: system }] };
  const path = model.startsWith("models/") ? model : `models/${model}`;
  const r = await fetch(`${base}/v1beta/${path}:generateContent`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-goog-api-key": env.GEMINI_API_KEY },
    body: JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const msg = (data.error && data.error.message) || `HTTP ${r.status}`;
    const err = new Error(msg);
    err.status = r.status === 429 ? 429 : 502;
    throw err;
  }
  const parts = (((data.candidates || [])[0] || {}).content || {}).parts || [];
  return { text: parts.map((p) => p.text || "").join("").trim(), model: path };
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/v1/health") {
      return json({ ok: true, configured: Boolean(env.GEMINI_API_KEY && env.LICENSE_PUBLIC_KEY) });
    }
    if (url.pathname !== "/v1/generate" || request.method !== "POST") return json({ error: "not found" }, 404);
    if (!env.GEMINI_API_KEY || !env.LICENSE_PUBLIC_KEY) return json({ error: "Máy chủ AI chưa cấu hình." }, 503);

    let body;
    try {
      body = await request.json();
    } catch {
      return json({ error: "bad json" }, 400);
    }
    const machine = String(body.machine || "").slice(0, 32);
    const system = String(body.system || "");
    const prompt = String(body.prompt || "");
    if (!machine || !prompt) return json({ error: "thiếu machine/prompt" }, 400);
    if (system.length + prompt.length > MAX_INPUT) return json({ error: "Yêu cầu quá dài." }, 413);

    const lic = body.license ? await verifyLicense(env, body.license, machine) : null;
    if (body.license && !lic) return json({ error: "Key bản quyền không hợp lệ hoặc đã hết hạn." }, 403);
    if (lic) {
      if (await limited(env.LICENSED, `lic:${body.license.slice(-24)}`)) {
        return json({ error: "Đang gửi quá nhiều yêu cầu AI, chờ 1 phút." }, 429);
      }
    } else {
      // dùng thử: hạn mức thấp theo máy + trần chung cho mọi máy dùng thử (chặn giả mã máy để dùng chùa)
      if ((await limited(env.TRIAL, `m:${machine}`)) || (await limited(env.TRIAL_ALL, "all"))) {
        return json({ error: "Bản dùng thử đang giới hạn lượt AI, chờ 1 phút hoặc kích hoạt bản quyền." }, 429);
      }
    }
    try {
      const out = await generate(env, system, prompt, body.schema || null);
      return json(out);
    } catch (e) {
      return json({ error: `AI lỗi: ${e.message}` }, e.status || 502);
    }
  },
};
