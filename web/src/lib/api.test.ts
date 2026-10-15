import { afterEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError, errorMessage } from './api'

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

describe('errorMessage', () => {
  it('uses a text body, truncated', () => {
    expect(errorMessage(new ApiError(502, 'x'.repeat(300)))).toHaveLength(200)
  })

  it('uses a string error field', () => {
    expect(errorMessage(new ApiError(503, { error: 'worker_unavailable' }))).toBe('worker_unavailable')
  })

  it('uses a nested error message', () => {
    expect(errorMessage(new ApiError(400, { error: { message: 'bad ticket' } }))).toBe('bad ticket')
  })

  it('falls back to the status, then to the Error message', () => {
    expect(errorMessage(new ApiError(500, {}))).toBe('The server answered 500')
    expect(errorMessage(new TypeError('fetch failed'))).toBe('fetch failed')
    expect(errorMessage('boom')).toBe('Something went wrong')
  })
})
