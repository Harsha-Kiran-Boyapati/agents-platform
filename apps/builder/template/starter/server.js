// One process on port 3000: the API under /api, and Vite (with hot reload) for
// everything else. `npm run dev` restarts this file when it or api.js changes.
import express from 'express'
import Database from 'better-sqlite3'
import { createServer as createHttpServer } from 'node:http'
import { createServer as createVite } from 'vite'
import api from './api.js'

const PORT = Number(process.env.PORT) || 3000
const app = express()
const http = createHttpServer(app)

const db = new Database('data.db')
db.pragma('journal_mode = WAL')

app.use(express.json())
app.get('/api/health', (_req, res) => res.json({ ok: true }))
api(app, db)
app.use('/api', (_req, res) => res.status(404).json({ error: 'no such route' }))
app.use('/api', (err, _req, res, _next) => {
  console.error(err)
  res.status(500).json({ error: String(err.message || err) })
})

// The preview is served over HTTPS on port 443 by the sandbox proxy, so the
// hot-reload socket must connect there, on this same server.
const vite = await createVite({
  server: { middlewareMode: true, hmr: { server: http, clientPort: 443 }, allowedHosts: true },
  appType: 'spa',
})
app.use(vite.middlewares)

http.listen(PORT, '0.0.0.0', () => console.log(`app on http://localhost:${PORT}`))
