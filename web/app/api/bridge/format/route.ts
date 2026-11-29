import { NextRequest, NextResponse } from "next/server";

export const runtime = "edge";

function stripCommentsSafely(src: string): string {
  // Tokenize strings and comments so URLs like "https://..." inside string literals are never corrupted
  let out = "";
  let i = 0;
  const n = src.length;

  while (i < n) {
    const ch = src[i];
    const next = src[i + 1];

    // String literals: "...", '...', `...`
    if (ch === '"' || ch === "'" || ch === "`") {
      const quote = ch;
      out += ch;
      i++;
      while (i < n) {
        if (src[i] === "\\" && i + 1 < n) {
          out += src[i] + src[i + 1];
          i += 2;
          continue;
        }
        out += src[i];
        if (src[i] === quote) {
          i++;
          break;
        }
        i++;
      }
      continue;
    }

    // Block comment /* ... */
    if (ch === "/" && next === "*") {
      i += 2;
      while (i < n && !(src[i] === "*" && src[i + 1] === "/")) {
        i++;
      }
      i += 2;
      continue;
    }

    // Single-line comment // ...
    if (ch === "/" && next === "/") {
      i += 2;
      while (i < n && src[i] !== "\n") {
        i++;
      }
      continue;
    }

    out += ch;
    i++;
  }

  return out;
}

export async function POST(req: NextRequest) {
  let body: { code?: string; language?: string; stripComments?: boolean };
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ success: false, error: "Invalid JSON" }, { status: 400 });
  }

  let code = body.code ?? "";
  if (!code.trim()) {
    return NextResponse.json({ success: false, error: "Missing code input" }, { status: 400 });
  }

  // 1. Strip markdown code fences (including c++, c#, ts, etc.)
  code = code.replace(/^```[a-zA-Z0-9_+#.-]*\s*\r?\n?/m, "");
  code = code.replace(/\r?\n?```\s*$/m, "");

  // 2. Normalize newlines to LF
  code = code.replace(/\r\n/g, "\n").replace(/\r/g, "\n");

  // 3. Optional safe comment removal (string-literal aware)
  if (body.stripComments) {
    code = stripCommentsSafely(code);
    code = code
      .split("\n")
      .filter((l) => l.trim().length > 0)
      .join("\n");
  }

  // 4. Trim trailing whitespace on each line while preserving leading indentation
  const lines = code.split("\n").map((l) => l.trimEnd());
  code = lines.join("\n").replace(/^\s*\n+/, "").replace(/\s+$/, "");

  // 5. Bracket balance diagnostic
  let openCurly = 0;
  let openParen = 0;
  let openSquare = 0;
  for (const ch of code) {
    if (ch === "{") openCurly++;
    else if (ch === "}") openCurly--;
    else if (ch === "(") openParen++;
    else if (ch === ")") openParen--;
    else if (ch === "[") openSquare++;
    else if (ch === "]") openSquare--;
  }

  const balanced = openCurly === 0 && openParen === 0 && openSquare === 0;

  return NextResponse.json({
    success: true,
    code,
    language: body.language || "autodetect",
    diagnostics: {
      length: code.length,
      lines_count: code.split("\n").length,
      brackets_balanced: balanced,
      unclosed: {
        curly: openCurly,
        paren: openParen,
        square: openSquare,
      },
    },
  });
}
