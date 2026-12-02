import { useEffect, useMemo, useRef, useState } from 'react'
import type { EquipmentEntity } from '../model/types'
import type { QualityLevel } from '../model/quality'
import type { SceneEquipmentState, SceneHandle, SceneMetrics } from '../scene/types'
import { supportsWebGL } from '../scene/webgl'
import { SchematicFallback } from './SchematicFallback'

export interface FocusRequest {
  equipmentId: string | null
  nonce: number
}

export interface TwinViewportProps {
  registry: EquipmentEntity[]
  states: Map<string, SceneEquipmentState>
  selectedId: string | null
  focusRequest: FocusRequest
  quality: QualityLevel
  onSelect: (equipmentId: string | null) => void
  onMetrics: (metrics: SceneMetrics) => void
  onModeChange?: (mode: 'webgl' | 'schematic') => void
}

/**
 * React boundary around the imperative Three.js engine.
 *
 * Three.js is loaded only after a WebGL context check, so the initial twin chunk stays small and
 * non-WebGL environments get the accessible schematic fallback instead of a broken canvas.
 */
export function TwinViewport({
  registry,
  states,
  selectedId,
  focusRequest,
  quality,
  onSelect,
  onMetrics,
  onModeChange,
}: TwinViewportProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const managerRef = useRef<SceneHandle | null>(null)
  const onSelectRef = useRef(onSelect)
  const onMetricsRef = useRef(onMetrics)
  const onModeChangeRef = useRef(onModeChange)
  const registryRef = useRef(registry)
  const [webgl, setWebgl] = useState<boolean | null>(null)
  const [ready, setReady] = useState(false)

  onSelectRef.current = onSelect
  onMetricsRef.current = onMetrics
  onModeChangeRef.current = onModeChange
  registryRef.current = registry

  const sceneStates = useMemo<SceneEquipmentState[]>(
    () =>
      registry.map((entity) => {
        const state = states.get(entity.id)
        return {
          id: entity.sceneNodeId,
          operatingState: state?.operatingState ?? 'offline',
          health: state?.health ?? 'unknown',
          visual: state?.visual ?? null,
        }
      }),
    [registry, states],
  )

  const selectedSceneNode = useMemo(
    () => registry.find((entity) => entity.id === selectedId)?.sceneNodeId ?? null,
    [registry, selectedId],
  )

  useEffect(() => {
    const container = containerRef.current
    if (!container) return
    if (!supportsWebGL()) {
      setWebgl(false)
      onModeChangeRef.current?.('schematic')
      return
    }
    setWebgl(true)
    onModeChangeRef.current?.('webgl')
    let cancelled = false
    let manager: SceneHandle | null = null
    const labels = Object.fromEntries(registry.map((entity) => [entity.sceneNodeId, entity.name]))

    void import('../scene/SceneManager')
      .then(({ SceneManager }) => {
        if (cancelled) return
        manager = new SceneManager(
          container,
          {
            onSelect: (sceneNodeId) => {
              const entity = registryRef.current.find(
                (candidate) => candidate.sceneNodeId === sceneNodeId,
              )
              onSelectRef.current(entity?.id ?? null)
            },
            onMetrics: (metrics) => onMetricsRef.current(metrics),
            onReady: () => setReady(true),
          },
          labels,
        )
        managerRef.current = manager
      })
      .catch(() => {
        if (!cancelled) {
          setWebgl(false)
          onModeChangeRef.current?.('schematic')
        }
      })

    return () => {
      cancelled = true
      manager?.dispose()
      managerRef.current = null
      setReady(false)
    }
  }, [registry])

  useEffect(() => {
    if (!ready) return
    managerRef.current?.setStates(sceneStates)
  }, [sceneStates, ready])

  useEffect(() => {
    if (!ready) return
    managerRef.current?.select(selectedSceneNode)
  }, [selectedSceneNode, ready])

  useEffect(() => {
    if (!ready) return
    const sceneNodeId =
      registry.find((entity) => entity.id === focusRequest.equipmentId)?.sceneNodeId ?? null
    managerRef.current?.focus(sceneNodeId)
  }, [focusRequest, registry, ready])

  useEffect(() => {
    if (!ready) return
    managerRef.current?.setQuality(quality)
  }, [quality, ready])

  if (webgl === false) {
    return (
      <SchematicFallback
        registry={registry}
        states={states}
        selectedId={selectedId}
        onSelect={onSelect}
      />
    )
  }

  return (
    <div className="relative h-full min-h-[360px] w-full overflow-hidden rounded-lg border border-border bg-surface">
      <div
        ref={containerRef}
        data-testid="twin-viewport"
        className="h-full min-h-[360px] w-full"
        aria-busy={!ready}
      />
      {webgl === null || !ready ? (
        <div className="absolute inset-0 flex items-center justify-center bg-surface/90">
          <p role="status" className="text-sm text-muted">
            {webgl === null ? 'Checking WebGL support…' : 'Initialising 3D engine…'}
          </p>
        </div>
      ) : null}
      <div className="pointer-events-none absolute bottom-2 left-2 rounded border border-border/80 bg-panel/80 px-2 py-1 text-[10px] text-muted backdrop-blur-sm">
        Drag to orbit · Scroll to zoom · Click equipment to inspect
      </div>
    </div>
  )
}
