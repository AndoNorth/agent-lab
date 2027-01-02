import { cva } from 'class-variance-authority'

export const buttonVariants = cva(
  'inline-flex h-7 items-center justify-center gap-1.5 rounded-md border px-3 text-[11px] font-semibold uppercase tracking-[0.04em] transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        default: 'border-primary bg-primary text-primary-foreground hover:opacity-90',
        outline: 'border-border bg-card text-foreground hover:bg-muted',
        ghost: 'border-transparent bg-transparent text-foreground hover:bg-muted',
      },
    },
    defaultVariants: { variant: 'default' },
  },
)
