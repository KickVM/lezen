import type { NextConfig } from "next";

const backend = process.env.BACKEND_INTERNAL_URL || "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${backend}/api/:path*` },
      // Centrale login via Bonkbox Start: het vaste terugkeeradres is /auth/sso/callback.
      { source: "/auth/sso/:path*", destination: `${backend}/api/auth/sso/:path*` },
    ];
  },
  async headers() {
    return [
      {
        // Alle pagina's: niet in een frame, geen MIME-gokken, alleen de eigen site als verwijzer
        // (zo ziet een krant niet waar je vandaan komt) en geen camera, microfoon of locatie.
        // Een volledige script-CSP met nonces volgt apart; deze regels breken niets.
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=()" },
          {
            key: "Content-Security-Policy",
            value: "frame-ancestors 'none'; base-uri 'self'; object-src 'none'",
          },
        ],
      },
      {
        source: "/sw.js",
        headers: [
          { key: "Cache-Control", value: "no-cache, no-store, must-revalidate" },
          { key: "Service-Worker-Allowed", value: "/" },
        ],
      },
    ];
  },
};

export default nextConfig;
