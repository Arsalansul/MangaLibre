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
  // No /api rewrite here on purpose. nginx owns that prefix and proxies it to
  // the backend directly, so this never ran on the only port the site is
  // served on. It existed to keep :3000 usable without nginx, and it could
  // not: Next strips the trailing slash off /api/catalog/, FastAPI redirects
  // it back, and the Location it builds carries the Host the proxy dialled --
  // http://backend:8000/, a name that only resolves inside the compose
  // network. Every client-side request from a browser on :3000 died there.
};

module.exports = nextConfig;