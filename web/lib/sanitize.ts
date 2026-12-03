/**
 * Mode-aware prompt and response sanitizer.
 * - Preserves full indentation and duplicate structural tokens (braces, sample I/O) in code mode.
 * - Strips zero-width watermarks and accessibility UI chrome noise.
 * - Cleans reasoning tags (<think>...</think>) and markdown fences (including c++, c#) from code output.
 */

const ZERO_WIDTH_CHARS = /[\u200B\u200C\u200D\uFEFF\u2060]/g;

const UI_CHROME_NOISE = new Set([
  "system",
  "ime",
  "minimize",
  "maximize",
  "restore",
  "close",
  "application",
  "context help",
  "vertical",
  "horizontal",
  "line up",
  "line down",
  "page up",
  "page down",
  "column left",
  "column right",
  "position",
  "page left",
  "page right",
  "non client input sink window",
  "system menu bar",
  "system title bar",
]);

/**
 * Strip zero-width chars and UI accessibility noise from user prompt (inbound).
 * Mode-aware: preserves indentation and repeated structural lines for coding problems.
 */
export function sanitizePrompt(prompt: string, mode = "code"): string {
  if (!prompt) return "";
  const normalizedMode = (mode || "code").toLowerCase();
  const isCodeLike =
    normalizedMode === "code" ||
    normalizedMode === "explain" ||
    normalizedMode === "format" ||
    normalizedMode === "raw";

  const text = prompt
    .replace(ZERO_WIDTH_CHARS, "")
    .replace(/\r\n/g, "\n")
    .replace(/\r/g, "\n");

  const rawLines = text.split("\n");
  const cleaned: string[] = [];

  for (const rawLine of rawLines) {
    const trimmed = rawLine.trim();

    if (!trimmed) {
      // Preserve single blank lines in code mode for readability, collapse multiples
      if (isCodeLike && cleaned.length > 0 && cleaned[cleaned.length - 1] !== "") {
        cleaned.push("");
      }
      continue;
    }

    const lower = trimmed.toLowerCase();

    // Filter window chrome titles like '*... - Notepad' or '... - Google Chrome'
    if (/ - (notepad|google chrome|microsoft edge|brave|visual studio code|mozilla firefox)$/i.test(lower)) {
      continue;
    }

    // Filter standalone accessibility chrome labels
    if (UI_CHROME_NOISE.has(lower)) {
      continue;
    }

    // Filter cryptic XAML automation tokens
    if (/^AQ\.[A-Za-z0-9_-]+[.,]?$/.test(trimmed)) {
      continue;
    }

    const lineToKeep = isCodeLike ? rawLine.trimEnd() : trimmed;

    // In MCQ mode, collapse consecutive identical lines; in code mode, never strip valid repeated braces/statements
    if (!isCodeLike && cleaned.length > 0 && cleaned[cleaned.length - 1] === lineToKeep) {
      continue;
    }
    if (
      isCodeLike &&
      trimmed.length > 20 &&
      !/^[{}()[\];]+$/.test(trimmed) &&
      cleaned.length > 0 &&
      cleaned[cleaned.length - 1].trim() === trimmed
    ) {
      continue;
    }

    cleaned.push(lineToKeep);
  }

  return cleaned.join("\n").trim();
}

/**
 * Strip reasoning blocks (<think>...</think>), markdown code fences (including c++, c#, ts),
 * and conversational preambles from AI code output (outbound).
 */
export function sanitizeCodeResponse(text: string): string {
  if (!text) return "";

  let cleaned = text.replace(ZERO_WIDTH_CHARS, "");

  // 1. Strip chain-of-thought <think>...</think> blocks from reasoning models (DeepSeek, Qwen, NIM)
  cleaned = cleaned.replace(/<think>[\s\S]*?<\/think>/gi, "").trim();
  // Handle unclosed <think> if model truncated mid-thought (return empty if no actual code follows)
  if (/^<think>/i.test(cleaned) && !/<\/think>/i.test(cleaned)) {
    cleaned = cleaned.replace(/^<think>[\s\S]*$/i, "").trim();
  }

  // 2. If response contains a fenced code block (```lang ... ```), extract the code block content cleanly
  const fencedBlocks = Array.from(
    cleaned.matchAll(/```[a-zA-Z0-9_+#.-]*[ \t]*\r?\n([\s\S]*?)```/g)
  );
  if (fencedBlocks.length === 1) {
    cleaned = fencedBlocks[0][1];
  } else {
    // Strip leading/trailing fences including c++, c#, objective-c, f#, etc.
    cleaned = cleaned
      .replace(/^```[a-zA-Z0-9_+#.-]*[ \t]*\r?\n?/gm, "")
      .replace(/\r?\n?```[ \t]*$/gm, "");

    // Remove conversational intros on the first line like "Here is the Java code:"
    cleaned = cleaned.replace(
      /^(?:sure[,!.]?\s*|certainly[,!.]?\s*|of course[,!.]?\s*)?(?:here(?:'s| is)\s+(?:the\s+)?(?:complete\s+|optimized\s+)?[a-zA-Z0-9_+#.\s-]{0,25}(?:code|solution|implementation|program)[:\s]*\n+)/i,
      ""
    );
  }

  return cleaned.replace(/^\s*\n+/, "").replace(/\s+$/, "");
}
