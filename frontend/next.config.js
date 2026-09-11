/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  images: {
    remotePatterns: [
      {
        protocol: "https",
        hostname: "placehold.co",
      },
      {
        protocol: "https",
        hostname: "uploads.mangadex.org",
      },
    ],
  },
  // Отключаем статическую генерацию — все страницы рендерятся на сервере
  output: "standalone",
  // The browser now calls /api on whatever origin it has open. On port 80 that
  // is nginx, which routes /api/ to the backend itself and never reaches this.
  // Opening the dev server directly on :3000 has no nginx in front of it, so
  // this is what keeps that address working.
  async rewrites() {
    const api = process.env.API_URL_INTERNAL || "http://localhost:8000";
    return [{ source: "/api/:path*", destination: `${api}/api/:path*` }];
  },
};

module.exports = nextConfig;