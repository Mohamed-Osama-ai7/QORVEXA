import { useMutation } from '@tanstack/react-query'
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { describeApiError } from '../../../api/errors'
import { useAnomalyModel } from '../../../api/generated/anomaly/anomaly'
import { useGetAsset } from '../../../api/generated/assets/assets'
import { useGetTwinModel } from '../../../api/generated/digital-twin/digital-twin'
import { useMe } from '../../../api/generated/incidents/incidents'
import type { TwinSimulationRequestScenario } from '../../../api/generated/model'
import { DigitalTwinLab } from '../DigitalTwinLab'
import { fetchMeasuredReplay, type MeasuredReplayRange } from './api/measuredReplay'
import {
  DEFAULT_RUN_PARAMS,
  runScenarioPair,
  toSimulationRequest,
  type TwinRunParams,
} from './api/twinApi'
import { EquipmentTree } from './components/EquipmentTree'
import { InspectorPanel } from './components/InspectorPanel'
import { MeasuredReplayPanel } from './components/MeasuredReplayPanel'
import { PerformanceHud } from './components/PerformanceHud'
import { ProvenanceBadge } from './components/ProvenanceBadge'
import { ScenarioComparison } from './components/ScenarioComparison'
import { SimulationPanel, type RunStatus } from './components/SimulationPanel'
import { TimelineBar } from './components/TimelineBar'
import type { TrendMetric } from './components/TrendChart'
import { TwinViewport, type FocusRequest } from './components/TwinViewport'
import {
  assessHealth,
  buildEquipmentRegistry,
  deriveAlarms,
  deriveEquipmentOperatingState,
  deriveVisualState,
  findEquipment,
  TWIN_ASSET_ID,
} from './model/equipment'
import { scenarioLabel } from './model/comparison'
import { qualityLabel, type QualityLevel } from './model/quality'
import {
  advanceTimeline,
  createTimeline,
  resetTimeline,
  seekTimeline,
  setPlaybackSpeed,
  togglePlayback,
  type TimelineState,
} from './model/timeline'
import { interpolateTrajectory, nearestTrajectoryPoint, trajectoryDuration } from './model/telemetryMapping'
import type { CameraPreset, SceneEquipmentState, SceneMetrics } from './scene/types'

const TrendChart = lazy(() =>
  import('./components/TrendChart').then((module) => ({ default: module.TrendChart })),
)

type WorkspaceTab = 'workspace' | 'comparison' | 'measured' | 'model'

const TABS: Array<{ id: WorkspaceTab; label: string }> = [
  { id: 'workspace', label: '3D workspace' },
  { id: 'comparison', label: 'Scenario comparison' },
  { id: 'measured', label: 'Measured replay' },
  { id: 'model', label: 'Model validation' },
]

const CAMERA_PRESETS: Array<{ id: CameraPreset; label: string }> = [
  { id: 'overview', label: 'Overview' },
  { id: 'compressor', label: 'Compressor' },
  { id: 'reservoir', label: 'Reservoir' },
  { id: 'pipeline', label: 'Pipeline' },
  { id: 'panel', label: 'Panel' },
]

/**
 * Digital Twin 3D workspace.
 *
 * The workspace is a presentation layer over the existing read-only twin API. It never computes
 * authoritative simulation results, never writes to equipment and never labels a simulated value as
 * measured. Three.js is loaded lazily; a schematic fallback keeps the workspace usable without
 * WebGL.
 */
