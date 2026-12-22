import type { NextConfig } from "next";

const config: NextConfig = {
  poweredByHeader: false,
  // No AGENTS.md written by `next dev`: this project's rules are in CLAUDE.md, and upgrades are asked about first.
  agentRules: false,
  experimental: { agentUpgrade: false },
  headers: async () => [
    {
      source: "/:path*",
      headers: [
        { key: "X-Frame-Options", value: "DENY" },
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "Referrer-Policy", value: "no-referrer" },
      ],
    },
  ],
};

export default config;
