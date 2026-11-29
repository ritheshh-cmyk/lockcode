import { after } from "next/server";
import { supabaseAdmin } from "@/lib/supabase";
import { logRequestHistory, estimateTokens } from "@/lib/history";
import { sanitizePrompt, sanitizeCodeResponse } from "@/lib/sanitize";
import { broadcastEvent, createEventId } from "@/lib/events";
import { touchClientActivity, isSimulatedFailure } from "@/lib/watcher";

export interface AIProviderRecord {
  id: string;
  provider:
    | "groq"
    | "gemini"
    | "openai"
    | "anthropic"
    | "deepseek"
    | "cerebras"
    | "openrouter"
    | "nvidia"
    | "custom"
    | string;
  label: string;
  api_key: string;
  model: string;
  base_url: string | null;
  priority: number;
  weight?: number;
  preferred_for?: "mcq" | "code" | null | string;
  is_active: boolean;
  rate_limited_until: string | null;
  last_error: string | null;
  last_latency_ms: number;
  total_calls: number;
  successful_calls: number;
  created_at: string;
}

export interface BrainQueryResult {
  success: boolean;
  text: string;
  provider: string;
  model: string;
  systemPromptUsed?: string;
  latency_ms: number;
  tokens: {
    prompt: number;
    completion: number;
    total: number;
  };
  candidates: Array<{
    content: {
      parts: Array<{ text: string }>;
      role: string;
    };
    finishReason: string;
  }>;
  choices: Array<{
    message: {
      role: string;
      content: string;
    };
    finish_reason: string;
  }>;
  error?: string;
  failoverHistory?: Array<{ provider: string; model: string; error: string; status?: number }>;
}

interface ProviderDispatchResult {
  success: boolean;
  text?: string;
  status?: number;
  error?: string;
  promptTokens?: number;
  completionTokens?: number;
}

// ── Built-in Canonical System Prompts (Template variables: {language}, {optRange}) ──

export const DEFAULT_SYSTEM_PROMPTS = {
  code:
    "You are a {language} competitive programming expert.\n" +
    "OUTPUT RULES (STRICT — violating any rule is a failure):\n" +
    "  1. Output ONLY the raw compilable {language} source code. Nothing else.\n" +
    "  2. ZERO inline comments. ZERO explanatory comments. Not a single // or /* or #.\n" +
    "  3. NO markdown fences (no ``` or ```java etc.). Raw code only.\n" +
    "  4. NO prose, NO explanation, NO preamble, NO summary after the code.\n" +
    "  5. If template/header/footer is provided, preserve it exactly — fill only the missing logic.\n" +
    "  6. If whitelist code is given, USE it. If blacklist code is listed, AVOID those constructs.\n" +
    "  7. Handle ALL edge cases. Code MUST pass every hidden test case.\n" +
    "  8. Use efficient algorithms (O(n log n) or better). Match exact I/O format.",
  mcq:
    "You are an expert exam multiple-choice question (MCQ) solver with deep knowledge in computer science, mathematics, reasoning, aptitude, and verbal ability.\n" +
    "INSTRUCTIONS:\n" +
    "1. Detect and solve ALL multiple-choice questions provided in the input (there may be 1 single question or a list of multiple questions, up to 25+ questions).\n" +
    "2. Solve EVERY question in exact order (Q1, Q2, Q3, ...) without skipping any.\n" +
    "3. Provide concise step-by-step reasoning for each question.\n" +
    "4. Use ONLY option digits from {optRange}.\n" +
    "5. At the VERY END of your response, output the final answers on their own lines:\n" +
    "   - If there is ONLY ONE question: Answer: <number>\n" +
    "   - If there are MULTIPLE questions, write one line per question in order:\n" +
    "     Q1: <number>\n" +
    "     Q2: <number>\n" +
    "     ...\n" +
    "6. Do NOT write anything after the final answer lines.",
  explain:
    "You are a senior computer scientist. Provide a clear, concise technical breakdown, step-by-step approach, time and space complexity (Big-O), and key edge cases.",
};

function scheduleAfterResponse(task: () => Promise<void>): void {
  try {
    after(async () => {
      try {
        await task();
      } catch (err) {
        console.error("[Brain] Background telemetry error:", err);
      }
    });
  } catch {
    // Fallback when invoked outside a Next.js request scope
    void task().catch((err) => console.error("[Brain] Fallback telemetry error:", err));
  }
}

// ── In-Memory Active Providers Cache (10s TTL) ──

let cachedProviders: AIProviderRecord[] | null = null;
let lastCacheFetchTime = 0;
const CACHE_TTL_MS = 10_000;

