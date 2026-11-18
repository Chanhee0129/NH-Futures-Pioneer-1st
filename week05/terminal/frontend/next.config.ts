import type { NextConfig } from 'next';

const config: NextConfig = {
  reactStrictMode: true,
  distDir: process.env.THESIS_DIST_DIR ?? '.next',
  poweredByHeader: false,
  devIndicators: false,
  allowedDevOrigins: ['127.0.0.1', 'localhost'],
};

export default config;
