import { UPLOAD_API_PATH } from './lib/constants'
import type { NextConfig } from "next";
import createNextIntlPlugin from 'next-intl/plugin';
import path from 'path';

const withNextIntl = createNextIntlPlugin('./i18n/request.ts');

const nextConfig: NextConfig = {
  experimental: {
    agentUpgrade: 'security',
    turbopackFileSystemCacheForDev: false,
  },
  // Enable standalone output for Docker deployment
  output: 'standalone',
  // The API proxy below forwards Server-Sent Events (`/api/v1/im/events`).
  // Next compresses proxied responses by default, and its gzip stream buffers
  // until the buffer fills — an SSE response that stays open never flushes, so
  // the browser receives nothing. Compression is off here; pages and assets are
  // small enough that the trade is not worth breaking live delivery.
  compress: false,
  env: {
    NEXT_PUBLIC_APP_VERSION: process.env.NEXT_PUBLIC_APP_VERSION || '0.1.0',
    NEXT_PUBLIC_BUILD_DATE: process.env.NEXT_PUBLIC_BUILD_DATE || '2026-02-08',
  },
  turbopack: {
    root: path.resolve(__dirname),
  },
  images: {
    unoptimized: true,
    dangerouslyAllowSVG: true,
    remotePatterns: [
      {
        protocol: 'http',
        hostname: 'localhost',
        port: '8000',
        pathname: `${UPLOAD_API_PATH}/**`,
      },
      {
        protocol: 'http',
        hostname: '127.0.0.1',
        port: '8000',
        pathname: `${UPLOAD_API_PATH}/**`,
      },
      {
        protocol: 'https',
        hostname: '**',
      },
    ],
  },
  // Dev-only LAN access to the dev server (e.g. http://192.168.0.31:3000).
  // Next.js matches each entry literally or as a wildcard domain pattern; a
  // bare '*' is rejected as a pattern and never matches, so only private
  // (RFC1918) LAN ranges are listed here. Add extra hosts or hostnames via
  // DEV_ALLOWED_ORIGINS (comma-separated) when a machine isn't covered.
  // See docs/dev/frontend/dev-server-origins.md. Not used in production builds.
  allowedDevOrigins: [
    ...(process.env.DEV_ALLOWED_ORIGINS ?? '').split(',').map((origin) => origin.trim()).filter(Boolean),
    '192.168.*.*',
    '10.*.*.*',
    '172.16.*.*',
    '172.17.*.*',
    '172.18.*.*',
    '172.19.*.*',
    '172.20.*.*',
    '172.21.*.*',
    '172.22.*.*',
    '172.23.*.*',
    '172.24.*.*',
    '172.25.*.*',
    '172.26.*.*',
    '172.27.*.*',
    '172.28.*.*',
    '172.29.*.*',
    '172.30.*.*',
    '172.31.*.*',
    '*.local',
  ],
  // API 代理转发
  async rewrites() {
    const backendUrl = process.env.BACKEND_INTERNAL_URL || 'http://localhost:8000';
    return [
      {
        source: '/api/:path*',
        destination: `${backendUrl.replace(/\/+$/, '')}/api/:path*`,
      },
    ];
  },
  // Allow iframe embedding for embed pages
  async headers() {
    return [
      {
        source: '/embed/:path*',
        headers: [
          { key: 'X-Frame-Options', value: 'ALLOWALL' },
          { key: 'Content-Security-Policy', value: 'frame-ancestors *' },
        ],
      },
    ];
  },
};

export default withNextIntl(nextConfig);
