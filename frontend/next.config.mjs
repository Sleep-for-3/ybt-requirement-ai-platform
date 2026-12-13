/** @type {import('next').NextConfig} */
const nextConfig = {
  async redirects() {
    return [
      { source: "/", destination: "/overview", permanent: false },
      { source: "/review-tasks", destination: "/work", permanent: false },
      { source: "/admin/system-health", destination: "/admin/health", permanent: false },
      { source: "/projects/:projectId(\\d+)/questions", destination: "/questions?projectId=:projectId", permanent: false },
    ];
  },
  // Allows CI/local verification to build beside an active `next dev` process.
  distDir: process.env.NEXT_DIST_DIR || ".next"
};

export default nextConfig;
