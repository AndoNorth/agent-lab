import { Link, Outlet, Route, Routes } from 'react-router-dom'
import { ThemeToggle } from '@/components/ThemeToggle'
import { RunPage } from '@/features/run/RunPage'
import { StartPage } from '@/features/start/StartPage'
import { profileLabel } from '@/lib/format'
import { useProfile } from '@/lib/queries'

function ProfilePill() {
  const { data } = useProfile()
  if (!data) return null
  const mock = data.profile === 'mock'
  return (
    <span
      title={`harness ${data.harness ?? 'unknown'}, plan model ${data.model_plan ?? 'unknown'}`}
      className="rounded-[3px] border px-2 py-0.5 text-[10.5px] font-bold tracking-[0.04em]"
      style={{
        color: `var(${mock ? '--s-wait' : '--s-done'})`,
        borderColor: `color-mix(in srgb, var(${mock ? '--s-wait' : '--s-done'}) 40%, transparent)`,
      }}
    >
      {profileLabel(data)}
    </span>
  )
}

function Layout() {
  return (
    <div className="min-h-screen">
      <header className="flex items-center justify-between border-b border-border bg-nav px-6 py-2.5">
        <Link to="/" className="font-bold">
          <span className="text-primary">&gt;_</span> Ticket-to-MR
        </Link>
        <div className="flex items-center gap-3">
          <ProfilePill />
          <ThemeToggle />
        </div>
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
        <Route index element={<StartPage />} />
        <Route path="runs/:id" element={<RunPage />} />
      </Route>
    </Routes>
  )
}
