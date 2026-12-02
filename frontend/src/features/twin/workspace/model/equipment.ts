import type {
  AssetPassport,
  TwinSimulationResponse,
  TwinTrajectoryPoint,
} from '../../../../api/generated/model'
import type {
  Alarm,
  EquipmentEntity,
  HealthAssessment,
  OperatingState,
  TelemetryBinding,
} from './types'

export const TWIN_ASSET_ID = 'metropt3-apu-1'

const SIMULATED: TelemetryBinding['source'] = 'simulated'

function unavailable(
  channel: string,
  label: string,
  unit: string,
  reason: string,
): TelemetryBinding {
  return {
    channel,
    label,
    unit,
    source: 'unavailable',
    available: false,
    unavailableReason: reason,
  }
}

function simulated(
  channel: string,
  label: string,
  unit: string,
  derived = false,
): TelemetryBinding {
  return { channel, label, unit, source: SIMULATED, available: true, ...(derived ? { derived } : {}) }
}

/**
 * Logical equipment decomposition of the single backend-registered MetroPT-3 APU asset.
 *
 * The backend currently registers one physical asset (`metropt3-apu-1`). These entities are
 * stable, asset-scoped component identities for navigation, 3D binding and inspection. They do
 * not claim to be separately metered machines. Adding another physical asset requires a backend
 * passport and a registry entry; the scene builders and data adapter already support the generic
 * equipment kinds.
 */
