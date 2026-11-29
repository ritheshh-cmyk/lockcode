import { NextRequest, NextResponse } from "next/server";
import { executeBrainQuery } from "@/lib/brain";
import { sanitizePrompt } from "@/lib/sanitize";
import { validateLicenseKey } from "@/lib/license-validator";

export const runtime = "nodejs";
export const maxDuration = 60;

/**
 * High-Speed Multiple-Choice Examination Solver
 */
export async function POST(req: NextRequest) {
  const startTime = Date.now();

  const appSecret = req.headers.get("x-app-secret");
  const expectedSecret = process.env.APP_SECRET || "lockapp-secret-2026";
  if (!appSecret || appSecret !== expectedSecret) {
    return NextResponse.json({ success: false, error: "Unauthorized" }, { status: 401 });
  }

  let body: {
    question?: string;
    options?: string[];
    prompt?: string;
    systemPrompt?: string;
    regKey?: string;
    reg_key?: string;
    optionsCount?: number;
    options_count?: number;
    imageBase64?: string;
    imageMimeType?: string;
  };
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ success: false, error: "Invalid JSON payload" }, { status: 400 });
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
        latency_ms: Date.now() - startTime,
      },
      { status: 403 }
    );
  }

  const rawQuestion = (body.question || body.prompt || "").trim();
  const questionText = sanitizePrompt(rawQuestion, "mcq");
  const optionsCount = body.optionsCount || body.options_count || (body.options?.length || 4);

  if (!questionText && !body.imageBase64) {
    return NextResponse.json(
      { success: false, error: "Question text or imageBase64 is required" },
      { status: 400 }
    );
  }

  let formattedPrompt =
    questionText ||
    "Read the multiple-choice question and options from the attached screenshot.";
  if (body.options && Array.isArray(body.options) && body.options.length > 0) {
    formattedPrompt +=
      "\n\nOptions:\n" +
      body.options.map((opt, i) => `${String.fromCharCode(65 + i)}) ${opt}`).join("\n");
  }

  const defaultJsonInstruction =
    "You are an expert examination solver. Determine the correct option for the multiple-choice question. " +
    "Return your response in STRICT valid JSON format with keys: " +
    '"option" (string, e.g. "A", "B", "C", "D", or "E"), ' +
    '"confidence" (number between 0 and 100), ' +
    '"explanation" (string, 1-2 concise sentences explaining why this option is correct). ' +
    "Do not wrap in markdown fences or add commentary outside the JSON.";

  const brainResult = await executeBrainQuery({
    prompt: formattedPrompt,
    systemPrompt: (body.systemPrompt || "").trim() || defaultJsonInstruction,
    mode: "mcq",
    optionsCount,
    regKey,
    imageBase64: body.imageBase64,
    imageMimeType: body.imageMimeType,
  });

  if (!brainResult.success) {
    return NextResponse.json(
      {
        success: false,
        error: brainResult.error || "MCQ resolution failed across Brain providers",
        latency_ms: Date.now() - startTime,
      },
      { status: 502 }
    );
  }

  const rawText = (brainResult.text || "").trim();
  let parsed: { option?: string; confidence?: number; explanation?: string } = {};

  try {
    const cleaned = rawText
      .replace(/^```json\s*/i, "")
      .replace(/^```\s*/i, "")
      .replace(/```$/i, "")
      .trim();
    parsed = JSON.parse(cleaned);
  } catch {
    const ansMatch =
      rawText.match(/Answer\s*:\s*([1-5A-E])/i) ||
      rawText.match(/\b([A-E])\b/);
    const tok = ansMatch ? ansMatch[1].toUpperCase() : "A";
    const digitToLetter: Record<string, string> = {
      "1": "A",
      "2": "B",
      "3": "C",
      "4": "D",
      "5": "E",
    };
    parsed = {
      option: digitToLetter[tok] || tok,
      confidence: 85,
      explanation: rawText.slice(0, 300),
    };
  }

  return NextResponse.json({
    success: true,
    option: parsed.option || "A",
    confidence: parsed.confidence ?? 90,
    explanation: parsed.explanation || rawText,
    raw_text: rawText,
    provider: brainResult.provider,
    model: brainResult.model,
    latency_ms: brainResult.latency_ms,
  });
}
