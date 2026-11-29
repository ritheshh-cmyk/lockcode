import { NextRequest, NextResponse } from "next/server";
import { supabaseAdmin } from "@/lib/supabase";
import { touchClientActivity } from "@/lib/watcher";

export async function POST(req: NextRequest) {
  const appSecret = req.headers.get("x-app-secret");
  const expectedSecret = process.env.APP_SECRET || "lockapp-secret-2026";
  if (appSecret !== expectedSecret) {
    return NextResponse.json(
      { valid: false, message: "Unauthorized" },
      { status: 401 }
    );
  }

  let body: { reg_key?: string; machine_id?: string; action?: string };
  try {
    body = await req.json();
  } catch {
    return NextResponse.json(
      { valid: false, message: "Invalid request body" },
      { status: 400 }
    );
  }

  const reg_key = (body.reg_key ?? "").trim();
  const machine_id = (body.machine_id ?? "").trim();
  const action = (body.action ?? "").trim().toLowerCase();

  if (!reg_key || !machine_id) {
    return NextResponse.json(
      { valid: false, message: "Missing reg_key or machine_id" },
      { status: 400 }
    );
  }

  if (!/^\d{8}$/.test(reg_key)) {
    return NextResponse.json(
      { valid: false, message: "Invalid registration key format" },
      { status: 400 }
    );
  }

  if (machine_id.length > 256) {
    return NextResponse.json(
      { valid: false, message: "machine_id too long" },
      { status: 400 }
    );
  }

  const { data: license, error } = await supabaseAdmin
    .from("licenses")
    .select("id, reg_key, machine_id, gemini_key, language, model, expires_at, is_active")
    .eq("reg_key", reg_key)
    .single();

  if (error || !license) {
    return NextResponse.json(
      { valid: false, message: "Invalid registration key" },
      { status: 404 }
    );
  }

  if (!license.is_active) {
    return NextResponse.json(
      { valid: false, message: "License revoked" },
      { status: 403 }
    );
  }

  const now = new Date();
  const expiresAt = new Date(license.expires_at);

  if (isNaN(expiresAt.getTime())) {
    return NextResponse.json(
      { valid: false, message: "License has an invalid expiry date" },
      { status: 500 }
    );
  }

  if (expiresAt < now) {
    return NextResponse.json(
      { valid: false, message: "License expired" },
      { status: 403 }
    );
  }

  touchClientActivity(reg_key);

  const totalMsRemaining = expiresAt.getTime() - now.getTime();
  const daysRemaining = Math.floor(totalMsRemaining / (1000 * 60 * 60 * 24));
  const hoursRemaining = Math.floor(
    (totalMsRemaining % (1000 * 60 * 60 * 24)) / (1000 * 60 * 60)
  );

  const payload = {
    valid: true,
    days_remaining: daysRemaining,
    hours_remaining: hoursRemaining,
    reg_key: license.reg_key,
    expires_at: license.expires_at,
    gemini_key: license.gemini_key || null,
    language: license.language || "Java",
    model: license.model || "gemini",
  };

  if (action === "heartbeat" || action === "ping") {
    if (license.machine_id && license.machine_id !== machine_id) {
      return NextResponse.json(
        { valid: false, message: "Machine mismatch on heartbeat" },
        { status: 403 }
      );
    }
    return NextResponse.json({ ...payload, message: "Heartbeat ACK", heartbeat: true });
  }

  // ── Saved-session check: never auto-bind if Reset HWID cleared machine_id ──
  if (action === "session_check") {
    if (!license.machine_id) {
      return NextResponse.json(
        {
          valid: false,
          require_reentry: true,
          message: "Hardware binding reset. Please enter your registration key.",
        },
        { status: 403 }
      );
    }
    if (license.machine_id !== machine_id) {
      return NextResponse.json(
        {
          valid: false,
          message: "License already activated on another machine",
        },
        { status: 403 }
      );
    }
    return NextResponse.json({ ...payload, message: "Welcome back" });
  }

  // ── Atomic first activation guard (.is("machine_id", null) prevents simultaneous two-device bind race) ──
  if (!license.machine_id) {
    const { data: activatedRows, error: updateError } = await supabaseAdmin
      .from("licenses")
      .update({
        machine_id: machine_id,
        activated_at: new Date().toISOString(),
      })
      .eq("id", license.id)
      .is("machine_id", null)
      .select("machine_id");

    if (updateError) {
      return NextResponse.json(
        { valid: false, message: "Activation failed. Try again." },
        { status: 500 }
      );
    }

    if (!activatedRows || activatedRows.length === 0) {
      // Another concurrent request bound machine_id first — verify whether it was the same machine
      const { data: recheck } = await supabaseAdmin
        .from("licenses")
        .select("machine_id")
        .eq("id", license.id)
        .maybeSingle();
      if (recheck?.machine_id && recheck.machine_id !== machine_id) {
        return NextResponse.json(
          { valid: false, message: "License already activated on another machine" },
          { status: 403 }
        );
      }
    }

    return NextResponse.json({ ...payload, message: "Activated" });
  }

  if (license.machine_id !== machine_id) {
    return NextResponse.json(
      {
        valid: false,
        message: "License already activated on another machine",
      },
      { status: 403 }
    );
  }

  return NextResponse.json({ ...payload, message: "Welcome back" });
}
