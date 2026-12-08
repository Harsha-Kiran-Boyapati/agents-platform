import { useEffect, useState } from 'react'

export default function App() {
  const [count, setCount] = useState(null)
  useEffect(() => {
    fetch('/api/visits', { method: 'POST' }).then(r => r.json()).then(d => setCount(d.count))
  }, [])
  return (
    <main className="empty">
      <h1>Your app will appear here</h1>
      <p>Describe what to build in the chat.</p>
      {count !== null && <p className="muted">Visits stored in SQLite: {count}</p>}
    </main>
  )
}
