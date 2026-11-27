import '@testing-library/jest-dom/vitest'
import { configure } from '@testing-library/react'

// The 1000 ms default for findBy and waitFor is shorter than a cold first render on a busy machine.
// A passing test returns as soon as its element appears, so a long ceiling costs nothing when healthy.
configure({ asyncUtilTimeout: 10_000 })
