import type { ArtifactRef, RunView } from '@/lib/types'
import { SpecPreview } from './SpecPreview'
import { SuperpowersSpec } from './SuperpowersSpec'

/** The draft spec in the run's template: sections and the person's calls for superpowers, the marked draft otherwise. */
export function SpecView({ view, artifacts }: { view: RunView; artifacts: ArtifactRef[] }) {
  const specMd = artifacts.find((a) => a.name === 'spec.md')
  if (!specMd) return null
  if (view.pipeline?.spec_template === 'superpowers') {
    return (
      <SuperpowersSpec
        runId={view.run_id}
        specMd={specMd}
        specJson={artifacts.find((a) => a.name === 'spec.json')}
      />
    )
  }
  return <SpecPreview runId={view.run_id} version={specMd.version} />
}
