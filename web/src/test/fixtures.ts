import type { ArtifactContent, Gate, RunView, StepRow, TraceEntry } from '@/lib/types'

export function stepRow(overrides: Partial<StepRow> = {}): StepRow {
  return {
    step: 'fetch_ticket',
    iteration: 1,
    status: 'done',
    attempts: 1,
    started_at: '2026-10-10T12:00:00Z',
    duration_ms: 2100,
    tokens: 0,
    cost_usd: 0,
    last_error: null,
    feedback: null,
    answers: null,
    ...overrides,
  }
}

export function runView(overrides: Partial<RunView> = {}): RunView {
  return {
    run_id: 'run-2-aaaaaaaa',
    state: 'COMPLETED',
    budget: {
      preset: '200k',
      total_tokens: 50_000,
      spent_tokens: 5_500,
      cost_usd: 0.0305,
      phases: {
        plan: { allowance: 10_000, spent: 1_500 },
        implement: { allowance: 40_000, spent: 4_000 },
      },
    },
    ticket: {
      id: '2',
      key: '#2',
      title: 'Sign webhook payloads with HMAC-SHA256',
      url: 'https://github.com/acme/sandbox/issues/2',
      status: 'done',
      labels: [],
      type: 'Story',
      priority: 'Medium',
      project: 'HOOK',
    },
    current_step: null,
    pause_requested: false,
    pause: null,
    steps: [
      stepRow({ step: 'fetch_ticket' }),
      stepRow({ step: 'plan', duration_ms: 1000, tokens: 1_500 }),
      stepRow({ step: 'implement', duration_ms: 1000, tokens: 4_000 }),
      stepRow({ step: 'open_mr', duration_ms: 1000 }),
      stepRow({ step: 'comment', duration_ms: 1000 }),
    ],
    gate: null,
    retry: null,
    mr: {
      id: '17',
      url: 'https://github.com/acme/sandbox/pull/17',
      branch: 'agent/2-aaaaaaaa',
      commits: 1,
    },
    result: { mr_url: 'https://github.com/acme/sandbox/pull/17', comment_id: '1001' },
    error: null,
    warnings: [],
    skipped: [],
    rate: null,
    degraded: false,
    own_claude_token: false,
    ...overrides,
  }
}

export const planGate: Gate = {
  kind: 'plan',
  plan_md: '## Plan\n1. Read the affected code\n2. Sign the body with HMAC-SHA256\n3. Add tests',
  confidence: 0.9,
}

export const mrGate: Gate = {
  kind: 'mr',
  mr_url: 'https://github.com/acme/sandbox/pull/17',
  summary: 'Signs webhook payloads with HMAC-SHA256.',
  files_changed: [
    { path: 'src/signing.py', additions: 24, deletions: 3 },
    { path: 'tests/test_signing.py', additions: 40, deletions: 0 },
  ],
  commits: 1,
}

export const questionsGate: Gate = {
  kind: 'questions',
  asked_by: 'plan',
  round: 1,
  questions: [
    {
      id: 'q1',
      text: 'Which part of checkout fails: the payment, the address or the confirmation?',
    },
    { id: 'q2', text: 'May the failed step be retried automatically?' },
  ],
}

export function awaitingAnswer(overrides: Partial<RunView> = {}): RunView {
  return runView({
    state: 'AWAITING_ANSWER',
    current_step: 'answer',
    result: null,
    gate: questionsGate,
    steps: [
      stepRow({ step: 'fetch_ticket' }),
      stepRow({ step: 'plan', duration_ms: 1000, tokens: 1_500 }),
      stepRow({ step: 'answer', status: 'waiting', duration_ms: null }),
    ],
    ...overrides,
  })
}

export function awaitingPlan(overrides: Partial<RunView> = {}): RunView {
  return runView({
    state: 'AWAITING_PLAN_APPROVAL',
    current_step: 'approve_plan',
    result: null,
    gate: planGate,
    steps: [
      stepRow({ step: 'fetch_ticket' }),
      stepRow({ step: 'plan', duration_ms: 1000, tokens: 1_500 }),
      stepRow({ step: 'approve_plan', status: 'waiting', duration_ms: null }),
    ],
    ...overrides,
  })
}

