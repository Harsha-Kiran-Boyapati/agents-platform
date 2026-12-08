// The app's backend. `db` is a better-sqlite3 database (synchronous API).
// Create tables with CREATE TABLE IF NOT EXISTS; add routes under /api.
export default function api(app, db) {
  db.exec(`CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL DEFAULT (datetime('now'))
  )`)

  app.post('/api/visits', (_req, res) => {
    db.prepare('INSERT INTO visits DEFAULT VALUES').run()
    res.json(db.prepare('SELECT COUNT(*) AS count FROM visits').get())
  })
}
