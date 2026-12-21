/** @type {import('next').NextConfig} */
const nextConfig = {
  async redirects() {
    return [
      { source: "/ai", destination: "/evaluations", permanent: false },
      { source: "/overview", destination: "/workspace", permanent: false },
      { source: "/legacy", destination: "/workspace", permanent: false },
      { source: "/review-tasks", destination: "/work", permanent: false }
    ];
  },
  distDir: process.env.NEXT_DIST_DIR || ".next"
};

export default nextConfig;