export function buildEquipmentRegistry(asset?: AssetPassport): EquipmentEntity[] {
  const assetId = asset?.asset_id ?? TWIN_ASSET_ID
  const sensorIds = new Set(asset?.sensors.map((sensor) => sensor.sensor_id) ?? [])
  const sensors = (...ids: string[]) => ids.filter((id) => sensorIds.has(id))

  return [
    {
      id: assetId,
      assetId,
      name: asset?.name ?? 'MetroPT-3 APU compressor package',
      kind: 'compressor',
      sceneNodeId: 'apu-package',
      modelRef: 'asset_passport + twin.model_overview',
      connectivity: 'model_only',
      description:
        'Air production unit (APU) compressor package. The backend registers this as one physical asset; component identities below are logical navigation nodes.',
      telemetry: [
        simulated('pressure.tp3', 'Panel pressure TP3', 'bar'),
        simulated('pressure.reservoirs', 'Reservoir pressure', 'bar'),
        simulated('load.duty', 'Load duty', 'fraction'),
        simulated('regime', 'Operating regime', 'state'),
      ],
      sensorIds: sensors('TP2', 'TP3', 'Motor_current', 'COMP'),
    },
    {
      id: `${assetId}.compressor`,
      assetId,
      parentId: assetId,
      name: 'Screw compressor stage',
      kind: 'compressor',
      sceneNodeId: 'compressor',
      modelRef: 'twin.physics.CompressorReservoirTwin',
      connectivity: 'model_only',
      description:
        'Compression stage modelled by the calibrated mass-balance and governor ODE. No independent compressor-level telemetry feed is connected.',
      telemetry: [
        simulated('pressure.tp3', 'Discharge pressure TP3', 'bar'),
        simulated('load.duty', 'Rolling load duty', 'fraction'),
        simulated('regime', 'Operating regime', 'state'),
        unavailable('motor.rpm', 'Motor speed', 'rpm', 'No RPM channel exists in the twin API contract.'),
      ],
      sensorIds: sensors('TP2', 'TP3', 'Motor_current', 'COMP'),
    },
    {
      id: `${assetId}.motor`,
      assetId,
      parentId: assetId,
      name: 'Drive motor',
      kind: 'motor',
      sceneNodeId: 'motor',
      modelRef: 'twin.trajectory.motor_loaded',
      connectivity: 'model_only',
      description:
        'Drive motor. The API exposes a boolean loaded state and a rolling duty fraction; it does not expose RPM, current or winding temperature.',
      telemetry: [
        simulated('motor.loaded', 'Loaded state', 'state'),
        simulated('load.duty', 'Load duty', 'fraction'),
        unavailable('motor.rpm', 'Speed', 'rpm', 'Not exposed by the twin API.'),
        unavailable('motor.current', 'Current', 'A', 'Not exposed by the twin API.'),
        unavailable('motor.temperature', 'Winding temperature', 'degC', 'Not exposed by the twin API.'),
      ],
      sensorIds: sensors('Motor_current', 'COMP'),
    },
    {
      id: `${assetId}.reservoir`,
      assetId,
      parentId: assetId,
      name: 'Air reservoir',
      kind: 'reservoir',
      sceneNodeId: 'reservoir',
      modelRef: 'twin.trajectory.reservoirs_bar',
      connectivity: 'model_only',
      description:
        'Downstream reservoir pressure state. Vessel volume is explicitly unidentifiable in the calibrated model and is shown as a model limitation.',
      telemetry: [
        simulated('pressure.reservoirs', 'Reservoir pressure', 'bar'),
        simulated('pressure.tp3', 'Panel pressure TP3', 'bar'),
        unavailable('flow.rate', 'Flow rate', 'm3/min', 'No flow channel exists in the twin API contract.'),
      ],
      sensorIds: sensors('Reservoirs', 'TP3', 'Pressure_switch'),
    },
    {
      id: `${assetId}.pipeline`,
      assetId,
      parentId: assetId,
      name: 'Supply pipeline',
      kind: 'pipeline',
      sceneNodeId: 'pipeline',
      modelRef: 'twin.trajectory pressure differential',
      connectivity: 'model_only',
      description:
        'Supply line between compressor discharge and reservoir. Pressure drop is derived from two simulated pressures and is labelled as derived.',
      telemetry: [
        simulated('pressure.drop', 'Derived pressure drop', 'bar', true),
        simulated('pressure.tp3', 'Upstream pressure', 'bar'),
        simulated('pressure.reservoirs', 'Downstream pressure', 'bar'),
        unavailable('flow.rate', 'Flow rate', 'm3/min', 'No flow channel exists in the twin API contract.'),
      ],
      sensorIds: sensors('TP3', 'Reservoirs', 'Caudal_impulses'),
    },
    {
      id: `${assetId}.valve`,
      assetId,
      parentId: assetId,
      name: 'LPS pressure switch / valve',
      kind: 'valve',
      sceneNodeId: 'valve',
      modelRef: 'twin.trajectory.lps_active',
      connectivity: 'model_only',
      description:
        'Low-pressure switch state. An active LPS indicates panel pressure below the 7.0 bar switch threshold in the simulated rollout.',
      telemetry: [
        simulated('lps.active', 'LPS active', 'state'),
        simulated('pressure.tp3', 'Panel pressure TP3', 'bar'),
      ],
      sensorIds: sensors('LPS', 'MPG', 'DV_pressure', 'DV_eletric'),
    },
    {
      id: `${assetId}.cooler`,
      assetId,
      parentId: assetId,
      name: 'Oil cooler',
      kind: 'cooler',
      sceneNodeId: 'cooler',
      modelRef: 'twin.trajectory.oil_temp_c',
      connectivity: 'model_only',
      description:
        'Oil temperature state from the first-order thermal model. Energy consumption is not exposed by the twin API.',
      telemetry: [
        simulated('oil.temperature', 'Oil temperature', 'degC'),
        unavailable('energy.consumption', 'Energy consumption', 'kWh', 'Not exposed by the twin API.'),
      ],
      sensorIds: sensors('Oil_temperature', 'Oil_level'),
    },
    {
      id: `${assetId}.panel`,
      assetId,
      parentId: assetId,
      name: 'Control & protection panel',
      kind: 'control_panel',
      sceneNodeId: 'panel',
      modelRef: 'twin.simulation.summary',
      connectivity: 'model_only',
      description:
        'Read-only advisory panel. It displays simulation completeness and constraint audit status; it never commands equipment.',
      telemetry: [
        simulated('horizon.supported', 'Validated horizon', 'state'),
        simulated('constraints.violations', 'Constraint violations', 'count'),
      ],
      sensorIds: sensors('Towers', 'DV_eletric'),
    },
  ]
}