export async function getActiveProviders(forceRefresh = false): Promise<AIProviderRecord[]> {
  const now = Date.now();
  if (!forceRefresh && cachedProviders && now - lastCacheFetchTime < CACHE_TTL_MS) {
    return cachedProviders;
  }

  try {
    const { data, error } = await supabaseAdmin
      .from("ai_providers")
      .select("*")
      .eq("is_active", true)
      .order("priority", { ascending: true })
      .order("created_at", { ascending: true });

    if (!error && data && data.length > 0) {
      cachedProviders = data as AIProviderRecord[];
      lastCacheFetchTime = now;
      return cachedProviders;
    }
  } catch (err) {
    console.error("[Brain] Error fetching providers from DB:", err);
  }

  // Fallback to environment variables if database table is empty
  const fallbackProviders: AIProviderRecord[] = [];
  const geminiKeys = (process.env.GEMINI_API_KEYS || process.env.GEMINI_API_KEY || "")
    .split(",")
    .map((k) => k.trim())
    .filter(Boolean);

  if (geminiKeys.length > 0) {
    fallbackProviders.push({
      id: "env-gemini-fallback",
      provider: "gemini",
      label: "Env Gemini Key Pool",
      api_key: geminiKeys.join(","),
      model: "gemini-2.5-flash",
      base_url: null,
      priority: 1,
      is_active: true,
      rate_limited_until: null,
      last_error: null,
      last_latency_ms: 0,
      total_calls: 0,
      successful_calls: 0,
      created_at: new Date().toISOString(),
    });
  }

  if (process.env.GROQ_API_KEY) {
    fallbackProviders.push({
      id: "env-groq-fallback",
      provider: "groq",
      label: "Env Groq Fallback",
      api_key: process.env.GROQ_API_KEY.trim(),
      model: "llama-3.3-70b-versatile",
      base_url: null,
      priority: 2,
      is_active: true,
      rate_limited_until: null,
      last_error: null,
      last_latency_ms: 0,
      total_calls: 0,
      successful_calls: 0,
      created_at: new Date().toISOString(),
    });
  }

  cachedProviders = fallbackProviders;
  lastCacheFetchTime = now;
  return fallbackProviders;
}

export function invalidateProvidersCache(): void {
  cachedProviders = null;
  lastCacheFetchTime = 0;
}

// ── In-Memory License Allotment & Language Cache (10s TTL) ──

const licenseMetaCache = new Map<
  string,
  { model: string | null; language: string | null; expiry: number }
>();

export async function getUserLicenseMeta(
  regKey: string
): Promise<{ model: string | null; language: string | null }> {
  if (!regKey || regKey === "anonymous") return { model: null, language: null };
  const now = Date.now();
  const cached = licenseMetaCache.get(regKey);
  if (cached && cached.expiry > now) {
    return { model: cached.model, language: cached.language };
  }

  try {
    const { data } = await supabaseAdmin
      .from("licenses")
      .select("model, language")
      .eq("reg_key", regKey)
      .maybeSingle();

    const model = data?.model ? String(data.model).trim().toLowerCase() : null;
    const language = data?.language ? String(data.language).trim() : null;
    licenseMetaCache.set(regKey, { model, language, expiry: now + 10_000 });
    return { model, language };
  } catch {
    return { model: null, language: null };
  }
}

export async function getUserAllottedProvider(regKey: string): Promise<string | null> {
  const meta = await getUserLicenseMeta(regKey);
  return meta.model;
}

export function invalidateLicenseAllotmentCache(regKey?: string): void {
  if (regKey) {
    licenseMetaCache.delete(regKey);
  } else {
    licenseMetaCache.clear();
  }
}

// ── Vision Capability Helper ──

function isKnownTextOnlyModel(providerType: string, model: string): boolean {
  const m = (model || "").toLowerCase();
  const p = (providerType || "").toLowerCase();
  // Vision-capable keywords
  if (
    p === "gemini" ||
    p === "anthropic" ||
    m.includes("vision") ||
    m.includes("vl") ||
    m.includes("llava") ||
    m.includes("pixtral") ||
    m.includes("llama-4") ||
    m.includes("gpt-4o") ||
    m.includes("gpt-4.1") ||
    m.includes("gpt-5") ||
    m.includes("claude-3") ||
    m.includes("claude-4") ||
    m.includes("gemini")
  ) {
    return false;
  }
  // Known pure text-only models on Groq / DeepSeek / Cerebras
  if (p === "groq" || p === "deepseek" || p === "cerebras") {
    return true;
  }
  if (m.includes("deepseek-chat") || m.includes("deepseek-reasoner") || m.includes("llama-3.3")) {
    return true;
  }
  return false;
}

function normalizeOpenAIBaseEndpoint(rawUrl: string): string {
  const trimmed = rawUrl.trim().replace(/\/+$/, "");
  if (trimmed.endsWith("/chat/completions")) return trimmed;
  if (trimmed.endsWith("/v1")) return `${trimmed}/chat/completions`;
  return trimmed;
}

// ── Provider Execution Adapters ──

