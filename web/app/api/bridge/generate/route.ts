import { NextRequest, NextResponse } from "next/server";
import { executeBrainQuery, getActiveProviders, getRoutingConfig } from "@/lib/brain";
import { validateLicenseKey } from "@/lib/license-validator";

export const runtime = "nodejs";
export const maxDuration = 60;

interface GeminiPart {
  text?: string;
  inlineData?: { mimeType?: string; data?: string };
}

interface UniversalRequestBody {
  regKey?: string;
  reg_key?: string;
  mode?: "code" | "mcq" | "explain" | "format" | "raw" | string;
  optionsCount?: number;
  options_count?: number;
  prompt?: string;
  question?: string;
  systemPrompt?: string;
  forceCustomPrompt?: boolean;
  language?: string;
  model?: string;
  imageBase64?: string;
  imageMimeType?: string;
  // Backward compatibility with raw Gemini JSON
  contents?: Array<{ role?: string; parts?: GeminiPart[] }>;
  systemInstruction?: { parts?: Array<{ text?: string }> };
}

function extractFromGeminiContents(
  contents?: Array<{ role?: string; parts?: GeminiPart[] }>
): { text: string; imageBase64?: string; imageMimeType?: string } {
  if (!contents || !Array.isArray(contents)) return { text: "" };
  const texts: string[] = [];
  let imageBase64: string | undefined;
  let imageMimeType: string | undefined;

  for (const c of contents) {
    if (c?.parts && Array.isArray(c.parts)) {
      for (const p of c.parts) {
        if (p?.text) texts.push(p.text);
        if (!imageBase64 && p?.inlineData?.data) {
          imageBase64 = p.inlineData.data;
          imageMimeType = p.inlineData.mimeType || "image/png";
        }
      }
    }
  }
  return { text: texts.join("\n").trim(), imageBase64, imageMimeType };
}

function extractSystemPromptFromInstruction(instruction?: {
  parts?: Array<{ text?: string }>;
}): string {
  if (!instruction?.parts || !Array.isArray(instruction.parts)) return "";
  return instruction.parts
    .map((p) => p.text || "")
    .join("\n")
    .trim();
}

/**
 * Diagnostic & Health Check GET Handler
 */
export async function GET() {
  const [activeProviders, routingConfig] = await Promise.all([
    getActiveProviders(),
    getRoutingConfig(),
  ]);
  const hasSecret = Boolean(process.env.APP_SECRET);

  return NextResponse.json({
    status: "healthy",
    service: "titan-ai-brain",
    version: "3.2.0",
    runtime: "nodejs",
    configured: {
      app_secret: hasSecret,
      routing_strategy: routingConfig.strategy,
      override_client_prompt: routingConfig.overrideClientPrompt,
      active_providers_count: activeProviders.length,
      providers: activeProviders.map((p) => ({
        provider: p.provider,
        label: p.label,
        model: p.model,
        priority: p.priority,
        last_latency_ms: p.last_latency_ms,
        total_calls: p.total_calls,
        successful_calls: p.successful_calls,
      })),
    },
    supported_modes: ["code", "mcq", "explain", "format", "raw"],
    endpoints: [
      "/api/bridge/generate",
      "/api/bridge/mcq",
      "/api/bridge/format",
      "/api/bridge/stream",
      "/api/bridge/health",
      "/api/admin/providers",
      "/api/admin/stream",
    ],
    timestamp: new Date().toISOString(),
  });
}

/**
 * Universal AI Completion Bridge POST Handler
 * Connects TITAN desktop client (text + multimodal screenshot fallback) to the centralized Brain.
 */
export async function POST(req: NextRequest) {
  const appSecret = req.headers.get("x-app-secret");
  const expectedSecret = process.env.APP_SECRET || "lockapp-secret-2026";

  if (!appSecret || appSecret !== expectedSecret) {
    return NextResponse.json(
      { success: false, error: "Unauthorized: Invalid or missing x-app-secret header" },
      { status: 401 }
    );
  }

  let body: UniversalRequestBody;
  try {
    body = await req.json();
  } catch {
    return NextResponse.json(
      { success: false, error: "Invalid JSON payload" },
      { status: 400 }
    );
  }

  let userPrompt = (body.prompt || body.question || "").trim();
  let systemPrompt = (body.systemPrompt || "").trim();
  let imageBase64 = (body.imageBase64 || "").trim() || undefined;
  let imageMimeType = (body.imageMimeType || "").trim() || undefined;

  if (body.contents) {
    const parsed = extractFromGeminiContents(body.contents);
    if (!userPrompt && parsed.text) userPrompt = parsed.text;
    if (!imageBase64 && parsed.imageBase64) {
      imageBase64 = parsed.imageBase64;
      imageMimeType = parsed.imageMimeType;
    }
  }
  if (!systemPrompt && body.systemInstruction) {
    systemPrompt = extractSystemPromptFromInstruction(body.systemInstruction);
  }

  const mode = (body.mode || "code").toLowerCase();

  if (!userPrompt && imageBase64) {
    userPrompt =
      mode === "mcq"
        ? "Read EVERY multiple-choice question and its options from the attached screenshot and solve them all in order."
        : "Read the coding problem from the attached screenshot and output ONLY the solution code.";
  }

  if (!userPrompt) {
    return NextResponse.json(
      { success: false, error: "Missing required prompt, contents, or imageBase64" },
      { status: 400 }
    );
  }

  const language = body.language || "";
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

  const optionsCount =
    body.optionsCount ||
    body.options_count ||
    (userPrompt.toLowerCase().includes("option 5") ||
    userPrompt.toLowerCase().includes("e)")
      ? 5
      : 4);

  const brainResult = await executeBrainQuery({
    prompt: userPrompt,
    systemPrompt,
    forceCustomPrompt: Boolean(body.forceCustomPrompt),
    mode,
    optionsCount,
    language,
    regKey,
    imageBase64,
    imageMimeType,
  });

  if (!brainResult.success) {
    return NextResponse.json(
      {
        success: false,
        error:
          brainResult.error ||
          "Execution failed across all AI providers in the Brain cascade",
        failoverHistory: brainResult.failoverHistory,
        latency_ms: brainResult.latency_ms,
      },
      { status: 502 }
    );
  }

  return NextResponse.json(
    {
      success: true,
      text: brainResult.text,
      provider: brainResult.provider,
      model: brainResult.model,
      mode,
      systemPromptUsed: brainResult.systemPromptUsed,
      latency_ms: brainResult.latency_ms,
      tokens: brainResult.tokens,
      candidates: brainResult.candidates,
      choices: brainResult.choices,
      failoverHistory: brainResult.failoverHistory,
    },
    {
      headers: { "Cache-Control": "no-store, max-age=0" },
    }
  );
}
