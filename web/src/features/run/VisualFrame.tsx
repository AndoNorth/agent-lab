import { useVisual } from '@/lib/queries'

const NAME = /^visual-[a-z0-9][a-z0-9-]{0,39}\.html$/

/** No scripts, no network, no forms: the document is agent written, so it gets no way to reach anything. */
export const VISUAL_CSP =
  "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:"

/** An agent drawn picture. An empty `sandbox` withholds every permission, so it cannot run script or read the page. */
export function VisualFrame({
  runId,
  name,
  decisionsVersion,
  title,
}: {
  runId: string
  name: string
  decisionsVersion: number
  title: string
}) {
  const found = useVisual(runId, name, decisionsVersion)
  if (!NAME.test(name) || found.isError || !found.data) return null
  return (
    <iframe
      title={title}
      sandbox=""
      referrerPolicy="no-referrer"
      srcDoc={`<meta http-equiv="Content-Security-Policy" content="${VISUAL_CSP}">${found.data.content}`}
      className="h-48 w-full rounded-md border border-border bg-white"
    />
  )
}
