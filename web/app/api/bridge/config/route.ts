import { NextRequest, NextResponse } from "next/server";
import { getTitanConfig } from "@/lib/titan-config";

export const runtime = "nodejs";

/**
 * GET /api/bridge/config
 *
 * Serves the tunable TITAN client configuration so portal noise lists, section
 * markers, capture widths, and limits can change without rebuilding the
 * Cython-compiled desktop engine.
 *
 * Auth: `x-app-secret` header, matching the other /api/bridge routes.
 * The response never contains credentials or captured content.
 */
export async function GET(req: NextRequest) {
  const expected = process.env.APP_SECRET;
  if (expected) {
    const provided = req.headers.get("x-app-secret") || "";
    if (provided !== expected) {
      return NextResponse.json(
        { error: "Unauthorized" },
        { status: 401, headers: { "Cache-Control": "no-store, max-age=0" } }
      );
    }
  }

  try {
    const config = await getTitanConfig();
    return NextResponse.json(config, {
      headers: {
        // Short cache: config changes should reach clients quickly, but a
        // thundering herd of revalidation is still avoided.
        "Cache-Control": "public, max-age=30, s-maxage=60, stale-while-revalidate=120",
      },
    });
  } catch (error) {
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Failed to load config" },
      { status: 500, headers: { "Cache-Control": "no-store, max-age=0" } }
    );
  }
}