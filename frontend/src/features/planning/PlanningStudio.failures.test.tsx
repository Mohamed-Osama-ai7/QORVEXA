import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/http'
import { PlanningStudio, outcomeUnknown } from './PlanningStudio'

// Without a token every protected call fails: the screen must show that, never a result.
function renderStudio() {
  const network = vi.fn().mockRejectedValue(new Error('offline'))
  vi.stubGlobal('fetch', network)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <PlanningStudio />
    </QueryClientProvider>
  )
}

describe('PlanningStudio when the server cannot be reached', () => {
  it('always states that results are not production approved', () => {
    renderStudio()
    expect(screen.getByRole('note', { name: 'Assurance status' })).toHaveTextContent(
      'NOT PRODUCTION APPROVED'
    )
  })

  it('shows the failure of a solve and invents no decision brief', async () => {
    const user = userEvent.setup()
    renderStudio()

    await user.click(screen.getByText('4. Scenario Workbench'))
    await user.click(screen.getByRole('button', { name: 'Run Advisory Solve & Intelligence' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The solve: the result is unknown')
    expect(alert).toHaveTextContent('will not apply it twice')
    await user.click(screen.getByText('5. Solver & Intelligence'))
    expect(screen.getByText(/No decision brief computed yet/)).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/2,?600|2,?800|verified HiGHS/i)
  })

  it('shows the failure of an ingest instead of claiming success', async () => {
    const user = userEvent.setup()
    renderStudio()

    await user.click(await screen.findByRole('button', { name: 'Ingest & Generate Proposals' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Ingesting the text: the result is unknown')
    // no retry key is sent for ingest, so no promise about retrying is made
    expect(alert).not.toHaveTextContent('will not apply it twice')
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})

describe('outcomeUnknown', () => {
  it('never calls a lost or server-error response a definite failure', () => {
    expect(outcomeUnknown(new TypeError('network lost'))).toBe(true)
    expect(outcomeUnknown(new ApiError(500, { detail: 'Internal server error' }))).toBe(true)
  })

  it('treats a refusal, including a lock timeout, as definitely not applied', () => {
    expect(outcomeUnknown(new ApiError(403, { detail: 'FORBIDDEN' }))).toBe(false)
    expect(
      outcomeUnknown(new ApiError(503, { detail: 'DATABASE_BUSY: nothing was written; retry' }))
    ).toBe(false)
  })
})