export function DigitalTwinWorkspace() {
  const me = useMe()
  const permissions = useMemo(
    () => new Set(me.data?.data.permissions ?? []),
    [me.data],
  )
  const canRead = permissions.has('asset:read')
  const canReadAnomaly = permissions.has('anomaly:read')

  const assetQuery = useGetAsset(TWIN_ASSET_ID, { query: { enabled: canRead } })
  const modelQuery = useGetTwinModel(
    { asset_id: TWIN_ASSET_ID },
    { query: { enabled: canRead, retry: 0 } },
  )

  const asset = assetQuery.data?.status === 200 ? assetQuery.data.data.passport : undefined
  const model = modelQuery.data?.status === 200 ? modelQuery.data.data : null
  const registry = useMemo(() => buildEquipmentRegistry(asset), [asset])

  const [selectedId, setSelectedId] = useState<string | null>(TWIN_ASSET_ID)
  const [scenario, setScenario] = useState<TwinSimulationRequestScenario>('leak')
  const [params, setParams] = useState<TwinRunParams>(DEFAULT_RUN_PARAMS)
  const [runs, setRuns] = useState<import('./model/types').TwinRunPair | null>(null)
  const [runStatus, setRunStatus] = useState<RunStatus>('idle')
  const [runError, setRunError] = useState<string | null>(null)
  const [lastRunScenario, setLastRunScenario] =
    useState<TwinSimulationRequestScenario | null>(null)
  const [timeline, setTimeline] = useState<TimelineState>(createTimeline)
  const [cameraPreset, setCameraPreset] = useState<CameraPreset>('overview')
  const [quality, setQuality] = useState<QualityLevel>('high')
  const [metrics, setMetrics] = useState<SceneMetrics | null>(null)
  const [renderMode, setRenderMode] = useState<'checking' | 'webgl' | 'schematic'>('checking')
  const [focusRequest, setFocusRequest] = useState<FocusRequest>({
    equipmentId: null,
    nonce: 0,
  })
  const [tab, setTab] = useState<WorkspaceTab>('workspace')
  const [trendMetric, setTrendMetric] = useState<TrendMetric>('pressure')
  const [showEquipment, setShowEquipment] = useState(false)
  const [showInspector, setShowInspector] = useState(false)

  const anomalyModelQuery = useAnomalyModel({
    query: {
      enabled: canRead && canReadAnomaly && tab === 'measured',
      retry: 0,
    },
  })
  const anomalyModel =
    anomalyModelQuery.data?.status === 200 ? anomalyModelQuery.data.data : null
  const replayMutation = useMutation({
    mutationFn: (range: MeasuredReplayRange) =>
      fetchMeasuredReplay({ start: range.start, end: range.end }),
  })
  const { mutate: loadMeasuredReplay, reset: resetMeasuredReplay } = replayMutation

  const handleMeasuredReplay = useCallback(
    (range: MeasuredReplayRange) => {
      resetMeasuredReplay()
      loadMeasuredReplay(range)
    },
    [loadMeasuredReplay, resetMeasuredReplay],
  )

  const abortRef = useRef<AbortController | null>(null)
  const autoRunRef = useRef(false)

  const runSimulation = useCallback(
    async (nextScenario: TwinSimulationRequestScenario, nextParams: TwinRunParams) => {
      abortRef.current?.abort()
      const controller = new AbortController()
      abortRef.current = controller
      setRunStatus('loading')
      setRunError(null)
      try {
        const request = toSimulationRequest(TWIN_ASSET_ID, nextScenario, nextParams)
        const pair = await runScenarioPair(request, controller.signal)
        if (controller.signal.aborted) return
        setRuns(pair)
        setLastRunScenario(nextScenario)
        setRunStatus('success')
        setTimeline({ ...createTimeline(), playing: true })
      } catch (error) {
        if (controller.signal.aborted) return
        setRunStatus('error')
        setRunError(describeApiError(error))
      }
    },
    [],
  )

  useEffect(() => {
    if (!canRead || autoRunRef.current || model === null) return
    autoRunRef.current = true
    void runSimulation('leak', DEFAULT_RUN_PARAMS)
  }, [canRead, model, runSimulation])

  useEffect(() => {
    return () => abortRef.current?.abort()
  }, [])

  const activeResponse = runs?.scenario ?? null
  const baselineResponse = runs?.baseline ?? null
  const trajectory = activeResponse?.trajectory ?? []
  const duration = trajectoryDuration(trajectory)

  const visualPoint = useMemo(
    () => interpolateTrajectory(trajectory, timeline.minute),
    [trajectory, timeline.minute],
  )
  const inspectionPoint = useMemo(
    () => nearestTrajectoryPoint(trajectory, timeline.minute),
    [trajectory, timeline.minute],
  )
  const visualState = useMemo(
    () => deriveVisualState(visualPoint, activeResponse),
    [visualPoint, activeResponse],
  )
  const health = useMemo(
    () => assessHealth(inspectionPoint, activeResponse),
    [inspectionPoint, activeResponse],
  )
  const alarms = useMemo(
    () => deriveAlarms(inspectionPoint, activeResponse),
    [inspectionPoint, activeResponse],
  )

  const states = useMemo(() => {
    const map = new Map<string, SceneEquipmentState>()
    for (const entity of registry) {
      map.set(entity.id, {
        id: entity.id,
        operatingState: deriveEquipmentOperatingState(
          entity,
          inspectionPoint,
          activeResponse,
          runStatus,
        ),
        health: health.status,
        visual: visualState,
      })
    }
    return map
  }, [registry, inspectionPoint, activeResponse, runStatus, health.status, visualState])

  const selectedEntity = useMemo(
    () => findEquipment(registry, selectedId),
    [registry, selectedId],
  )

  useEffect(() => {
    if (!timeline.playing || duration <= 0) return
    const interval = window.setInterval(() => {
      setTimeline((current) => advanceTimeline(current, 0.1, duration))
    }, 100)
    return () => window.clearInterval(interval)
  }, [timeline.playing, duration])

  useEffect(() => {
    if (timeline.minute > duration) {
      setTimeline((current) => seekTimeline(current, duration, duration))
    }
  }, [duration, timeline.minute])

  const handleRun = useCallback(() => {
    void runSimulation(scenario, params)
  }, [runSimulation, scenario, params])

  const handleCancel = useCallback(() => {
    abortRef.current?.abort()
    setRunError(null)
    setRunStatus(runs ? 'success' : 'idle')
  }, [runs])

  const handleSelect = useCallback((equipmentId: string | null) => {
    setSelectedId(equipmentId)
    setShowInspector(true)
  }, [])

  const focusEquipment = useCallback(
    (equipmentId: string | null) => {
      setSelectedId(equipmentId)
      setFocusRequest((current) => ({ equipmentId, nonce: current.nonce + 1 }))
      setCameraPreset(presetForEquipment(registry, equipmentId))
      setShowInspector(true)
    },
    [registry],
  )

  const handleSeek = useCallback(
    (minute: number) => setTimeline((current) => seekTimeline(current, minute, duration)),
    [duration],
  )
  const handleToggle = useCallback(
    () => setTimeline((current) => togglePlayback(current, duration)),
    [duration],
  )
  const handleReset = useCallback(() => setTimeline((current) => resetTimeline(current)), [])
  const handleSpeed = useCallback(
    (speed: number) => setTimeline((current) => setPlaybackSpeed(current, speed)),
    [],
  )

  if (me.isLoading) {
    return (
      <main className="mx-auto max-w-5xl p-6">
        <p role="status" className="text-sm text-muted">
          Checking permissions…
        </p>
      </main>
    )
  }

  if (me.isError) {
    return (
      <main className="mx-auto max-w-5xl p-6">
        <h1 className="text-xl font-semibold">Digital Twin unavailable</h1>
        <p role="alert" className="mt-2 text-sm text-critical">
          {describeApiError(me.error)}
        </p>
      </main>
    )
  }

  if (!canRead) {
    return (
      <main className="mx-auto max-w-5xl p-6">
        <h1 className="text-xl font-semibold">Digital Twin requires asset:read</h1>
        <p className="mt-2 text-sm text-muted">
          Your identity can open the platform but is not authorized to read asset or twin data.
          Ask an administrator to grant <code className="font-mono">asset:read</code> for this asset.
        </p>
      </main>
    )
  }

  return (
    <main className="mx-auto flex max-w-[1600px] flex-col gap-3 p-3 sm:p-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-[10px] uppercase tracking-[0.18em] text-muted">
            QORVEXA · Digital Twin
          </p>
          <h1 className="mt-0.5 text-xl font-semibold tracking-tight sm:text-2xl">
            3D industrial workspace
          </h1>
          <p className="mt-0.5 text-xs text-muted">
            {asset?.name ?? 'MetroPT-3 APU compressor package'} · physics-informed advisory twin
          </p>
        </div>
        <div className="flex flex-col items-end gap-1">
          <div className="flex flex-wrap items-center justify-end gap-1.5">
            <ProvenanceBadge source={tab === 'measured' ? 'measured' : 'simulated'} />
            <span className="rounded border border-border bg-panel px-2 py-0.5 font-mono text-[10px] text-muted">
              {model?.model_version ?? 'model unavailable'}
            </span>
            {model ? (
              <span className="rounded border border-border bg-panel px-2 py-0.5 font-mono text-[10px] text-muted">
                validated horizon {model.validation.max_supported_closed_loop_horizon_minutes} min
              </span>
            ) : null}
          </div>
          <PerformanceHud
            metrics={metrics}
            quality={quality}
            fallback={renderMode === 'schematic'}
          />
        </div>
      </header>

      <div
        role="tablist"
        aria-label="Digital Twin views"
        className="flex flex-wrap gap-1 border-b border-border pb-1"
      >
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={tab === item.id}
            onClick={() => setTab(item.id)}
            className={`rounded-t px-3 py-1.5 text-xs ${
              tab === item.id
                ? 'border-b-2 border-accent bg-accent/5 text-ink'
                : 'text-muted hover:bg-panel hover:text-ink'
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>

      {modelQuery.isError ? (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded border border-warn/40 bg-warn/10 px-3 py-2 text-xs text-warn">
          <p>
            Calibrated twin model unavailable: {describeApiError(modelQuery.error)}. The scene is
            shown offline; no simulation can run until calibration data is available.
          </p>
          <button
            type="button"
            onClick={() => void modelQuery.refetch()}
            className="rounded border border-warn/50 px-2 py-1 text-[10px] hover:bg-warn/10"
          >
            Retry
          </button>
        </div>
      ) : null}

      {assetQuery.isError ? (
        <p className="rounded border border-border bg-panel/50 px-3 py-2 text-[10px] text-muted">
          Asset passport unavailable ({describeApiError(assetQuery.error)}). Equipment labels use
          the built-in APU registry.
        </p>
      ) : null}

      {tab === 'workspace' ? (
        <div className="grid gap-3 lg:grid-cols-[16rem_minmax(0,1fr)_21rem]">
          <aside
            className={`${showEquipment ? 'block' : 'hidden'} min-h-0 flex-col gap-4 lg:flex`}
            aria-label="Equipment and simulation"
          >
            <div className="rounded-lg border border-border bg-panel/40 p-3">
              <EquipmentTree
                registry={registry}
                states={states}
                selectedId={selectedId}
                onSelect={handleSelect}
                onFocus={focusEquipment}
              />
            </div>
            <div className="rounded-lg border border-border bg-panel/40 p-3">
              <SimulationPanel
                scenario={scenario}
                params={params}
                status={runStatus}
                error={runError}
                lastRunScenario={lastRunScenario}
                horizonSupported={activeResponse?.horizon_supported ?? null}
                onScenarioChange={setScenario}
                onParamsChange={setParams}
                onRun={handleRun}
                onCancel={handleCancel}
              />
            </div>
          </aside>

          <div className="flex min-w-0 flex-col gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[10px] uppercase tracking-wide text-muted">Camera</span>
              {CAMERA_PRESETS.map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => focusEquipment(presetToEquipmentId(registry, preset.id))}
                  className={`rounded border px-2 py-0.5 text-[10px] ${
                    cameraPreset === preset.id
                      ? 'border-accent bg-accent/10 text-ink'
                      : 'border-border text-muted hover:text-ink'
                  }`}
                >
                  {preset.label}
                </button>
              ))}
              <button
                type="button"
                onClick={() => setQuality((current) => nextQuality(current))}
                className="rounded border border-border px-2 py-0.5 text-[10px] text-muted hover:text-ink"
                title="Cycle rendering quality; the engine also adapts automatically from frame rate"
              >
                Quality: {qualityLabel(quality)}
              </button>
              <div className="ml-auto flex gap-1.5 lg:hidden">
                <button
                  type="button"
                  aria-expanded={showEquipment}
                  onClick={() => setShowEquipment((current) => !current)}
                  className="rounded border border-border px-2 py-0.5 text-[10px] text-muted hover:text-ink"
                >
                  Equipment
                </button>
                <button
                  type="button"
                  aria-expanded={showInspector}
                  onClick={() => setShowInspector((current) => !current)}
                  className="rounded border border-border px-2 py-0.5 text-[10px] text-muted hover:text-ink"
                >
                  Inspector
                </button>
              </div>
            </div>

            <div className="h-[470px] w-full sm:h-[520px] xl:h-[600px]">
              <TwinViewport
                registry={registry}
                states={states}
                selectedId={selectedId}
                focusRequest={focusRequest}
                quality={quality}
                onSelect={handleSelect}
                onMetrics={setMetrics}
                onModeChange={setRenderMode}
              />
            </div>

            <TimelineBar
              timeline={timeline}
              durationMinutes={duration}
              onToggle={handleToggle}
              onReset={handleReset}
              onSeek={handleSeek}
              onSpeed={handleSpeed}
            />

            {runStatus === 'loading' ? (
              <p role="status" className="text-[10px] text-accent">
                Running baseline + selected scenario through the backend physics twin…
              </p>
            ) : null}
            {runStatus === 'success' && runs ? (
              <p className="text-[10px] text-muted">
                Showing <span className="text-ink">{scenarioLabel(runs.scenario.scenario)}</span> ·{' '}
                {runs.scenario.trajectory.length} recorded samples ·{' '}
                {runs.scenario.horizon_supported ? 'horizon supported' : 'horizon beyond validated range'}
              </p>
            ) : null}
            {runStatus === 'idle' && runs === null ? (
              <p className="text-[10px] text-muted">
                No rollout loaded. Choose a scenario and run the backend twin; the 3D scene stays
                offline until an authoritative result arrives.
              </p>
            ) : null}
            {runError ? (
              <p role="alert" className="rounded border border-critical/40 bg-critical/10 px-2 py-1.5 text-[10px] text-critical">
                {runError}
              </p>
            ) : null}
          </div>

          <aside
            className={`${showInspector ? 'block' : 'hidden'} min-h-0 rounded-lg border border-border bg-panel/40 p-3 lg:block`}
            aria-label="Equipment inspector"
          >
            <InspectorPanel
              entity={selectedEntity}
              point={inspectionPoint}
              response={activeResponse}
              health={health}
              alarms={alarms}
              asset={asset}
              trajectory={trajectory}
            />
          </aside>
        </div>
      ) : null}

      {tab === 'comparison' ? (
        <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          {runs && baselineResponse ? (
            <>
              <ScenarioComparison baseline={runs.baseline} scenario={runs.scenario} />
              <Suspense
                fallback={
                  <div className="rounded-lg border border-border bg-panel/40 p-4 text-xs text-muted">
                    Loading trajectory chart…
                  </div>
                }
              >
                <TrendChart
                  baseline={runs.baseline}
                  scenario={runs.scenario}
                  metric={trendMetric}
                  activeMinute={timeline.minute}
                  onMetricChange={setTrendMetric}
                />
              </Suspense>
            </>
          ) : (
            <EmptyRunState onRun={handleRun} />
          )}
        </div>
      ) : null}

      {tab === 'measured' ? (
        <MeasuredReplayPanel
          canRead={canReadAnomaly}
          model={anomalyModel}
          modelLoading={anomalyModelQuery.isPending}
          modelError={
            anomalyModelQuery.isError ? describeApiError(anomalyModelQuery.error) : null
          }
          replay={replayMutation.data ?? null}
          replayLoading={replayMutation.isPending}
          replayError={
            replayMutation.isError ? describeApiError(replayMutation.error) : null
          }
          onLoad={handleMeasuredReplay}
        />
      ) : null}

      {tab === 'model' ? (
        <div className="space-y-3">
          <p className="rounded border border-border bg-panel/50 px-3 py-2 text-[10px] text-muted">
            The existing validated model and simulation workflow is preserved here. The 3D workspace
            is additive and consumes the same read-only contracts.
          </p>
          <DigitalTwinLab />
        </div>
      ) : null}
    </main>
  )
}

function EmptyRunState({ onRun }: { onRun: () => void }) {
  return (
    <section className="rounded-lg border border-border bg-panel/40 p-4">
      <h2 className="text-sm font-semibold text-ink">No scenario results yet</h2>
      <p className="mt-1 text-xs leading-relaxed text-muted">
        Run the baseline and a counterfactual scenario to see KPI deltas and trajectory overlays.
        Results are simulated projections, not measurements.
      </p>
      <button
        type="button"
        onClick={onRun}
        className="mt-3 rounded bg-accent px-3 py-1.5 text-xs font-medium text-white hover:bg-accent/90"
      >
        Run baseline + scenario
      </button>
    </section>
  )
}

function presetForEquipment(
  registry: ReturnType<typeof buildEquipmentRegistry>,
  equipmentId: string | null,
): CameraPreset {
  if (equipmentId === null) return 'overview'
  const entity = findEquipment(registry, equipmentId)
  if (!entity?.parentId) return 'overview'
  if (entity.kind === 'reservoir') return 'reservoir'
  if (entity.kind === 'pipeline' || entity.kind === 'valve') return 'pipeline'
  if (entity.kind === 'control_panel') return 'panel'
  if (entity.kind === 'compressor' || entity.kind === 'motor' || entity.kind === 'cooler') {
    return 'compressor'
  }
  return 'overview'
}

function presetToEquipmentId(
  registry: ReturnType<typeof buildEquipmentRegistry>,
  preset: CameraPreset,
): string | null {
  if (preset === 'overview') return null
  const kind =
    preset === 'compressor'
      ? 'compressor'
      : preset === 'reservoir'
        ? 'reservoir'
        : preset === 'pipeline'
          ? 'pipeline'
          : 'control_panel'
  const entity = registry.find((candidate) => candidate.kind === kind && candidate.parentId)
  return entity?.id ?? null
}

function nextQuality(current: QualityLevel): QualityLevel {
  if (current === 'high') return 'balanced'
  if (current === 'balanced') return 'low'
  return 'high'
}
