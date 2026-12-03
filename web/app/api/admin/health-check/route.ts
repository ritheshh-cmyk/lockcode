import { NextRequest, NextResponse } from "next/server";
import { supabaseAdmin } from "@/lib/supabase";
import { testProviderConnection, invalidateProvidersCache, AIProviderRecord } from "@/lib/brain";
import { broadcastEvent, createEventId } from "@/lib/events";
import { verifyAdminRequest } from "@/lib/admin-auth";

export const runtime = "nodejs";
export const maxDuration = 60;

/**
 * Automated Live Health Watcher & Circuit Breaker Auditor
 * Only pings enabled (`is_active = true`) providers so disabled standby keys are never drained.
 */
export async function GET(req: NextRequest) {
  if (!(await verifyAdminRequest(req))) {
    return NextResponse.json({ success: false, error: "Unauthorized" }, { status: 401 });
  }

  try {
    const { data: providers, error } = await supabaseAdmin
      .from("ai_providers")
      .select("*")
      .eq("is_active", true)
      .order("priority", { ascending: true });

    if (error || !providers || providers.length === 0) {
      return NextResponse.json({
        success: true,
        message: "No active providers configured to audit",
        results: [],
        timestamp: new Date().toISOString(),
      });
    }

    const auditPromises = providers.map(async (p: AIProviderRecord) => {
      const pingRes = await testProviderConnection(p);
      const isHealthy = pingRes.success;

      const updateData: Record<string, unknown> = {
        last_latency_ms: pingRes.latency_ms,
        last_error: isHealthy ? null : (pingRes.message || "Health ping failed").slice(0, 500),
      };

      if (!isHealthy) {
        updateData.rate_limited_until = new Date(Date.now() + 45_000).toISOString();
      } else if (p.rate_limited_until && new Date(p.rate_limited_until) <= new Date()) {
        updateData.rate_limited_until = null;
      }

      await supabaseAdmin.from("ai_providers").update(updateData).eq("id", p.id);

      broadcastEvent({
        id: createEventId(),
        type: isHealthy ? "provider_change" : "error",
        timestamp: new Date().toISOString(),
        provider: p.provider,
        model: p.model,
        latency_ms: pingRes.latency_ms,
        success: isHealthy,
        message: isHealthy
          ? `Health Audit OK (${pingRes.latency_ms}ms)`
          : `Health Audit Failed: ${pingRes.message}`,
      });

      return {
        id: p.id,
        label: p.label,
        provider: p.provider,
        model: p.model,
        healthy: isHealthy,
        latency_ms: pingRes.latency_ms,
        error: isHealthy ? null : pingRes.message,
        preview: pingRes.responsePreview,
      };
    });

    const results = await Promise.all(auditPromises);
    invalidateProvidersCache();

    return NextResponse.json({
      success: true,
      audited_count: results.length,
      healthy_count: results.filter((r) => r.healthy).length,
      results,
      timestamp: new Date().toISOString(),
    });
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ success: false, error: msg }, { status: 500 });
  }
}
