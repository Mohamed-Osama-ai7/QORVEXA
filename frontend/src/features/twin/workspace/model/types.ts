import type {
  TwinModelResponse,
  TwinSimulationResponse,
  TwinTrajectoryPoint,
} from '../../../../api/generated/model'

/**
 * Provenance of a value shown in the Digital Twin workspace.
 *
 * `measured` is reserved for values that came from a real telemetry contract. The 3D viewport and
 * scenario comparison only consume calibrated model parameters and counterfactual rollouts, so
 * those values are labelled `simulated`. Recorded telemetry-derived anomaly replay is isolated in
 * its own tab and is never mixed into the 3D scene.
 */
export type DataProvenance = 'measured' | 'estimated' | 'simulated' | 'predicted' | 'unavailable'

export type EquipmentKind =
  | 'compressor'
  | 'motor'
  | 'reservoir'
  | 'pipeline'
  | 'valve'
  | 'cooler'
  | 'control_panel'
  | 'pump'

export type ConnectivityState = 'connected' | 'model_only' | 'not_connected'

export type OperatingState =
  | 'running'
  | 'idle'
  | 'warning'
  | 'critical'
  | 'offline'
  | 'maintenance'
  | 'simulating'

export type HealthStatus = 'nominal' | 'attention' | 'critical' | 'unknown'

export type AlarmSeverity = 'info' | 'warning' | 'critical'

export interface Alarm {
  id: string
  severity: AlarmSeverity
  label: string
  detail: string
  source: DataProvenance
}

export interface TelemetryBinding {
  /** Stable channel key used by the UI and the 3D state adapter. */
  channel: string
  label: string
  unit: string
  source: DataProvenance
  available: boolean
  /** Why a value is unavailable. Required when `available` is false. */
  unavailableReason?: string
  /** True when the value is derived from another simulated value (e.g. pressure drop). */
  derived?: boolean
}

export interface EquipmentEntity {
  /** Stable asset-scoped equipment id, never a display name or array position. */
  id: string
  assetId: string
  name: string
  kind: EquipmentKind
  /** Stable id of the corresponding node in the 3D scene / asset manifest. */
  sceneNodeId: string
  parentId?: string
  /** Reference to the backend model or passport section that describes this entity. */
  modelRef: string
  connectivity: ConnectivityState
  description: string
  telemetry: TelemetryBinding[]
  /** Sensor ids from the backend asset passport that belong to this entity. */
  sensorIds: string[]
}

/**
 * Visual-only state derived from a backend trajectory point. These values drive animation; they
 * are not additional measurements and must not be presented as such.
 */
export interface VisualState {
  pressureBar: number
  reservoirBar: number
  oilTempC: number
  loadDuty: number
  motorLoaded: boolean
  lpsActive: boolean
  regime: string
  /** Normalized 0..1 drive speed for the rotor/fan animation. */
  driveSpeed: number
  /** Normalized 0..1 flow animation strength, derived from pressure differential. */
  flow: number
  /** Normalized 0..1 heat glow, derived from oil temperature. */
  heat: number
  /** Normalized 0..1 visual vibration proxy, derived from load and LPS state. */
  vibration: number
  /** Normalized 0..1 alarm beacon intensity. */
  alarm: number
}

export interface HealthAssessment {
  status: HealthStatus
  score: number
  reasons: string[]
}

export interface TwinRunPair {
  baseline: TwinSimulationResponse
  scenario: TwinSimulationResponse
}

export interface TwinWorkspaceData {
  model: TwinModelResponse | null
  runs: TwinRunPair | null
}

export type TwinTrajectory = TwinTrajectoryPoint[]
