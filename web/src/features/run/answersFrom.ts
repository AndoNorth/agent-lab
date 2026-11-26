import type { Decision, DecisionAnswer } from '@/lib/types'

export interface Draft {
  option: string
  text: string
}

/** What the person has chosen for each open decision. The recommendation is the starting choice. */
export function answersFrom(
  decisions: Decision[],
  drafts: Record<string, Draft>,
): DecisionAnswer[] {
  return decisions.map((d) => {
    const draft = drafts[d.id] ?? { option: d.recommended, text: '' }
    const text = draft.text.trim()
    return text
      ? { decision_id: d.id, option_id: null, text, kept_recommendation: false }
      : {
          decision_id: d.id,
          option_id: draft.option,
          text: null,
          kept_recommendation: draft.option === d.recommended,
        }
  })
}
