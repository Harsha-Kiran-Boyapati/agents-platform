import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  build: { outDir: 'dist', emptyOutDir: true },
  // dev: the API stays on 8080; prod is one origin, so no proxy is needed there
  server: { port: 5173, proxy: {
    '/v1': 'http://127.0.0.1:8080',
    // the memory store, which Caddy serves at /memstore with the prefix stripped
    '/memstore': { target: 'http://127.0.0.1:8090', rewrite: p => p.replace(/^\/memstore/, '') },
  } },
})
