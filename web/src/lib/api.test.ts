import { afterEach, describe, expect, it, vi } from 'vite-plus/test'
import { api, ApiError, busyRunId, errorMessage } from './api'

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
    const spy = respond(202, '{"run_id":"run-2-aaaaaaaa"}')

    const result = await api.startRun('HOOK-102', '200k')

    expect(result.run_id).toBe('run-2-aaaaaaaa')
    const [url, init] = spy.mock.calls[0]
    expect(url).toBe('/webhook/runs')
    expect(init?.method).toBe('POST')
    expect(JSON.parse(init?.body as string)).toEqual({
      ticket_id: 'HOOK-102',
      budget_preset: '200k',
    })
  })

  it('posts the token to /webhook/secrets for several uses and returns only the handle', async () => {
    const spy = respond(201, '{"handle":"h-1","expires_in_s":3600}')

    const result = await api.postSecret('sk-ant-oat01-abc')

    expect(result.handle).toBe('h-1')
    const [url, init] = spy.mock.calls[0]
    expect(url).toBe('/webhook/secrets')
    expect(JSON.parse(init?.body as string)).toEqual({
      value: 'sk-ant-oat01-abc',
      uses: 8,
      ttl_s: 3600,
    })
  })

  it('sends the secret handle and model with the run request and never a token', async () => {
    const spy = respond(202, '{"run_id":"run-2-aaaaaaaa"}')

    await api.startRun('HOOK-102', '200k', { secretHandle: 'h-1', claudeModel: 'opus' })

    expect(JSON.parse(spy.mock.calls[0][1]?.body as string)).toEqual({
      ticket_id: 'HOOK-102',
      budget_preset: '200k',
      secret_handle: 'h-1',
      claude_model: 'opus',
    })
  })

  it('encodes the run id in the query', async () => {
    const spy = respond(200, '{}')

    await api.run('run-2-aaaaaaaa')

    expect(spy.mock.calls[0][0]).toBe('/webhook/run?id=run-2-aaaaaaaa')
  })
})

describe('runTrace', () => {
  it('asks for the trace of one step iteration by run id', async () => {
    const spy = respond(200, '{"entries":[]}')

    expect(await api.runTrace('run-2-aaaaaaaa', 'implement', 2)).toEqual({ entries: [] })
    expect(spy).toHaveBeenCalledWith(
      '/webhook/run-trace?id=run-2-aaaaaaaa&step=implement&iteration=2',
      expect.anything(),
    )
  })
})

describe('errorMessage', () => {
  it('prefers the sentence a refusal explains itself with', () => {
    expect(
      errorMessage(
        new ApiError(409, { error: 'harness_refused', message: 'CLAUDE_CODE_OAUTH_TOKEN is set' }),
      ),
    ).toBe('CLAUDE_CODE_OAUTH_TOKEN is set')
  })

  it('uses a text body, truncated', () => {
    expect(errorMessage(new ApiError(502, 'x'.repeat(300)))).toHaveLength(200)
  })

  it('says a known error code in plain words', () => {
    expect(errorMessage(new ApiError(503, { error: 'worker_unavailable' }))).toBe(
      'The worker is offline, so nothing was changed. Runs already going are safe.',
    )
    expect(errorMessage(new ApiError(409, { error: 'invalid_state', state: 'FAILED' }))).toBe(
      'That no longer applies to the run as it is now.',
    )
  })

  it('never shows an unknown error code as it is', () => {
    expect(errorMessage(new ApiError(502, { error: 'upstream_unreachable' }))).toBe(
      'The server answered 502',
    )
  })

  it('keeps an error field that is already a sentence', () => {
    expect(errorMessage(new ApiError(400, { error: 'ticket id is required' }))).toBe(
      'ticket id is required',
    )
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

describe('run-sync and profile', () => {
  it('reads run-sync with the run id in the query', async () => {
    const spy = respond(200, '{"in_sync":true}')

    await api.runSync('run-2-aaaaaaaa')

    expect(spy.mock.calls[0][0]).toBe('/webhook/run-sync?id=run-2-aaaaaaaa')
  })

  it('reapplies the status with a POST of the run id', async () => {
    const spy = respond(200, '{"in_sync":true}')

    await api.reapplyStatus('run-2-aaaaaaaa')

    const init = spy.mock.calls[0][1]
    expect(init?.method).toBe('POST')
    expect(JSON.parse(init?.body as string)).toEqual({ run_id: 'run-2-aaaaaaaa' })
    expect(spy.mock.calls[0][0]).toBe('/webhook/run-sync')
  })

  it('names the run that holds a busy ticket, and only for that error', () => {
    expect(busyRunId(new ApiError(409, { error: 'ticket_busy', run_id: 'run-2-bbbbbbbb' }))).toBe(
      'run-2-bbbbbbbb',
    )
    expect(busyRunId(new ApiError(409, { error: 'invalid_state', state: 'RUNNING' }))).toBeNull()
    expect(busyRunId(new ApiError(400, { error: 'ticket_busy', run_id: 'x' }))).toBeNull()
    expect(busyRunId(new Error('boom'))).toBeNull()
  })
})
