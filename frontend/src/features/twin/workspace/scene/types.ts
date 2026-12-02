import type { HealthStatus, OperatingState, VisualState } from '../model/types'

export type CameraPreset = 'overview' | 'compressor' | 'reservoir' | 'pipeline' | 'panel'

export interface SceneEquipmentState {
  id: string
  operatingState: OperatingState
  health: HealthStatus
  visual: VisualState | null
}

export interface SceneMetrics {
  fps: number
  drawCalls: number
  triangles: number
  geometries: number
  textures: number
  programs: number
}

export interface SceneCallbacks {
  onSelect: (equipmentId: string | null) => void
  onMetrics: (metrics: SceneMetrics) => void
  onReady: () => void
}

export interface SceneHandle {
  setStates: (states: SceneEquipmentState[]) => void
  select: (equipmentId: string | null) => void
  focus: (equipmentId: string | null) => void
  setCameraPreset: (preset: CameraPreset) => void
  setQuality: (quality: import('../model/quality').QualityLevel) => void
  dispose: () => void
}