export function awaitingMr(overrides: Partial<RunView> = {}): RunView {
  return runView({
    state: 'AWAITING_MR_REVIEW',
    current_step: 'review_mr',
    result: null,
    gate: mrGate,
    steps: [
      stepRow({ step: 'fetch_ticket' }),
      stepRow({ step: 'plan', duration_ms: 1000, tokens: 1_500 }),
      stepRow({ step: 'approve_plan', duration_ms: 3000 }),
      stepRow({ step: 'implement', duration_ms: 1000, tokens: 4_000 }),
      stepRow({ step: 'open_mr', duration_ms: 1000 }),
      stepRow({ step: 'review_mr', status: 'waiting', duration_ms: null }),
    ],
    ...overrides,
  })
}

export function traceEntry(overrides: Partial<TraceEntry> = {}): TraceEntry {
  return {
    seq: 1,
    kind: 'tool_call',
    tool: 'Read',
    category: 'read',
    summary: 'Read src/acme/billing.py',
    args: null,
    result: null,
    ok: null,
    ts: 1,
    ref: null,
    ...overrides,
  }
}

/** A step row that ran an agent job, which is what makes the run page offer its tool calls. */
export function implementRow(overrides: Partial<StepRow> = {}): StepRow {
  return stepRow({
    step: 'implement',
    tokens: 54_000,
    detail: {
      job_id: 'run-2-aaaaaaaa-implement-1',
      model: 'ollama/gemma4:latest',
      input_tokens: 52_000,
      output_tokens: 2_000,
      turns: 9,
      tool_calls: 12,
    },
    ...overrides,
  })
}

export const investigationGate: Extract<Gate, { kind: 'investigation' }> = {
  kind: 'investigation',
  artifact: { name: 'investigation.md', version: 2, sha256: 'abc' },
  reworks_left: 3,
}

export const investigationArtifact: ArtifactContent = {
  name: 'investigation.md',
  version: 2,
  sha256: 'abc',
  size: 200,
  writer: 'session',
  step: 'investigate',
  job_id: 'run-2-aaaaaaaa-investigate-2',
  at: 1_790_000_000,
  content:
    '---\ntag: bug\nsize: medium\nbase_sha: 0123456789abcdef\ncandidates: [hooks.py]\n---\n\n## Findings\n\nThe hook signs at `hooks.py:12`.\n\n<script>alert(1)</script>\n\n![beacon](https://evil.test/p.png)\n',
}

export function awaitingInvestigation(overrides: Partial<RunView> = {}): RunView {
  return runView({
    state: 'AWAITING_INVESTIGATION_APPROVAL',
    current_step: 'approve_investigation',
    result: null,
    gate: investigationGate,
    steps: [
      stepRow({ step: 'fetch_ticket' }),
      stepRow({ step: 'investigate', duration_ms: 1000, tokens: 800 }),
      stepRow({ step: 'approve_investigation', status: 'waiting', duration_ms: null }),
    ],
    ...overrides,
  })
}

export function artifactOf(name: string, version: number, content: string): ArtifactContent {
  return {
    name,
    version,
    sha256: `${name}-${version}`,
    size: content.length,
    writer: 'session',
    step: 'shape',
    job_id: `run-2-aaaaaaaa-shape-${version}`,
    at: 1_790_000_000,
    content,
  }
}

export const decisionsGate: Extract<Gate, { kind: 'decisions' }> = {
  kind: 'decisions',
  round: 1,
  rounds_left: 3,
  open: ['d1', 'd2'],
  artifacts: [
    { name: 'decisions.json', version: 1, sha256: 'd1' },
    { name: 'spec.md', version: 1, sha256: 's1' },
  ],
}

