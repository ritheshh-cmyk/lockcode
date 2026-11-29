import { NextRequest, NextResponse } from "next/server";
import { getUserHistory, getRecentSystemHistory } from "@/lib/history";
import { verifyAdminRequest } from "@/lib/admin-auth";

export const runtime = "nodejs";

export async function GET(req: NextRequest) {
  const { searchParams } = new URL(req.url);
  const regKey = (searchParams.get("reg_key") || searchParams.get("key") || "").trim();
  const wantsGlobal =
    searchParams.get("global") === "true" || searchParams.get("all") === "true";

  const isAdmin = await verifyAdminRequest(req);

  if (wantsGlobal || (!regKey && isAdmin)) {
    if (!isAdmin) {
      return NextResponse.json(
        { success: false, error: "Unauthorized: Admin authentication required for global history" },
        { status: 401 }
      );
    }
    const limit = Math.min(100, Math.max(1, parseInt(searchParams.get("limit") || "50", 10)));
    const recent = await getRecentSystemHistory(limit);
    return NextResponse.json({
      success: true,
      global: true,
      data: recent,
    });
  }

  if (regKey) {
    const history = await getUserHistory(regKey);
    return NextResponse.json({
      success: true,
      data: history,
    });
  }

  return NextResponse.json(
    { success: false, error: "Please provide a reg_key parameter or authenticate as admin" },
    { status: 400 }
  );
}

export async function POST(req: NextRequest) {
  let body: { reg_key?: string };
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ success: false, error: "Invalid JSON" }, { status: 400 });
  }

  const regKey = (body.reg_key || "").trim();
  if (!regKey) {
    return NextResponse.json({ success: false, error: "reg_key is required" }, { status: 400 });
  }

  const history = await getUserHistory(regKey);
  return NextResponse.json({
    success: true,
    data: history,
  });
}
