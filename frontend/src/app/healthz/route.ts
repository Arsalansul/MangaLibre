import { NextResponse } from "next/server";

// The container healthcheck used to ask for "/", and the home page is rendered
// on demand: every 15 seconds it fetched the popular and the new-arrivals lists
// again, all day, for nobody. This answers the same question without touching
// the API.
export const dynamic = "force-static";

export function GET() {
  return NextResponse.json({ status: "ok" });
}
