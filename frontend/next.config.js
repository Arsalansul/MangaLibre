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
};

module.exports = nextConfig;