import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

const rootDir = path.dirname(fileURLToPath(import.meta.url))
const envDir = path.resolve(rootDir, '..')

function devAllowedHosts(): string[] {
  const configured = (process.env.DEV_ALLOWED_ORIGINS ?? '')
    .split(',')
    .map((host) => host.trim())
    .filter(Boolean)
  return configured.length > 0 ? configured : ['.local']
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, envDir, '')
  const backendOrigin = (
    env.BACKEND_INTERNAL_URL
    || process.env.BACKEND_INTERNAL_URL
    || 'http://localhost:8000'
  ).replace(/\/+$/, '')
  const proxy = {
    '/api': {
      target: backendOrigin,
      changeOrigin: true,
      ws: true,
    },
  }

  return {
    envDir,
    plugins: [react()],
    resolve: {
      alias: {
        '@': rootDir,
      },
    },
    optimizeDeps: {
      // These viewers load sibling Web Workers and WASM binaries via
      // `new URL('./...', import.meta.url)`. Pre-bundling them into
      // `node_modules/.vite/deps/` breaks those relative asset URLs in dev.
      exclude: [
        '@extend-ai/react-docx',
        '@extend-ai/react-docx/internal',
        '@extend-ai/react-pptx',
        '@extend-ai/react-xlsx',
        '@extend-ai/react-xlsx/internal',
        '@extend-ai/react-xlsx/vanilla',
      ],
      // CJS dependencies imported by the excluded ESM viewer packages.
      include: [
        'react-dom/server',
        'regl',
        'utif',
      ],
    },
    worker: {
      format: 'es',
    },
    server: {
      port: 3000,
      strictPort: true,
      allowedHosts: devAllowedHosts(),
      proxy,
    },
    preview: {
      port: 3000,
      strictPort: true,
      proxy,
    },
    build: {
      outDir: 'dist',
      emptyOutDir: true,
    },
  }
})