export function findEquipment(
  registry: EquipmentEntity[],
  equipmentId: string | null,
): EquipmentEntity | undefined {
  if (equipmentId === null) return undefined
  return registry.find((entity) => entity.id === equipmentId)
}

export function deriveVisualState(
  point: TwinTrajectoryPoint | null,
  response: TwinSimulationResponse | null,
): import('./types').VisualState | null {
  if (point === null) return null
  const loadDuty = clamp01(point.rolling_duty)
  const pressureDrop = Math.max(0, point.tp3_bar - point.reservoirs_bar)
  return {
    pressureBar: point.tp3_bar,
    reservoirBar: point.reservoirs_bar,
    oilTempC: point.oil_temp_c,
    loadDuty,
    motorLoaded: point.motor_loaded,
    lpsActive: point.lps_active,
    regime: point.regime,
    driveSpeed: point.motor_loaded ? clamp01(0.35 + loadDuty * 0.65) : 0,
    flow: clamp01(pressureDrop / 1.5),
    heat: clamp01((point.oil_temp_c - 40) / 50),
    vibration: point.motor_loaded
      ? clamp01(0.08 + loadDuty * 0.45 + (point.lps_active ? 0.25 : 0))
      : 0,
    alarm: point.lps_active
      ? 1
      : response !== null && response.summary.constraint_violations > 0
        ? 0.75
        : loadDuty >= 0.7
          ? 0.4
          : 0,
  }
}

export function deriveEquipmentOperatingState(
  entity: EquipmentEntity,
  point: TwinTrajectoryPoint | null,
  response: TwinSimulationResponse | null,
  runStatus: 'idle' | 'loading' | 'success' | 'error',
): OperatingState {
  if (runStatus === 'loading') return 'simulating'
  if (point === null || response === null) return 'offline'

  const duty = clamp01(point.rolling_duty)
  switch (entity.kind) {
    case 'motor':
      if (!point.motor_loaded) return 'idle'
      return duty >= 0.7 ? 'warning' : 'running'
    case 'valve':
      return point.lps_active ? 'critical' : point.regime === 'loaded' ? 'running' : 'idle'
    case 'reservoir':
      if (point.lps_active) return 'critical'
      return point.reservoirs_bar < 7 ? 'warning' : 'running'
    case 'cooler':
      if (point.oil_temp_c >= 75) return 'critical'
      return point.oil_temp_c >= 65 ? 'warning' : 'running'
    case 'control_panel':
      if (response.summary.constraint_violations > 0) return 'warning'
      return response.horizon_supported ? 'running' : 'warning'
    case 'pipeline':
      if (point.lps_active) return 'critical'
      return point.regime === 'loaded' ? 'running' : 'idle'
    default:
      if (point.lps_active) return 'critical'
      if (duty >= 0.7) return 'warning'
      return point.motor_loaded ? 'running' : 'idle'
  }
}

export function assessHealth(
  point: TwinTrajectoryPoint | null,
  response: TwinSimulationResponse | null,
): HealthAssessment {
  if (point === null || response === null) {
    return { status: 'unknown', score: 0, reasons: ['No simulation result is loaded.'] }
  }

  let score = 100
  const reasons: string[] = []
  if (point.lps_active) {
    score -= 35
    reasons.push('LPS low-pressure switch is active in the simulated rollout.')
  }
  if (point.rolling_duty >= 0.7) {
    score -= 15
    reasons.push('Rolling load duty is at or above the 0.70 advisory threshold.')
  }
  if (point.oil_temp_c >= 75) {
    score -= 25
    reasons.push('Oil temperature is at or above the 75 degC visual attention threshold.')
  } else if (point.oil_temp_c >= 65) {
    score -= 10
    reasons.push('Oil temperature is above 65 degC.')
  }
  if (response.summary.constraint_violations > 0) {
    score -= Math.min(30, response.summary.constraint_violations * 10)
    reasons.push(`${response.summary.constraint_violations} simulated constraint violation(s).`)
  }
  if (!response.horizon_supported) {
    reasons.push('The requested horizon exceeds the validated closed-loop forecast horizon.')
  }

  const bounded = Math.max(0, Math.min(100, score))
  const status = bounded >= 80 ? 'nominal' : bounded >= 50 ? 'attention' : 'critical'
  return {
    status,
    score: bounded,
    reasons: reasons.length > 0 ? reasons : ['No active advisory condition in this rollout.'],
  }
}

