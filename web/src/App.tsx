import { Link, Outlet, Route, Routes } from 'react-router-dom'
import { ThemeToggle } from '@/components/ThemeToggle'

function Layout() {
  return (
    <div className="min-h-screen">
      <header className="flex items-center justify-between border-b border-border bg-nav px-6 py-2.5">
        <Link to="/" className="font-bold">
          <span className="text-primary">&gt;_</span> Ticket-to-MR
        </Link>
        <ThemeToggle />
      </header>
      <main className="mx-auto max-w-6xl p-6">
        <Outlet />
      </main>
    </div>
  )
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<p>Start screen</p>} />
        <Route path="runs/:id" element={<p>Run screen</p>} />
      </Route>
    </Routes>
  )
}
