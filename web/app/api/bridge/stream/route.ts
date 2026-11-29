import { NextRequest, NextResponse } from "next/server";
import {
  getActiveProviders,
  AIProviderRecord,
  getUserLicenseMeta,
  getRoutingConfig,
  resolveEffectiveSystemPrompt,
  executeBrainQuery,
} from "@/lib/brain";
import { sanitizePrompt } from "@/lib/sanitize";
import { validateLicenseKey } from "@/lib/license-validator";

export const runtime = "nodejs";
export const maxDuration = 60;

/**
 * Universal Streaming Gateway
 * Resolves the effective mode-specific systemPrompt and streams SSE tokens from active Brain providers.
 */
export async function POST(req: NextRequest) {
  const appSecret = req.headers.get("x-app-secret");
  const expectedSecret = process.env.APP_SECRET || "lockapp-secret-2026";
  if (!appSecret || appSecret !== expectedSecret) {
    return new NextResponse("Unauthorized", { status: 401 });
  }

  let body: {
    prompt?: string;
    question?: string;
    systemPrompt?: string;
    language?: string;
    optionsCount?: number;
    model?: string;
    regKey?: string;
    reg_key?: string;
    mode?: string;
  };
  try {
    body = await req.json();
  } catch {
    return new NextResponse("Invalid JSON", { status: 400 });
  }

  const regKey = (
    body.regKey ||
    body.reg_key ||
    req.headers.get("x-reg-key") ||
    "anonymous"
  ).trim();

  const licenseError = await validateLicenseKey(regKey);
  if (licenseError) {
    return NextResponse.json(
      {
        success: false,
        error: `License validation failed: ${licenseError}`,
        killswitch: true,
      },
      { status: 403 }
    );
  }

  const mode = (body.mode || "code").toLowerCase();
  const userPrompt = sanitizePrompt((body.prompt || body.question || "").trim(), mode);
  if (!userPrompt) {
    return new NextResponse("Prompt is required", { status: 400 });
  }

  const [allProviders, routingConfig, licenseMeta] = await Promise.all([
    getActiveProviders(),
    getRoutingConfig(),
    getUserLicenseMeta(regKey),
  ]);

  const effectiveLanguage =
    (body.language && body.language.trim()) || licenseMeta.language || "Java";

  const systemPrompt = resolveEffectiveSystemPrompt({
    mode,
    clientSystemPrompt: body.systemPrompt,
    language: effectiveLanguage,
    optionsCount: body.optionsCount,
    config: routingConfig,
  });

  let providers = allProviders;
  const allottedModel = licenseMeta.model;
  if (allottedModel && allottedModel !== "all" && allottedModel !== "auto") {
    const byId = providers.filter((p) => p.id.toLowerCase() === allottedModel);
    if (byId.length > 0) {
      providers = byId;
    } else {
      const byFamily = providers.filter(
        (p) =>
          p.provider.toLowerCase() === allottedModel ||
          p.model.toLowerCase().includes(allottedModel)
      );
      if (byFamily.length > 0) {
        providers = byFamily;
      }
    }
  }

  if (providers.length === 0) {
    return new NextResponse("No active AI providers configured in Brain", { status: 503 });
  }

  const now = new Date();
  for (const p of providers) {
    if (p.rate_limited_until && new Date(p.rate_limited_until) > now) continue;
    try {
      const streamRes = await openProviderStream(p, userPrompt, systemPrompt, body.model);
      if (streamRes && streamRes.body) {
        return new NextResponse(streamRes.body as ReadableStream, {
          headers: {
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache, no-transform",
            Connection: "keep-alive",
            "X-Provider": p.provider,
            "X-Model": p.model,
          },
        });
      }
    } catch {
      // Continue to next provider in cascade
    }
  }

  // Ultimate Fallback: Synthesize SSE Stream via Brain Execution Engine
  try {
    const brainRes = await executeBrainQuery({
      prompt: userPrompt,
      systemPrompt,
      mode,
      language: effectiveLanguage,
      optionsCount: body.optionsCount,
      regKey,
    });

    if (brainRes.success && brainRes.text) {
      const ssePayload = JSON.stringify({
        candidates: [
          {
            content: { parts: [{ text: brainRes.text }], role: "model" },
            finishReason: "STOP",
            index: 0,
          },
        ],
        modelVersion: brainRes.model,
      });

      const sseChunk = `data: ${ssePayload}\n\n`;
      return new NextResponse(sseChunk, {
        headers: {
          "Content-Type": "text/event-stream",
          "Cache-Control": "no-cache, no-transform",
          Connection: "keep-alive",
          "X-Provider": brainRes.provider,
          "X-Model": brainRes.model,
        },
      });
    }
  } catch {
    // fall through
  }

  return new NextResponse("All streaming providers failed or were unavailable", { status: 502 });
}

async function openProviderStream(
  provider: AIProviderRecord,
  prompt: string,
  systemPrompt: string,
  modelOverride?: string
): Promise<Response | null> {
  const model = modelOverride || provider.model;
  const pType = (provider.provider || "").toLowerCase();
  const keys = provider.api_key
    .split(",")
    .map((k) => k.trim())
    .filter(Boolean);
  if (keys.length === 0) return null;

  if (pType === "gemini") {
    for (const key of keys) {
      try {
        const url = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(
          model
        )}:streamGenerateContent?alt=sse&key=${encodeURIComponent(key)}`;

        const res = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            contents: [{ role: "user", parts: [{ text: prompt }] }],
            generationConfig: { temperature: 0.1, maxOutputTokens: 8192 },
            ...(systemPrompt ? { systemInstruction: { parts: [{ text: systemPrompt }] } } : {}),
          }),
        });

        if (res.ok && res.body) return res;
      } catch {
        // try next key
      }
    }
    return null;
  }

  if (pType === "anthropic") {
    const endpoint = provider.base_url?.trim() || "https://api.anthropic.com/v1/messages";
    for (const key of keys) {
      try {
        const res = await fetch(endpoint, {
          method: "POST",
          headers: {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            model,
            max_tokens: 8192,
            stream: true,
            ...(systemPrompt ? { system: systemPrompt } : {}),
            messages: [{ role: "user", content: prompt }],
          }),
        });
        if (res.ok && res.body) return res;
      } catch {
        // try next key
      }
    }
    return null;
  }

  let endpoint = provider.base_url?.trim() || "";
  if (!endpoint) {
    if (pType === "groq") endpoint = "https://api.groq.com/openai/v1/chat/completions";
    else if (pType === "deepseek") endpoint = "https://api.deepseek.com/chat/completions";
    else if (pType === "openrouter") endpoint = "https://openrouter.ai/api/v1/chat/completions";
    else if (pType === "cerebras") endpoint = "https://api.cerebras.ai/v1/chat/completions";
    else if (pType === "nvidia") endpoint = "https://integrate.api.nvidia.com/v1/chat/completions";
    else endpoint = "https://api.openai.com/v1/chat/completions";
  } else if (endpoint.replace(/\/+$/, "").endsWith("/v1")) {
    endpoint = `${endpoint.replace(/\/+$/, "")}/chat/completions`;
  }

  const messages: Array<{ role: string; content: string }> = [];
  if (systemPrompt) messages.push({ role: "system", content: systemPrompt });
  messages.push({ role: "user", content: prompt });

  for (const key of keys) {
    try {
      const res = await fetch(endpoint, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${key}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          model,
          messages,
          stream: true,
          temperature: 0.1,
          max_tokens: 8192,
        }),
      });

      if (res.ok && res.body) return res;
    } catch {
      // try next key
    }
  }

  return null;
}
