import { useState } from 'react'
import { Link, NavLink, Outlet, Route, Routes } from 'react-router-dom'
import { ThemeToggle } from '@/components/ThemeToggle'
import { Button } from '@/components/ui/button'
import { BoardPage } from '@/features/board/BoardPage'
import { DevDrawer } from '@/features/dev/DevDrawer'
import { RunPage } from '@/features/run/RunPage'
import { RunListPage } from '@/features/runs/RunListPage'
import { StartPage } from '@/features/start/StartPage'
import { formatClock, profileLabel } from '@/lib/format'
import { waitingCount } from '@/lib/board'
import { isOpenRun } from '@/lib/homeRows'
import { useProfile, useRate, useRuns } from '@/lib/queries'
import { engineVersion } from '@/lib/version'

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

/** What a guardrail is doing to every run at once, so it is seen on any page. */
function Banners() {
  const { data } = useRate()
  if (!data) return null
  return (
    <>
      {data.degraded ? (
        <p role="status" className="border-b border-s-cancel bg-s-cancel/10 px-4 py-2 md:px-6">
          Worker offline, runs are safe. Their state shows again as soon as the worker is back.
        </p>
      ) : null}
      {data.llm_blocked_until ? (
        <p role="status" className="border-b border-s-wait bg-s-wait/10 px-4 py-2 md:px-6">
          Inference limit reached, runs pause at their next model call until{' '}
          {formatClock(data.llm_blocked_until, false)}.
        </p>
      ) : null}
    </>
  )
}

function Layout() {
  const [dev, setDev] = useState(false)
  const runs = useRuns().data ?? []
  const open = runs.filter(isOpenRun).length
  const waiting = waitingCount(runs)
  return (
    <div className="min-h-screen">
      <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-border bg-nav px-4 py-2.5 md:px-6">
        <nav aria-label="Main" className="flex items-center gap-5">
          <Link to="/" className="whitespace-nowrap font-bold">
            <span className="text-primary">&gt;_</span> agent-lab
          </Link>
          <NavLink
            to="/board"
            className={({ isActive }) =>
              `text-[11px] font-semibold uppercase tracking-[0.04em] hover:text-foreground ${isActive ? 'text-primary' : 'text-muted-foreground'}`
            }
          >
            Board
            {waiting > 0 ? (
              <span
                aria-label={`${waiting} waiting on you`}
                className="ml-1.5 rounded-[3px] bg-muted px-1.5 py-0.5 text-[10.5px] text-foreground"
              >
                {waiting}
              </span>
            ) : null}
          </NavLink>
          <NavLink
            to="/runs"
            className={({ isActive }) =>
              `text-[11px] font-semibold uppercase tracking-[0.04em] hover:text-foreground ${isActive ? 'text-primary' : 'text-muted-foreground'}`
            }
          >
            Runs
            {open > 0 ? (
              <span
                aria-label={`${open} open`}
                className="ml-1.5 rounded-[3px] bg-muted px-1.5 py-0.5 text-[10.5px] text-foreground"
              >
                {open}
              </span>
            ) : null}
          </NavLink>
        </nav>
        <div className="flex items-center gap-3">
          <span
            title="Engine version this web app was built from"
            className="font-mono text-[10.5px] text-muted-foreground"
          >
            v{engineVersion}
          </span>
          <ProfilePill />
          <Button variant="outline" aria-pressed={dev} onClick={() => setDev(!dev)}>
            Dev
          </Button>
          <ThemeToggle />
        </div>
      </header>
      <Banners />
      <div className={dev ? 'md:pr-[340px]' : ''}>
        <main className="mx-auto max-w-6xl p-4 md:p-6">
          <Outlet />
        </main>
      </div>
      {dev ? <DevDrawer onClose={() => setDev(false)} /> : null}
    </div>
  )
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<StartPage />} />
        <Route path="board" element={<BoardPage />} />
        <Route path="runs" element={<RunListPage />} />
        <Route path="runs/:id" element={<RunPage />} />
      </Route>
    </Routes>
  )
}
