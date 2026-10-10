import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from './api'

afterEach(() => vi.restoreAllMocks())

function respond(status: number, body: string) {
  return vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(body, { status }))
}

describe('api', () => {
  it('parses JSON on success', async () => {
    respond(200, '[{"key":"HOOK-102"}]')

    expect(await api.tickets()).toEqual([{ key: 'HOOK-102' }])
  })

  it('throws an ApiError with the status and parsed body', async () => {
    respond(429, '{"error":"rate_cap"}')

    const error = await api.runs().catch((e) => e)

    expect(error).toBeInstanceOf(ApiError)
    expect(error.status).toBe(429)
    expect(error.body).toEqual({ error: 'rate_cap' })
  })

  it('keeps a non-JSON error body as text', async () => {
    respond(504, '<html>Gateway Timeout</html>')

    const error = await api.runs().catch((e) => e)

    expect(error.status).toBe(504)
    expect(error.body).toBe('<html>Gateway Timeout</html>')
  })

  it('posts the run request as JSON', async () => {
    const spy = respond(202, '{"run_id":"run-HOOK-102-aaaaaaaa"}')

    const result = await api.startRun('HOOK-102', '50k')

    expect(result.run_id).toBe('run-HOOK-102-aaaaaaaa')
    const [url, init] = spy.mock.calls[0]
    expect(url).toBe('/webhook/runs')
    expect(init?.method).toBe('POST')
    expect(JSON.parse(init?.body as string)).toEqual({ ticket_key: 'HOOK-102', budget_preset: '50k' })
  })

  it('encodes the run id in the query', async () => {
    const spy = respond(200, '{}')

    await api.run('run-HOOK-102-aaaaaaaa')

    expect(spy.mock.calls[0][0]).toBe('/webhook/run?id=run-HOOK-102-aaaaaaaa')
  })
})
