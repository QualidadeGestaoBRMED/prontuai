import type { NextConfig } from "next";

const isDev = process.env.NODE_ENV !== "production";

const cspDirectives = [
  "default-src 'self'",
  "base-uri 'self'",
  "frame-ancestors 'none'",
  "object-src 'none'",
  "img-src 'self' data: blob: https:",
  "font-src 'self' data:",
  "style-src 'self' 'unsafe-inline'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""} https://accounts.google.com https://apis.google.com`,
  "connect-src 'self' https://accounts.google.com https://oauth2.googleapis.com https://api.grupobrmed.com.br",
  "form-action 'self'",
  "upgrade-insecure-requests",
];

// O front da staging pula lint e typecheck no build da Vercel (15/12/2026): cada build custa Build CPU Minutes, e a
// staging é o maior consumo da conta. O lint roda local antes do commit e a produção (`v1`) continua checando tudo.
const buildDaStaging = process.env.VERCEL_GIT_COMMIT_REF === "staging";

const nextConfig: NextConfig = {
  eslint: { ignoreDuringBuilds: buildDaStaging },
  typescript: { ignoreBuildErrors: buildDaStaging },
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          {
            key: "Content-Security-Policy",
            value: cspDirectives.join("; "),
          },
          {
            key: "X-Frame-Options",
            value: "DENY",
          },
          {
            key: "X-Content-Type-Options",
            value: "nosniff",
          },
          {
            key: "Referrer-Policy",
            value: "strict-origin-when-cross-origin",
          },
          {
            key: "Permissions-Policy",
            value: "camera=(), microphone=(), geolocation=()",
          },
          {
            key: "Strict-Transport-Security",
            value: "max-age=31536000; includeSubDomains; preload",
          },
        ],
      },
    ];
  },
};

export default nextConfig;
