import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { TwinSimulationRequestScenario } from '../../../api/generated/model'
import {
  anomalyModelFixture,
  assetPassportFixture,
  jsonResponse,
  makeSimulation,
  meResponse,
  replayFixture,
  twinModelFixture,
} from './testFixtures'
import { DigitalTwinWorkspace } from './DigitalTwinWorkspace'

vi.mock('../DigitalTwinLab', () => ({
  DigitalTwinLab: () => <div data-testid="legacy-twin-lab">Existing validated lab</div>,
}))

vi.mock('./components/TrendChart', () => ({
  TrendChart: ({ metric }: { metric: string }) => (
    <div data-testid="trend-chart">Trend chart: {metric}</div>
  ),
}))

function renderWorkspace() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <DigitalTwinWorkspace />
    </QueryClientProvider>,
  )
}

function installTwinFetch(
  options: {
    permissions?: string[]
    modelStatus?: number
    anomalyModelStatus?: number
    anomalyReplayStatus?: number
  } = {},
) {
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const path = String(url)
    if (path.startsWith('/api/v1/me')) {
      return Promise.resolve(meResponse(options.permissions ?? ['asset:read']))
    }
    if (path.startsWith('/api/v1/assets/')) {
      return Promise.resolve(
        jsonResponse({ passport: assetPassportFixture, datasets: [] }),
      )
    }
    if (path.startsWith('/api/v1/twin/model')) {
      if (options.modelStatus && options.modelStatus !== 200) {
        return Promise.resolve(
          jsonResponse({ detail: 'Twin calibration data unavailable' }, options.modelStatus),
        )
      }
      return Promise.resolve(jsonResponse(twinModelFixture))
    }
    if (path.startsWith('/api/v1/twin/simulate')) {
      const body = JSON.parse(String(init?.body ?? '{}')) as {
        scenario?: TwinSimulationRequestScenario
      }
      return Promise.resolve(jsonResponse(makeSimulation(body.scenario ?? 'baseline')))
    }
    if (path.startsWith('/api/v1/anomaly/model')) {
      if (options.anomalyModelStatus && options.anomalyModelStatus !== 200) {
        return Promise.resolve(
          jsonResponse({ detail: 'Recorded telemetry model unavailable' }, options.anomalyModelStatus),
        )
      }
      return Promise.resolve(jsonResponse(anomalyModelFixture))
    }
    if (path.startsWith('/api/v1/anomaly/replay')) {
      if (options.anomalyReplayStatus && options.anomalyReplayStatus !== 200) {
        return Promise.resolve(
          jsonResponse({ detail: 'Recorded telemetry unavailable' }, options.anomalyReplayStatus),
        )
      }
      return Promise.resolve(jsonResponse(replayFixture))
    }
    return Promise.resolve(jsonResponse({ detail: 'not found' }, 404))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('DigitalTwinWorkspace', () => {
  it('renders the 3D workspace and auto-runs baseline plus the selected scenario', async () => {
    const fetchMock = installTwinFetch()
    renderWorkspace()

    expect(await screen.findByText(/13 recorded samples/)).toBeInTheDocument()
    expect(screen.getAllByText('Schematic fallback').length).toBeGreaterThan(0)
    expect(screen.getAllByText(/Simulated projection/i).length).toBeGreaterThan(0)
    expect(screen.getByText('Screw compressor stage')).toBeInTheDocument()
    expect(screen.getByText(/No measured telemetry feed is connected/)).toBeInTheDocument()
    expect(screen.queryByText('Measured')).not.toBeInTheDocument()

    const simulationBodies = fetchMock.mock.calls
      .filter(([url]) => String(url).startsWith('/api/v1/twin/simulate'))
      .map(([, init]) => JSON.parse(String((init as RequestInit | undefined)?.body ?? '{}')))
    expect(simulationBodies).toHaveLength(2)
    expect(simulationBodies.map((body) => body.scenario)).toEqual(['baseline', 'leak'])
  })

  it('selects equipment and shows supported and explicitly unavailable channels', async () => {
    installTwinFetch()
    const user = userEvent.setup()
    renderWorkspace()

    await screen.findByText(/13 recorded samples/)
    const tree = screen.getByRole('region', { name: 'Equipment tree' })
    await user.click(within(tree).getByRole('button', { name: /^Air reservoir/ }))

    expect((await screen.findAllByText('Reservoir pressure')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('Not available').length).toBeGreaterThan(0)
    expect(screen.getByText(/No flow channel exists/)).toBeInTheDocument()
    expect(screen.getByText('Sensor passport')).toBeInTheDocument()
    expect(screen.getByText('Pneumatic panel pressure')).toBeInTheDocument()
  })

  it('runs a maintenance scenario and shows the comparison view', async () => {
    const fetchMock = installTwinFetch()
    const user = userEvent.setup()
    renderWorkspace()

    await screen.findByText(/13 recorded samples/)
    await user.click(screen.getByRole('button', { name: 'Maintenance / repair' }))
    await user.click(screen.getByRole('button', { name: 'Run baseline + scenario' }))

    await waitFor(() => {
      const simulations = fetchMock.mock.calls.filter(([url]) =>
        String(url).startsWith('/api/v1/twin/simulate'),
      )
      expect(simulations).toHaveLength(4)
    })

    await user.click(screen.getByRole('tab', { name: 'Scenario comparison' }))
    expect(screen.getByText('Mean load duty')).toBeInTheDocument()
    expect(await screen.findByTestId('trend-chart')).toHaveTextContent('pressure')
    expect(screen.getByText(/not an optimisation guarantee/i)).toBeInTheDocument()
  })

  it('loads recorded telemetry replay in a separate measured tab', async () => {
    const fetchMock = installTwinFetch({ permissions: ['asset:read', 'anomaly:read'] })
    const user = userEvent.setup()
    renderWorkspace()

    await screen.findByText(/13 recorded samples/)
    await user.click(screen.getByRole('tab', { name: 'Measured replay' }))

    expect(
      await screen.findByRole('heading', { name: 'Measured replay' }),
    ).toBeInTheDocument()
    expect(screen.getByText(/Recorded MetroPT-3 telemetry/)).toBeInTheDocument()
    expect(screen.getByText(/not a live feed/i)).toBeInTheDocument()
    expect(screen.getByText(/anomaly-fixture-v1/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Load measured replay' }))
    expect(await screen.findByText(/Air leak alarm/i)).toBeInTheDocument()
    expect(screen.getByText('Predicted')).toBeInTheDocument()

    const table = screen.getByRole('table')
    await user.click(within(table).getAllByRole('button')[1] as HTMLElement)
    expect(screen.getByText('Leak evidence')).toBeInTheDocument()
    expect(screen.getByText(/not a failure probability/i)).toBeInTheDocument()
    expect(screen.getByText(/Measured telemetry is shown only in this replay tab/)).toBeInTheDocument()

    const replayCalls = fetchMock.mock.calls.filter(([url]) =>
      String(url).startsWith('/api/v1/anomaly/replay'),
    )
    expect(replayCalls).toHaveLength(1)
    const replayUrl = String(replayCalls[0]?.[0])
    expect(replayUrl).toContain('start=2020-01-01T00%3A00')
    expect(replayUrl).toContain('end=2020-01-08T00%3A00')
  })

  it('does not request measured replay without anomaly:read', async () => {
    const fetchMock = installTwinFetch({ permissions: ['asset:read'] })
    const user = userEvent.setup()
    renderWorkspace()

    await screen.findByText(/13 recorded samples/)
    await user.click(screen.getByRole('tab', { name: 'Measured replay' }))

    expect(await screen.findByText('anomaly:read')).toBeInTheDocument()
    const anomalyCalls = fetchMock.mock.calls.filter(([url]) =>
      String(url).startsWith('/api/v1/anomaly/'),
    )
    expect(anomalyCalls).toHaveLength(0)
  })

  it('reports unavailable recorded telemetry without fabricating values', async () => {
    installTwinFetch({
      permissions: ['asset:read', 'anomaly:read'],
      anomalyReplayStatus: 503,
    })
    const user = userEvent.setup()
    renderWorkspace()

    await screen.findByText(/13 recorded samples/)
    await user.click(screen.getByRole('tab', { name: 'Measured replay' }))
    await screen.findByRole('heading', { name: 'Measured replay' })
    await user.click(screen.getByRole('button', { name: 'Load measured replay' }))

    expect(await screen.findByText('Recorded telemetry unavailable')).toBeInTheDocument()
    expect(screen.queryByText('Leak evidence')).not.toBeInTheDocument()
  })

  it('keeps the schematic workspace usable when the calibrated model is unavailable', async () => {
    const fetchMock = installTwinFetch({ modelStatus: 503 })
    renderWorkspace()

    expect(await screen.findByText(/Calibrated twin model unavailable/)).toBeInTheDocument()
    expect(screen.getAllByText('Schematic fallback').length).toBeGreaterThan(0)
    expect(screen.getByText(/No rollout loaded/)).toBeInTheDocument()
    const simulations = fetchMock.mock.calls.filter(([url]) =>
      String(url).startsWith('/api/v1/twin/simulate'),
    )
    expect(simulations).toHaveLength(0)
  })

  it('blocks callers lacking asset:read', async () => {
    installTwinFetch({ permissions: ['incident:read'] })
    renderWorkspace()
    expect(await screen.findByText(/requires asset:read/)).toBeInTheDocument()
  })
})
