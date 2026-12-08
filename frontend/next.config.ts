import type { NextConfig } from "next";

// The dashboard talks to the FastAPI service through this origin so the
// browser never depends on the backend's CORS allowlist (it names port 3000
// only, while dev can run on any port).
const apiOrigin =
  process.env.DRAINGUARD_API_ORIGIN ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8001";

const nextConfig: NextConfig = {
  async rewrites() {
    return [
      {
        source: "/api/v1/:path*",
        destination: `${apiOrigin}/api/v1/:path*`
      }
    ];
  }
};

export default nextConfig;
