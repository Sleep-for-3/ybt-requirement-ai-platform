/** @type {import('next').NextConfig} */
const nextConfig = {
  // Allows CI/local verification to build beside an active `next dev` process.
  async redirects() {
    return [{ source: "/ai", destination: "/evaluations", permanent: false }];
  },
  distDir: process.env.NEXT_DIST_DIR || ".next"
};

export default nextConfig;