export function deriveAlarms(
  point: TwinTrajectoryPoint | null,
  response: TwinSimulationResponse | null,
): Alarm[] {
  if (point === null || response === null) return []
  const alarms: Alarm[] = []
  if (point.lps_active) {
    alarms.push({
      id: 'lps-active',
      severity: 'critical',
      label: 'LPS low pressure',
      detail: `Panel pressure ${point.tp3_bar.toFixed(2)} bar is below the 7.0 bar LPS switch in this simulated projection.`,
      source: 'simulated',
    })
  }
  if (point.rolling_duty >= 0.7) {
    alarms.push({
      id: 'duty-high',
      severity: 'warning',
      label: 'High load duty',
      detail: `Rolling load duty ${point.rolling_duty.toFixed(2)} is above the 0.70 advisory threshold.`,
      source: 'simulated',
    })
  }
  if (point.oil_temp_c >= 75) {
    alarms.push({
      id: 'oil-high',
      severity: 'critical',
      label: 'Oil temperature high',
      detail: `Simulated oil temperature ${point.oil_temp_c.toFixed(1)} degC is at or above 75 degC.`,
      source: 'simulated',
    })
  } else if (point.oil_temp_c >= 65) {
    alarms.push({
      id: 'oil-elevated',
      severity: 'warning',
      label: 'Oil temperature elevated',
      detail: `Simulated oil temperature ${point.oil_temp_c.toFixed(1)} degC is above 65 degC.`,
      source: 'simulated',
    })
  }
  if (response.summary.constraint_violations > 0) {
    alarms.push({
      id: 'constraint-violation',
      severity: 'critical',
      label: 'Constraint violation',
      detail: `${response.summary.constraint_violations} simulated operating constraint violation(s) were recorded.`,
      source: 'simulated',
    })
  }
  if (!response.horizon_supported) {
    alarms.push({
      id: 'horizon-unsupported',
      severity: 'info',
      label: 'Forecast horizon unvalidated',
      detail:
        response.horizon_warning ??
        'The requested horizon exceeds the validated closed-loop forecast horizon.',
      source: 'simulated',
    })
  }
  return alarms
}

export type ChannelValue = number | string | boolean | null

export function readChannelValue(
  channel: string,
  point: TwinTrajectoryPoint | null,
  response: TwinSimulationResponse | null,
): ChannelValue {
  if (point === null) return null
  switch (channel) {
    case 'pressure.tp3':
      return point.tp3_bar
    case 'pressure.reservoirs':
      return point.reservoirs_bar
    case 'pressure.drop':
      return Math.max(0, point.tp3_bar - point.reservoirs_bar)
    case 'load.duty':
      return point.rolling_duty
    case 'regime':
      return point.regime
    case 'motor.loaded':
      return point.motor_loaded
    case 'lps.active':
      return point.lps_active
    case 'oil.temperature':
      return point.oil_temp_c
    case 'horizon.supported':
      return response?.horizon_supported ?? null
    case 'constraints.violations':
      return response?.summary.constraint_violations ?? null
    default:
      return null
  }
}

export function formatChannelValue(channel: string, value: ChannelValue): string {
  if (value === null) return 'Not available'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'string') {
    return value.length > 0 ? value.charAt(0).toUpperCase() + value.slice(1) : value
  }
  if (channel === 'load.duty') return `${value.toFixed(2)} (${Math.round(value * 100)}%)`
  if (channel === 'constraints.violations') return value.toFixed(0)
  if (channel.startsWith('pressure.')) return value.toFixed(2)
  if (channel === 'oil.temperature') return value.toFixed(1)
  return value.toFixed(2)
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0
  return Math.max(0, Math.min(1, value))
}