export const decisionsArtifact = artifactOf(
  'decisions.json',
  1,
  JSON.stringify({
    destination: 'Sign webhook bodies so receivers can verify them.',
    decisions: [
      {
        id: 'd1',
        title: 'Which algorithm signs the body?',
        why: 'Receivers must agree on it.',
        options: [
          { id: 'a', label: 'HMAC-SHA256', tradeoff: 'Shared secret, simple.' },
          { id: 'b', label: 'Ed25519', tradeoff: 'No shared secret, more setup.' },
        ],
        recommended: 'a',
        status: 'open',
      },
      {
        id: 'd2',
        title: 'Which header carries it?',
        options: [
          { id: 'a', label: 'X-Signature' },
          { id: 'b', label: 'Authorization' },
        ],
        recommended: 'a',
        status: 'open',
      },
      {
        id: 'd3',
        title: 'Already settled',
        options: [
          { id: 'a', label: 'Yes' },
          { id: 'b', label: 'No' },
        ],
        recommended: 'a',
        status: 'closed',
        answer: 'a',
      },
    ],
  }),
)

export const specV1 = artifactOf(
  'spec.md',
  1,
  '---\nfactory:\n  domains: [hooks]\n---\n\n## Goal\n\nSign the body.\n\n## Scope\n\nOne file.\n\n<script>alert(1)</script>\n',
)

export const specV2 = artifactOf(
  'spec.md',
  2,
  '---\nfactory:\n  domains: [hooks]\n---\n\n## Goal\n\nSign the body.\n\n## Scope\n\nTwo files.\n\n## Rollback\n\nRevert the commit.\n',
)

export function awaitingDecisions(overrides: Partial<RunView> = {}): RunView {
  return runView({
    state: 'AWAITING_DECISIONS',
    current_step: 'answer_decisions',
    result: null,
    gate: decisionsGate,
    steps: [
      stepRow({ step: 'fetch_ticket' }),
      stepRow({ step: 'shape', duration_ms: 1000, tokens: 800 }),
      stepRow({ step: 'answer_decisions', status: 'waiting', duration_ms: null }),
    ],
    ...overrides,
  })
}

export const specGate: Extract<Gate, { kind: 'spec' }> = {
  kind: 'spec',
  open: [],
  revisions_left: 3,
  problems: [],
  warnings: [],
  overlaps: [],
  artifacts: [
    { name: 'decisions.json', version: 2, sha256: 'd2' },
    { name: 'spec.md', version: 2, sha256: 's2' },
  ],
}

export function awaitingSpec(overrides: Partial<RunView> = {}): RunView {
  return runView({
    state: 'AWAITING_SPEC_APPROVAL',
    current_step: 'approve_spec',
    result: null,
    gate: specGate,
    steps: [
      stepRow({ step: 'fetch_ticket' }),
      stepRow({ step: 'shape', duration_ms: 1000, tokens: 800 }),
      stepRow({ step: 'approve_spec', status: 'waiting', duration_ms: null }),
    ],
    ...overrides,
  })
}

/** `spec.json` of an invented webhook-signing ticket: two asked decisions, an agent call and a fact. */
export function specJsonOf(version: number) {
  const base = {
    version,
    parent: version > 1 ? version - 1 : null,
    decisions: [
      {
        id: 'd1',
        title: 'Which algorithm signs the body?',
        tier: 'ask',
        status: version === 1 ? 'open' : 'closed',
        score: 40,
        rank: 1,
        options: [
          { id: 'a', label: 'HMAC-SHA256', tradeoff: 'Shared secret, simple.' },
          { id: 'b', label: 'Ed25519', tradeoff: 'No shared secret, more setup.' },
        ],
        recommended: 'a',
        reason: 'Receivers already hold a shared secret.',
        ...(version === 1 ? {} : { answer: 'b', answered_by: 'person' }),
      },
      {
        id: 'd2',
        title: 'Which header carries it?',
        tier: 'agent',
        status: 'closed',
        score: 3,
        rank: 2,
        options: [
          { id: 'a', label: 'X-Signature' },
          { id: 'b', label: 'Authorization' },
        ],
        recommended: 'a',
        answer: 'a',
        answered_by: 'agent',
        reason: 'Matches the existing X-Hook-Id header in hooks/send.py:12.',
      },
      {
        id: 'd3',
        title: 'Language of the sender',
        tier: 'fact',
        status: 'closed',
        score: 8,
        answer: 'Python',
        citation: 'hooks/send.py:1',
      },
    ],
  }
  return artifactOf('spec.json', version, JSON.stringify(base))
}
