// Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
// Proprietary and confidential. Unauthorized copying, modification,
// or distribution of this file, via any medium, is strictly prohibited.

import { NextResponse } from "next/server";
import pkg from "../../../../package.json";

export async function GET() {
  return NextResponse.json({
    status: "ok",
    service: "frontend",
    version: pkg.version,
  });
}
