import { NextRequest, NextResponse } from "next/server";
import { subscribe, unsubscribe, LiveEvent } from "@/lib/events";
import { getHistorySince, getServerlessClientPresence, RequestLogEntry } from "@/lib/history";
import { verifyAdminRequest } from "@/lib/admin-auth";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

function mapHistoryRowToLiveEvent(row: RequestLogEntry): LiveEvent & {
  promptPreview?: string;
  responsePreview?: string;
} {
  const isError = row.status === "failed";
  return {
    id: `db-${row.id}`,
    type: isError ? "error" : "query",
    timestamp: row.created_at,
    provider: row.provider || "none",
    model: row.model || "unknown",
    mode: row.mode || "code",
    reg_key: row.reg_key || "anonymous",
    latency_ms: row.latency_ms || 0,
    tokens: {
      prompt: row.tokens_prompt || 0,
      completion: row.tokens_completion || 0,
      total: row.tokens_total || 0,
    },
    success: !isError,
    error: isError ? (row.response || "Provider execution failed").slice(0, 260) : undefined,
    promptPreview: (row.prompt || "").slice(0, 220),
    responsePreview: (row.response || "").slice(0, 220),
  };
}

export async function GET(req: NextRequest) {
  const isAdmin = await verifyAdminRequest(req);
  if (!isAdmin) {
    return new Response("Unauthorized", { status: 401 });
  }

  const mode = req.nextUrl.searchParams.get("mode") || "sse";
  const afterParam = req.nextUrl.searchParams.get("after") || undefined;

  // 1. Serverless-native JSON poll mode (0 timeout, 100% cross-Lambda consistency on Vercel)
  if (mode === "poll") {
    const [rows, presence] = await Promise.all([
      getHistorySince(afterParam, afterParam ? 40 : 35),
      getServerlessClientPresence(),
    ]);
    const events = rows.map(mapHistoryRowToLiveEvent);
    return NextResponse.json(
      {
        connected: true,
        events,
        presence,
        serverTime: new Date().toISOString(),
      },
      { headers: { "Cache-Control": "no-store, max-age=0" } }
    );
  }

  // 2. Hybrid DB-backed SSE mode (seeds from Supabase + polls DB every 2.5s + local bus)
  const subscriberId = `sse-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
  let keepAliveTimer: ReturnType<typeof setInterval> | null = null;
  let dbPollTimer: ReturnType<typeof setInterval> | null = null;
  let gracefulCloseTimer: ReturnType<typeof setTimeout> | null = null;
  let closed = false;

  const cleanup = () => {
    if (closed) return;
    closed = true;
    if (keepAliveTimer) clearInterval(keepAliveTimer);
    if (dbPollTimer) clearInterval(dbPollTimer);
    if (gracefulCloseTimer) clearTimeout(gracefulCloseTimer);
    unsubscribe(subscriberId);
  };

  const stream = new ReadableStream({
    async start(controller) {
      const encoder = new TextEncoder();
      const seenIds = new Set<string>();
      let cursorIso = afterParam;

      const safeEnqueue = (chunk: string) => {
        if (closed) return;
        try {
          controller.enqueue(encoder.encode(chunk));
        } catch {
          cleanup();
        }
      };

      safeEnqueue(
        `data: ${JSON.stringify({ type: "connected", timestamp: new Date().toISOString() })}\n\n`
      );

      // Seed initial recent events from Supabase
      try {
        const initialRows = await getHistorySince(cursorIso, cursorIso ? 40 : 30);
        if (initialRows.length > 0) {
          cursorIso = initialRows[0].created_at;
          // Emit oldest-to-newest so UI prepend lands newest at top
          for (const row of [...initialRows].reverse()) {
            const ev = mapHistoryRowToLiveEvent(row);
            seenIds.add(ev.id);
            safeEnqueue(`data: ${JSON.stringify(ev)}\n\n`);
          }
        } else if (!cursorIso) {
          cursorIso = new Date().toISOString();
        }
      } catch {
        cursorIso = cursorIso || new Date().toISOString();
      }

      // Poll Supabase every 2.5s for cross-Lambda events
      dbPollTimer = setInterval(async () => {
        if (closed) return;
        try {
          const rows = await getHistorySince(cursorIso, 25);
          if (rows.length > 0) {
            cursorIso = rows[0].created_at;
            for (const row of [...rows].reverse()) {
              const ev = mapHistoryRowToLiveEvent(row);
              if (!seenIds.has(ev.id)) {
                seenIds.add(ev.id);
                safeEnqueue(`data: ${JSON.stringify(ev)}\n\n`);
              }
            }
          }
        } catch {
          // Ignore transient poll errors
        }
      }, 2_500);

      keepAliveTimer = setInterval(() => {
        safeEnqueue(": keep-alive\n\n");
      }, 12_000);

      subscribe(subscriberId, (event: LiveEvent) => {
        if (!seenIds.has(event.id)) {
          seenIds.add(event.id);
          safeEnqueue(`data: ${JSON.stringify(event)}\n\n`);
        }
      });

      // Close cleanly at 52s before Vercel's 60s maxDuration cap so EventSource smoothly reconnects
      gracefulCloseTimer = setTimeout(() => {
        cleanup();
        try {
          controller.close();
        } catch {
          // Already closed
        }
      }, 52_000);

      req.signal.addEventListener("abort", () => {
        cleanup();
        try {
          controller.close();
        } catch {
          // Already closed
        }
      });
    },
    cancel() {
      cleanup();
    },
  });

  return new Response(stream, {
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache, no-transform",
      Connection: "keep-alive",
      "X-Accel-Buffering": "no",
    },
  });
}
