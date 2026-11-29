import { NextRequest, NextResponse } from "next/server";
import { testProviderConnection } from "@/lib/brain";
import { verifyAdminRequest } from "@/lib/admin-auth";

export const runtime = "nodejs";

export async function POST(req: NextRequest) {
  if (!(await verifyAdminRequest(req))) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let body: {
    provider: string;
    api_key: string;
    model: string;
    base_url?: string;
  };

  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 });
  }

  if (!body.provider || !body.api_key) {
    return NextResponse.json(
      { error: "Missing required fields (provider, api_key)" },
      { status: 400 }
    );
  }

  const result = await testProviderConnection({
    provider: body.provider,
    api_key: body.api_key,
    model: body.model,
    base_url: body.base_url,
  });

  return NextResponse.json(result);
}