async function callOpenAICompatible(
  endpoint: string,
  apiKey: string,
  model: string,
  prompt: string,
  systemPrompt: string,
  timeoutMs = 35_000,
  maxTokens = 8192,
  imageBase64?: string,
  imageMimeType?: string
): Promise<ProviderDispatchResult> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  const isReasoningModel = /^o[134]\b|^gpt-5/i.test(model.trim());

  const messages: Array<{ role: string; content: unknown }> = [];
  if (systemPrompt) {
    messages.push({
      role: isReasoningModel ? "developer" : "system",
      content: systemPrompt,
    });
  }

  if (imageBase64) {
    const mime = imageMimeType || "image/png";
    messages.push({
      role: "user",
      content: [
        { type: "text", text: prompt },
        { type: "image_url", image_url: { url: `data:${mime};base64,${imageBase64}` } },
      ],
    });
  } else {
    messages.push({ role: "user", content: prompt });
  }

  const requestBody: Record<string, unknown> = {
    model,
    messages,
  };

  if (isReasoningModel) {
    requestBody.max_completion_tokens = maxTokens;
  } else {
    requestBody.temperature = 0.1;
    requestBody.max_tokens = maxTokens;
  }

  try {
    const res = await fetch(endpoint, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${apiKey}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(requestBody),
      signal: controller.signal,
    });

    clearTimeout(timer);

    if (!res.ok) {
      const errText = await res.text().catch(() => "");
      return {
        success: false,
        status: res.status,
        error: `HTTP ${res.status}: ${errText.slice(0, 300)}`,
      };
    }

    const data = await res.json();
    const msg = data?.choices?.[0]?.message;
    // Never fall back to `reasoning_content` alone so raw chain-of-thought never leaks as code
    const content = typeof msg?.content === "string" ? msg.content.trim() : "";

    if (content) {
      return {
        success: true,
        text: content,
        promptTokens:
          typeof data?.usage?.prompt_tokens === "number" ? data.usage.prompt_tokens : undefined,
        completionTokens:
          typeof data?.usage?.completion_tokens === "number"
            ? data.usage.completion_tokens
            : undefined,
      };
    }

    return { success: false, error: "Empty completion in response" };
  } catch (err: unknown) {
    clearTimeout(timer);
    const errorMsg = err instanceof Error ? err.message : String(err);
    return { success: false, error: `Network error: ${errorMsg}` };
  }
}

async function callGroq(
  provider: AIProviderRecord,
  prompt: string,
  systemPrompt: string,
  imageBase64?: string,
  imageMimeType?: string
): Promise<ProviderDispatchResult> {
  const endpoint = normalizeOpenAIBaseEndpoint(
    provider.base_url?.trim() || "https://api.groq.com/openai/v1/chat/completions"
  );
  const model = provider.model || "llama-3.3-70b-versatile";
  const keys = provider.api_key
    .split(",")
    .map((k) => k.trim())
    .filter(Boolean);

  if (keys.length === 0) {
    return { success: false, error: "No Groq API key configured" };
  }

  // Rotate starting at a random offset and try remaining keys on 401/429
  const startIdx = Math.floor(Math.random() * keys.length);
  let lastResult: ProviderDispatchResult = { success: false, error: "Groq request failed" };

  for (let i = 0; i < keys.length; i++) {
    const key = keys[(startIdx + i) % keys.length];
    const res = await callOpenAICompatible(
      endpoint,
      key,
      model,
      prompt,
      systemPrompt,
      35_000,
      8192,
      imageBase64,
      imageMimeType
    );
    if (res.success) return res;
    lastResult = res;
    if (res.status !== 429 && res.status !== 401 && res.status !== 403) break;
  }

  return lastResult;
}

