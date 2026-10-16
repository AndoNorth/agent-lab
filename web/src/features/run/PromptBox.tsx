import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { actionError, BEST_JUDGEMENT } from '@/lib/actions'
import { useAct } from '@/lib/queries'
import type { RunView } from '@/lib/types'

const MAX_ANSWER_CHARS = 2000

/** The agent's questions, one text area each. A chip hands a question back with "Use your best judgement". */
export function PromptBox({ view }: { view: RunView }) {
  const gate = view.gate?.kind === 'questions' ? view.gate : null
  const act = useAct(view.run_id)
  const [answers, setAnswers] = useState<Record<string, string>>({})

  if (gate === null) return null

  const complete = gate.questions.every((q) => (answers[q.id] ?? '').trim() !== '')

  return (
    <Card>
      <CardHeader>
        <CardTitle>The agent has questions</CardTitle>
        <span className="text-[11px] text-muted-foreground">
          Asked while {gate.asked_by === 'plan' ? 'planning' : 'implementing'} · round {gate.round}
        </span>
      </CardHeader>
      <CardContent>
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault()
            if (!complete || act.isPending) return
            act.mutate({
              action: 'answer',
              answers: gate.questions.map((q) => ({ id: q.id, text: answers[q.id].trim() })),
            })
          }}
        >
          {gate.questions.map((question, index) => (
            <div key={question.id} className="flex flex-col gap-1.5">
              <label htmlFor={`answer-${question.id}`} className="font-semibold">
                {index + 1}. {question.text}
              </label>
              <textarea
                id={`answer-${question.id}`}
                value={answers[question.id] ?? ''}
                onChange={(event) => setAnswers({ ...answers, [question.id]: event.target.value })}
                rows={2}
                maxLength={MAX_ANSWER_CHARS}
                autoFocus={index === 0}
                className="rounded-md border border-border bg-background p-2 focus-visible:outline-2 focus-visible:outline-ring"
              />
              <div>
                <button
                  type="button"
                  aria-label={`${BEST_JUDGEMENT} for question ${index + 1}`}
                  onClick={() => setAnswers({ ...answers, [question.id]: `${BEST_JUDGEMENT}.` })}
                  className="rounded-md border border-border bg-muted px-2 py-1 text-[11px] hover:border-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                >
                  {BEST_JUDGEMENT}
                </button>
              </div>
            </div>
          ))}
          {act.isError ? (
            <p role="alert" className="text-s-fail">
              {actionError(act.error)}
            </p>
          ) : null}
          <div>
            <Button type="submit" disabled={!complete || act.isPending || view.gate === null}>
              {act.isPending ? 'Sending...' : 'Send answers'}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  )
}