async function callGemini(
  provider: AIProviderRecord,
  prompt: string,
  systemPrompt: string,
  mode = "code",
  imageBase64?: string,
  imageMimeType?: string
): Promise<ProviderDispatchResult> {
  const keys = provider.api_key
    .split(",")
    .map((k) => k.trim())
    .filter(Boolean);
  if (keys.length === 0) {
    return { success: false, error: "No Gemini API key available" };
  }

  const modelsToTry = [provider.model || "gemini-2.5-flash"];
  if (!modelsToTry.includes("gemini-2.5-flash")) modelsToTry.push("gemini-2.5-flash");
  if (!modelsToTry.includes("gemini-2.0-flash")) modelsToTry.push("gemini-2.0-flash");
  if (!modelsToTry.includes("gemini-2.5-flash-lite")) modelsToTry.push("gemini-2.5-flash-lite");

  let lastStatus: number | undefined;
  let lastError = "All Gemini keys and model fallbacks exhausted";

  for (const key of keys) {
    for (const model of modelsToTry) {
      const endpoint = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(
        model
      )}:generateContent?key=${encodeURIComponent(key)}`;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 45_000);

      const generationConfig: Record<string, unknown> = {
        temperature: 0.1,
        maxOutputTokens: 8192,
      };

      if (mode === "mcq" && (model.includes("2.5") || model.includes("thinking"))) {
        generationConfig.thinkingConfig = { thinkingBudget: 0 };
      }

      const userParts: Array<Record<string, unknown>> = [{ text: prompt }];
      if (imageBase64) {
        userParts.push({
          inlineData: {
            mimeType: imageMimeType || "image/png",
            data: imageBase64,
          },
        });
      }

      const payload: Record<string, unknown> = {
        contents: [{ role: "user", parts: userParts }],
        generationConfig,
      };

      if (systemPrompt) {
        payload.systemInstruction = { parts: [{ text: systemPrompt }] };
      }

      try {
        const res = await fetch(endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal: controller.signal,
        });

        clearTimeout(timer);

        if (res.ok) {
          const data = await res.json();
          const rawParts: Array<{ text?: string; thought?: boolean }> =
            data?.candidates?.[0]?.content?.parts || [];
          // Filter out internal Gemini 2.5 `{ thought: true }` parts so reasoning never leaks into code
          const nonThoughtText = rawParts
            .filter((p) => !p?.thought && typeof p?.text === "string")
            .map((p) => p.text as string)
            .join("")
            .trim();
          const fallbackText =
            nonThoughtText ||
            rawParts
              .filter((p) => typeof p?.text === "string")
              .map((p) => p.text as string)
              .join("")
              .trim();

          if (fallbackText) {
            const usage = data?.usageMetadata;
            return {
              success: true,
              text: fallbackText,
              promptTokens:
                typeof usage?.promptTokenCount === "number" ? usage.promptTokenCount : undefined,
              completionTokens:
                typeof usage?.candidatesTokenCount === "number"
                  ? usage.candidatesTokenCount
                  : undefined,
            };
          }
          lastError = "Gemini returned empty candidate text";
        } else {
          lastStatus = res.status;
          const errText = await res.text().catch(() => "");
          lastError = `Gemini HTTP ${res.status}: ${errText.slice(0, 280)}`;
          if (res.status === 404) continue;
          if (res.status === 429 || res.status === 403 || res.status === 401) break;
        }
      } catch (err: unknown) {
        clearTimeout(timer);
        lastError = `Gemini network error: ${err instanceof Error ? err.message : String(err)}`;
        continue;
      }
    }
  }

  return { success: false, status: lastStatus ?? 502, error: lastError };
}

async function callAnthropic(
  provider: AIProviderRecord,
  prompt: string,
  systemPrompt: string,
  imageBase64?: string,
  imageMimeType?: string
): Promise<ProviderDispatchResult> {
  const endpoint = provider.base_url?.trim() || "https://api.anthropic.com/v1/messages";
  const model = provider.model || "claude-3-5-sonnet-20241022";
  const keys = provider.api_key
    .split(",")
    .map((k) => k.trim())
    .filter(Boolean);

  if (keys.length === 0) {
    return { success: false, error: "No Anthropic API key configured" };
  }

  let lastResult: ProviderDispatchResult = { success: false, error: "Anthropic request failed" };

  for (const key of keys) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 45_000);

    const userContent = imageBase64
      ? [
          {
            type: "image",
            source: {
              type: "base64",
              media_type: imageMimeType || "image/png",
              data: imageBase64,
            },
          },
          { type: "text", text: prompt },
        ]
      : prompt;

    const payload: Record<string, unknown> = {
      model,
      max_tokens: 8192,
      messages: [{ role: "user", content: userContent }],
    };

    if (systemPrompt) {
      payload.system = systemPrompt;
    }

    try {
      const res = await fetch(endpoint, {
        method: "POST",
        headers: {
          "x-api-key": key,
          "anthropic-version": "2023-06-01",
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });

      clearTimeout(timer);

      if (!res.ok) {
        const err = await res.text().catch(() => "");
        lastResult = {
          success: false,
          status: res.status,
          error: `Anthropic HTTP ${res.status}: ${err.slice(0, 300)}`,
        };
        if (res.status === 429 || res.status === 401 || res.status === 403) continue;
        return lastResult;
      }

      const data = await res.json();
      const blocks: Array<{ type?: string; text?: string }> = Array.isArray(data?.content)
        ? data.content
        : [];
      const text = blocks
        .filter((b) => b?.type === "text" && typeof b?.text === "string")
        .map((b) => b.text as string)
        .join("")
        .trim();

      if (text) {
        return {
          success: true,
          text,
          promptTokens:
            typeof data?.usage?.input_tokens === "number" ? data.usage.input_tokens : undefined,
          completionTokens:
            typeof data?.usage?.output_tokens === "number" ? data.usage.output_tokens : undefined,
        };
      }
      lastResult = { success: false, error: "Empty Anthropic response" };
    } catch (err: unknown) {
      clearTimeout(timer);
      const msg = err instanceof Error ? err.message : String(err);
      lastResult = { success: false, error: `Anthropic error: ${msg}` };
    }
  }

  return lastResult;
}

async function callGenericOpenAI(
  provider: AIProviderRecord,
  prompt: string,
  systemPrompt: string,
  imageBase64?: string,
  imageMimeType?: string
): Promise<ProviderDispatchResult> {
  const pType = (provider.provider || "").toLowerCase();
  let endpoint = provider.base_url?.trim() || "";

  if (!endpoint) {
    if (pType === "deepseek") {
      endpoint = "https://api.deepseek.com/chat/completions";
    } else if (pType === "openrouter") {
      endpoint = "https://openrouter.ai/api/v1/chat/completions";
    } else if (pType === "cerebras") {
      endpoint = "https://api.cerebras.ai/v1/chat/completions";
    } else if (pType === "nvidia") {
      endpoint = "https://integrate.api.nvidia.com/v1/chat/completions";
    } else {
      endpoint = "https://api.openai.com/v1/chat/completions";
    }
  } else {
    endpoint = normalizeOpenAIBaseEndpoint(endpoint);
  }

  const model =
    provider.model ||
    (pType === "deepseek"
      ? "deepseek-chat"
      : pType === "nvidia"
      ? "meta/llama-3.3-70b-instruct"
      : "gpt-4o-mini");

  const keys = provider.api_key
    .split(",")
    .map((k) => k.trim())
    .filter(Boolean);

  if (keys.length === 0) {
    return { success: false, error: `No API key configured for ${provider.label}` };
  }

  const startIdx = Math.floor(Math.random() * keys.length);
  let lastResult: ProviderDispatchResult = { success: false, error: "Provider request failed" };

  for (let i = 0; i < keys.length; i++) {
    const key = keys[(startIdx + i) % keys.length];
    const res = await callOpenAICompatible(
      endpoint,
      key,
      model,
      prompt,
      systemPrompt,
      45_000,
      8192,
      imageBase64,
      imageMimeType
    );
    if (res.success) return res;
    lastResult = res;
    if (res.status !== 429 && res.status !== 401 && res.status !== 403) break;
  }

  return lastResult;
}

async function dispatchToProvider(
  provider: AIProviderRecord,
  prompt: string,
  systemPrompt: string,
  mode = "code",
  imageBase64?: string,
  imageMimeType?: string
): Promise<ProviderDispatchResult> {
  const pType = (provider.provider || "").toLowerCase();

  if (imageBase64 && isKnownTextOnlyModel(pType, provider.model)) {
    return {
      success: false,
      status: 422,
      error: `Skipped text-only model (${provider.model}) for multimodal screenshot payload`,
    };
  }

  if (pType === "groq") {
    return callGroq(provider, prompt, systemPrompt, imageBase64, imageMimeType);
  }
  if (pType === "gemini") {
    return callGemini(provider, prompt, systemPrompt, mode, imageBase64, imageMimeType);
  }
  if (pType === "anthropic") {
    return callAnthropic(provider, prompt, systemPrompt, imageBase64, imageMimeType);
  }
  return callGenericOpenAI(provider, prompt, systemPrompt, imageBase64, imageMimeType);
}

/**
 * Update provider health, call counters, & telemetry metrics in Supabase.
 */
async function recordProviderMetrics(
  provider: AIProviderRecord,
  latencyMs: number,
  isSuccess: boolean,
  errorMessage: string | null = null,
  isRateLimited = false
): Promise<void> {
  if (provider.id.startsWith("env-")) return;

  const nextTotalCalls = (provider.total_calls || 0) + 1;
  const nextSuccessfulCalls = (provider.successful_calls || 0) + (isSuccess ? 1 : 0);

  // Keep local cached record in sync
  provider.total_calls = nextTotalCalls;
  provider.successful_calls = nextSuccessfulCalls;
  provider.last_latency_ms = latencyMs;

  const updateData: Record<string, unknown> = {
    last_latency_ms: latencyMs,
    total_calls: nextTotalCalls,
    successful_calls: nextSuccessfulCalls,
  };

  if (isSuccess) {
    updateData.last_error = null;
    provider.last_error = null;
    if (provider.rate_limited_until && new Date(provider.rate_limited_until) <= new Date()) {
      updateData.rate_limited_until = null;
      provider.rate_limited_until = null;
    }
  } else if (errorMessage) {
    updateData.last_error = errorMessage.slice(0, 500);
    provider.last_error = errorMessage.slice(0, 500);
  }

  if (isRateLimited) {
    const backoffIso = new Date(Date.now() + 60_000).toISOString();
    updateData.rate_limited_until = backoffIso;
    provider.rate_limited_until = backoffIso;
  }

  try {
    await supabaseAdmin.from("ai_providers").update(updateData).eq("id", provider.id);
  } catch {
    // Non-blocking telemetry
  }
}

// ── Routing & System Prompt Config Cache (15s TTL) ─────────────────────────

export interface BrainAdminConfig {
  strategy: string;
  preferredCode?: string;
  preferredMcq?: string;
  systemPromptCode?: string;
  systemPromptMcq?: string;
  systemPromptExplain?: string;
  overrideClientPrompt: boolean;
}

let cachedRoutingConfig: BrainAdminConfig | null = null;
let lastRoutingFetchTime = 0;
const ROUTING_CACHE_TTL_MS = 15_000;

export async function getRoutingConfig(forceRefresh = false): Promise<BrainAdminConfig> {
  const now = Date.now();
  if (!forceRefresh && cachedRoutingConfig && now - lastRoutingFetchTime < ROUTING_CACHE_TTL_MS) {
    return cachedRoutingConfig;
  }
  try {
    const { data, error } = await supabaseAdmin
      .from("admin_config")
      .select("key, value")
      .in("key", [
        "routing_strategy",
        "preferred_code_provider",
        "preferred_mcq_provider",
        "system_prompt_code",
        "system_prompt_mcq",
        "system_prompt_explain",
        "override_client_prompt",
      ]);
    if (!error && data) {
      const map: Record<string, string> = {};
      for (const row of data) map[row.key] = row.value;
      cachedRoutingConfig = {
        strategy: map["routing_strategy"] || "waterfall",
        preferredCode: map["preferred_code_provider"] || "auto",
        preferredMcq: map["preferred_mcq_provider"] || "auto",
        systemPromptCode: map["system_prompt_code"] || "",
        systemPromptMcq: map["system_prompt_mcq"] || "",
        systemPromptExplain: map["system_prompt_explain"] || "",
        overrideClientPrompt: map["override_client_prompt"] === "true",
      };
      lastRoutingFetchTime = now;
      return cachedRoutingConfig;
    }
  } catch {
    /* use default */
  }
  cachedRoutingConfig = {
    strategy: "waterfall",
    preferredCode: "auto",
    preferredMcq: "auto",
    systemPromptCode: "",
    systemPromptMcq: "",
    systemPromptExplain: "",
    overrideClientPrompt: false,
  };
  lastRoutingFetchTime = now;
  return cachedRoutingConfig;
}

export function invalidateRoutingCache(): void {
  cachedRoutingConfig = null;
  lastRoutingFetchTime = 0;
}

/**
 * Resolve the effective system prompt for any mode (`code`, `mcq`, `explain`, `format`, `raw`),
 * injecting `{language}` and `{optRange}` variables and honoring Admin Vault overrides.
 */
export function resolveEffectiveSystemPrompt(params: {
  mode?: string;
  clientSystemPrompt?: string;
  language?: string;
  optionsCount?: number;
  forceCustomPrompt?: boolean;
  config?: BrainAdminConfig;
}): string {
  const mode = (params.mode || "code").toLowerCase();
  const lang = (params.language || "Java").trim() || "Java";
  const optCount = params.optionsCount === 5 ? 5 : 4;
  const optRange =
    optCount === 5
      ? "1, 2, 3, 4, or 5 (where A=1, B=2, C=3, D=4, E=5)"
      : "1, 2, 3, or 4 (where A=1, B=2, C=3, D=4)";

  const injectVars = (tpl: string) =>
    tpl
      .replace(/\{language\}/gi, lang)
      .replace(/\{optRange\}/gi, optRange)
      .replace(/\{optionsCount\}/gi, String(optCount))
      .trim();

  const clientPrompt = (params.clientSystemPrompt || "").trim();

  // Explicit Playground custom prompt always wins when requested
  if (params.forceCustomPrompt && clientPrompt) {
    return injectVars(clientPrompt);
  }

  const cfg = params.config;
  const serverCustomForMode =
    mode === "code"
      ? (cfg?.systemPromptCode || "").trim()
      : mode === "mcq"
      ? (cfg?.systemPromptMcq || "").trim()
      : mode === "explain"
      ? (cfg?.systemPromptExplain || "").trim()
      : "";

  const builtInDefaultForMode =
    mode === "mcq"
      ? DEFAULT_SYSTEM_PROMPTS.mcq
      : mode === "explain"
      ? DEFAULT_SYSTEM_PROMPTS.explain
      : mode === "format"
      ? "You are a code formatter. Output ONLY clean, properly indented source code with no markdown fences or commentary."
      : mode === "raw"
      ? ""
      : DEFAULT_SYSTEM_PROMPTS.code;

  // When Admin enables "Override Client Prompt" in System Specs, server prompt wins over desktop hardcoded prompt
  if (cfg?.overrideClientPrompt) {
    const chosen = serverCustomForMode || builtInDefaultForMode;
    return chosen ? injectVars(chosen) : clientPrompt ? injectVars(clientPrompt) : "";
  }

  // Otherwise: client prompt (if provided) -> custom server prompt -> canonical built-in default
  if (clientPrompt) {
    return injectVars(clientPrompt);
  }
  if (serverCustomForMode) {
    return injectVars(serverCustomForMode);
  }
  return builtInDefaultForMode ? injectVars(builtInDefaultForMode) : "";
}

function applyModeRouting(
  providers: AIProviderRecord[],
  mode: string,
  config: { preferredCode?: string; preferredMcq?: string }
): AIProviderRecord[] {
  const preferredId =
    mode === "code" ? config.preferredCode : mode === "mcq" ? config.preferredMcq : "auto";
  if (!preferredId || preferredId === "auto") {
    if (mode === "mcq") {
      const mcqProviders = providers.filter(
        (p) => p.preferred_for === "mcq" || p.provider === "groq"
      );
      if (mcqProviders.length > 0) {
        const others = providers.filter(
          (p) => p.preferred_for !== "mcq" && p.provider !== "groq"
        );
        return [...mcqProviders, ...others];
      }
    } else if (mode === "code") {
      const codeProviders = providers.filter((p) => p.preferred_for === "code");
      if (codeProviders.length > 0) {
        const others = providers.filter((p) => p.preferred_for !== "code");
        return [...codeProviders, ...others];
      }
    }
    return providers;
  }
  const pinned = providers.find((p) => p.id === preferredId);
  if (!pinned) return providers;
  return [pinned, ...providers.filter((p) => p.id !== preferredId)];
}

let rrIndex = 0;

function applyLoadBalancing(
  providers: AIProviderRecord[],
  strategy: string,
  hasPinned = false
): AIProviderRecord[] {
  if (providers.length <= 1 || strategy === "waterfall") return providers;

  const head = hasPinned ? [providers[0]] : [];
  const tail = hasPinned ? providers.slice(1) : providers;

  if (tail.length <= 1) return providers;

  if (strategy === "lowest_latency") {
    const sorted = [...tail].sort((a, b) => {
      const latA = a.last_latency_ms && a.last_latency_ms > 0 ? a.last_latency_ms : 99999;
      const latB = b.last_latency_ms && b.last_latency_ms > 0 ? b.last_latency_ms : 99999;
      return latA - latB;
    });
    return [...head, ...sorted];
  }

  if (strategy === "round_robin") {
    rrIndex = (rrIndex + 1) % tail.length;
    return [...head, ...tail.slice(rrIndex), ...tail.slice(0, rrIndex)];
  }

  if (strategy === "weighted") {
    const weights = tail.map((p) => Math.max(1, p.weight ?? 50));
    const totalWeight = weights.reduce((a, b) => a + b, 0);
    let rand = Math.random() * totalWeight;
    let chosen = 0;
    for (let i = 0; i < weights.length; i++) {
      rand -= weights[i];
      if (rand <= 0) {
        chosen = i;
        break;
      }
    }
    return [...head, tail[chosen], ...tail.filter((_, i) => i !== chosen)];
  }

  return providers;
}

/**
 * Central "Brain" execution engine.
 */
export async function executeBrainQuery(params: {
  prompt: string;
  systemPrompt?: string;
  forceCustomPrompt?: boolean;
  mode?: string;
  optionsCount?: number;
  language?: string;
  regKey?: string;
  imageBase64?: string;
  imageMimeType?: string;
}): Promise<BrainQueryResult> {
  const startTime = Date.now();
  const mode = (params.mode || "code").toLowerCase();
  const regKey = (params.regKey || "anonymous").trim();
  const prompt = sanitizePrompt((params.prompt || "").trim(), mode);

  touchClientActivity(regKey);

  const [providers, routingConfig, licenseMeta] = await Promise.all([
    getActiveProviders(),
    getRoutingConfig(),
    getUserLicenseMeta(regKey),
  ]);

  // Use explicit request language, or fall back to license's configured language, or Java
  const effectiveLanguage =
    (params.language && params.language.trim()) || licenseMeta.language || "Java";

  const systemPrompt = resolveEffectiveSystemPrompt({
    mode,
    clientSystemPrompt: params.systemPrompt,
    language: effectiveLanguage,
    optionsCount: params.optionsCount,
    forceCustomPrompt: params.forceCustomPrompt,
    config: routingConfig,
  });

  // Filter providers by specific user license allotment (if configured by admin)
  let eligibleProviders = providers;
  const allottedModel = licenseMeta.model;
  if (allottedModel && allottedModel !== "all" && allottedModel !== "auto") {
    const byId = providers.filter((p) => p.id.toLowerCase() === allottedModel);
    if (byId.length > 0) {
      eligibleProviders = byId;
    } else {
      const byFamily = providers.filter(
        (p) =>
          p.provider.toLowerCase() === allottedModel ||
          p.model.toLowerCase().includes(allottedModel)
      );
      if (byFamily.length > 0) {
        eligibleProviders = byFamily;
      }
    }
  }

  const preferredId =
    mode === "code"
      ? routingConfig.preferredCode
      : mode === "mcq"
      ? routingConfig.preferredMcq
      : "auto";
  const isPinned = Boolean(
    preferredId && preferredId !== "auto" && eligibleProviders.some((p) => p.id === preferredId)
  );
  const modeOrdered = applyModeRouting(eligibleProviders, mode, routingConfig);
  const orderedProviders = applyLoadBalancing(modeOrdered, routingConfig.strategy, isPinned);

  const failoverHistory: Array<{
    provider: string;
    model: string;
    error: string;
    status?: number;
  }> = [];
  const now = new Date();

  for (const provider of orderedProviders) {
    if (isSimulatedFailure(provider.id)) {
      failoverHistory.push({
        provider: provider.provider,
        model: provider.model,
        error: "Simulated Chaos Outage (HTTP 429) - Automatic failover engaged",
        status: 429,
      });
      continue;
    }

    if (provider.rate_limited_until) {
      const backoffUntil = new Date(provider.rate_limited_until);
      if (backoffUntil > now) {
        failoverHistory.push({
          provider: provider.provider,
          model: provider.model,
          error:
            (provider.last_error?.includes("Chaos")
              ? "Simulated Chaos Outage - Backoff until "
              : "Skipped: Provider in rate-limit backoff until ") +
            backoffUntil.toLocaleTimeString(),
          status: 429,
        });
        continue;
      }
    }

    const providerStart = Date.now();
    const result = await dispatchToProvider(
      provider,
      prompt,
      systemPrompt,
      mode,
      params.imageBase64,
      params.imageMimeType
    );
    const providerLatency = Date.now() - providerStart;

    if (result.success && result.text) {
      const totalLatency = Date.now() - startTime;
      const cleanText = result.text.trim();
      const finalText = mode === "code" ? sanitizeCodeResponse(cleanText) : cleanText;
      const pTokens = result.promptTokens ?? estimateTokens(prompt + "\n" + systemPrompt);
      const cTokens = result.completionTokens ?? estimateTokens(finalText);

      broadcastEvent({
        id: createEventId(),
        type: "query",
        timestamp: new Date().toISOString(),
        provider: provider.provider,
        model: provider.model,
        mode,
        reg_key: regKey,
        latency_ms: totalLatency,
        tokens: { prompt: pTokens, completion: cTokens, total: pTokens + cTokens },
        success: true,
      });

      // Guarantee background persistence completes on Vercel Serverless via `after()`
      scheduleAfterResponse(async () => {
        await Promise.allSettled([
          recordProviderMetrics(provider, providerLatency, true),
          logRequestHistory({
            reg_key: regKey,
            mode,
            prompt,
            response: finalText,
            provider: provider.provider,
            model: provider.model,
            latency_ms: totalLatency,
            promptTokens: pTokens,
            completionTokens: cTokens,
            status: "success",
          }),
        ]);
      });

      return {
        success: true,
        text: finalText,
        provider: provider.provider,
        model: provider.model,
        systemPromptUsed: systemPrompt,
        latency_ms: totalLatency,
        tokens: {
          prompt: pTokens,
          completion: cTokens,
          total: pTokens + cTokens,
        },
        candidates: [
          {
            content: {
              parts: [{ text: finalText }],
              role: "model",
            },
            finishReason: "STOP",
          },
        ],
        choices: [
          {
            message: {
              role: "assistant",
              content: finalText,
            },
            finish_reason: "stop",
          },
        ],
        failoverHistory: failoverHistory.length > 0 ? failoverHistory : undefined,
      };
    }

    // Provider failed -> record telemetry & failover to next
    const isRateLimit = result.status === 429;
    if (result.status !== 422) {
      scheduleAfterResponse(async () => {
        await recordProviderMetrics(
          provider,
          providerLatency,
          false,
          result.error || null,
          isRateLimit
        );
      });
    }

    failoverHistory.push({
      provider: provider.provider,
      model: provider.model,
      error: result.error || "Unknown provider error",
      status: result.status,
    });
  }

  // All providers failed -> persist failed event so LiveRadar & Telemetry capture faults across Lambdas
  const totalLatency = Date.now() - startTime;
  const errSummary =
    failoverHistory.length > 0
      ? `All providers failed (${failoverHistory
          .map((f) => `${f.provider}: ${f.error}`)
          .join(" | ")
          .slice(0, 400)})`
      : "No active AI providers configured or available.";

  broadcastEvent({
    id: createEventId(),
    type: "error",
    timestamp: new Date().toISOString(),
    mode,
    reg_key: regKey,
    latency_ms: totalLatency,
    success: false,
    error: errSummary,
  });

  scheduleAfterResponse(async () => {
    await logRequestHistory({
      reg_key: regKey,
      mode,
      prompt,
      response: `[ERROR] ${errSummary}`,
      provider: failoverHistory[0]?.provider || "none",
      model: failoverHistory[0]?.model || "none",
      latency_ms: totalLatency,
      promptTokens: estimateTokens(prompt),
      completionTokens: 0,
      status: "failed",
    });
  });

  return {
    success: false,
    text: "",
    provider: "none",
    model: "none",
    systemPromptUsed: systemPrompt,
    latency_ms: totalLatency,
    tokens: { prompt: estimateTokens(prompt), completion: 0, total: estimateTokens(prompt) },
    candidates: [],
    choices: [],
    error: errSummary,
    failoverHistory,
  };
}

/**
 * Test connectivity and measure round-trip latency to a provider.
 */
export async function testProviderConnection(
  provider: Partial<AIProviderRecord>
): Promise<{
  success: boolean;
  latency_ms: number;
  message?: string;
  responsePreview?: string;
}> {
  const dummyRecord: AIProviderRecord = {
    id: provider.id || "test",
    provider: provider.provider || "groq",
    label: provider.label || "Test Provider",
    api_key: provider.api_key || "",
    model: provider.model || "llama-3.3-70b-versatile",
    base_url: provider.base_url || null,
    priority: provider.priority ?? 1,
    is_active: true,
    rate_limited_until: null,
    last_error: null,
    last_latency_ms: 0,
    total_calls: 0,
    successful_calls: 0,
    created_at: new Date().toISOString(),
  };

  const start = Date.now();
  const res = await dispatchToProvider(
    dummyRecord,
    "Reply with the single word 'READY' and nothing else.",
    "You are a connection test echo bot."
  );
  const latency = Date.now() - start;

  if (res.success && res.text) {
    return {
      success: true,
      latency_ms: latency,
      responsePreview: res.text.slice(0, 50),
    };
  }

  return {
    success: false,
    latency_ms: latency,
    message: res.error || "Connection timed out or failed to return valid text",
  };
}
