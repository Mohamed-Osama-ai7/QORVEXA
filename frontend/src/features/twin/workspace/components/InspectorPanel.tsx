import type {
  AssetPassport,
  TwinSimulationResponse,
  TwinTrajectoryPoint,
} from '../../../../api/generated/model'
import type { Alarm, EquipmentEntity, HealthAssessment } from '../model/types'
import {
  formatChannelValue,
  readChannelValue,
} from '../model/equipment'
import { sampleTrajectory, trajectorySeries } from '../model/telemetryMapping'
import { ProvenanceBadge } from './ProvenanceBadge'
import { Sparkline } from './Sparkline'
import { StatusPill } from './StatusPill'

export interface InspectorPanelProps {
  entity?: EquipmentEntity
  point: TwinTrajectoryPoint | null
  response: TwinSimulationResponse | null
  health: HealthAssessment
  alarms: Alarm[]
  asset?: AssetPassport
  trajectory: TwinTrajectoryPoint[]
}

export function InspectorPanel({
  entity,
  point,
  response,
  health,
  alarms,
  asset,
  trajectory,
}: InspectorPanelProps) {
  if (!entity) {
    return (
      <section aria-label="Equipment inspector" className="rounded-lg border border-border bg-panel/40 p-4">
        <h2 className="text-sm font-semibold text-ink">Inspector</h2>
        <p className="mt-2 text-xs leading-relaxed text-muted">
          Select an equipment node in the tree or the 3D scene to inspect its supported channels,
          provenance, alarms and model reference.
        </p>
      </section>
    )
  }

  const sensors = asset?.sensors.filter((sensor) => entity.sensorIds.includes(sensor.sensor_id)) ?? []
  const sparkSeries = sparkSeriesFor(entity, trajectory)
  const healthColor =
    health.status === 'nominal'
      ? 'bg-ok'
      : health.status === 'attention'
        ? 'bg-warn'
        : health.status === 'critical'
          ? 'bg-critical'
          : 'bg-muted'

  return (
    <section aria-label="Equipment inspector" className="flex min-h-0 flex-col gap-4">
      <div>
        <div className="flex items-start justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-ink">{entity.name}</h2>
            <p className="mt-0.5 font-mono text-[10px] text-muted">{entity.id}</p>
          </div>
          <StatusPill state={stateForHealth(health)} />
        </div>
        <p className="mt-2 text-xs leading-relaxed text-muted">{entity.description}</p>
      </div>

      <div className="rounded border border-border bg-panel/50 p-3">
        <div className="flex items-center justify-between gap-2">
          <p className="text-[10px] uppercase tracking-wide text-muted">Advisory health</p>
          <p className="font-mono text-xs text-ink">{health.score}/100</p>
        </div>
        <div className="mt-2 h-1.5 overflow-hidden rounded bg-border">
          <div className={`h-full ${healthColor}`} style={{ width: `${health.score}%` }} />
        </div>
        <ul className="mt-2 space-y-1 text-[10px] leading-relaxed text-muted">
          {health.reasons.map((reason) => (
            <li key={reason}>· {reason}</li>
          ))}
        </ul>
      </div>

      <div>
        <h3 className="text-[10px] uppercase tracking-wide text-muted">Channels</h3>
        <div className="mt-2 divide-y divide-border rounded border border-border">
          {entity.telemetry.map((binding) => {
            const raw = binding.available
              ? readChannelValue(binding.channel, point, response)
              : null
            const display = binding.available
              ? formatChannelValue(binding.channel, raw)
              : 'Not available'
            return (
              <div key={binding.channel} className="px-2.5 py-2">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs text-ink">
                    {binding.label}
                    {binding.derived ? (
                      <span className="ml-1 rounded border border-accent/30 px-1 text-[9px] uppercase text-accent">
                        derived
                      </span>
                    ) : null}
                  </p>
                  <ProvenanceBadge source={binding.source} />
                </div>
                <p className={`mt-0.5 font-mono text-sm ${binding.available ? 'text-ink' : 'text-muted'}`}>
                  {display}
                  {binding.available &&
                  binding.unit !== 'state' &&
                  binding.unit !== 'count' &&
                  binding.unit !== 'fraction'
                    ? ` ${binding.unit}`
                    : ''}
                </p>
                {!binding.available && binding.unavailableReason ? (
                  <p className="mt-0.5 text-[10px] leading-relaxed text-muted">
                    {binding.unavailableReason}
                  </p>
                ) : null}
              </div>
            )
          })}
        </div>
      </div>

      {sparkSeries.values.length > 1 ? (
        <div>
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-[10px] uppercase tracking-wide text-muted">{sparkSeries.label}</h3>
            <ProvenanceBadge source="simulated" />
          </div>
          <div className="mt-1 rounded border border-border bg-surface px-2 py-1">
            <Sparkline values={sparkSeries.values} label={sparkSeries.label} color={sparkSeries.color} />
          </div>
          <p className="mt-1 text-[10px] text-muted">
            {sampleTrajectory(trajectory, 80).length} sampled points · not a measurement
          </p>
        </div>
      ) : null}

      <div>
        <h3 className="text-[10px] uppercase tracking-wide text-muted">Active advisories</h3>
        {alarms.length === 0 ? (
          <p className="mt-1 rounded border border-border px-2.5 py-2 text-xs text-muted">
            No advisory condition in the current simulated sample.
          </p>
        ) : (
          <ul className="mt-1 space-y-1">
            {alarms.map((alarm) => (
              <li
                key={alarm.id}
                className={`rounded border px-2.5 py-2 text-xs ${
                  alarm.severity === 'critical'
                    ? 'border-critical/40 bg-critical/10 text-critical'
                    : alarm.severity === 'warning'
                      ? 'border-warn/40 bg-warn/10 text-warn'
                      : 'border-border bg-surface text-muted'
                }`}
              >
                <p className="font-medium">{alarm.label}</p>
                <p className="mt-0.5 text-[10px] leading-relaxed opacity-90">{alarm.detail}</p>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div>
        <h3 className="text-[10px] uppercase tracking-wide text-muted">Sensor passport</h3>
        {sensors.length === 0 ? (
          <p className="mt-1 text-xs text-muted">
            No sensor passport entries are mapped to this logical component.
          </p>
        ) : (
          <ul className="mt-1 space-y-1">
            {sensors.map((sensor) => (
              <li key={sensor.sensor_id} className="rounded border border-border px-2.5 py-2">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs text-ink">{sensor.display_name}</p>
                  <span className="font-mono text-[10px] text-muted">{sensor.sensor_id}</span>
                </div>
                <p className="mt-0.5 text-[10px] text-muted">
                  {sensor.physical_role} · {sensor.unit} · range {sensor.valid_range[0]} to{' '}
                  {sensor.valid_range[1]}
                </p>
                <p className="mt-0.5 text-[10px] text-muted">Nominal: {sensor.nominal_envelope}</p>
                {sensor.unobservability_note ? (
                  <p className="mt-0.5 text-[10px] text-warn">{sensor.unobservability_note}</p>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="rounded border border-border bg-surface p-2.5 text-[10px] leading-relaxed text-muted">
        <p>
          <span className="text-ink">Model reference:</span>{' '}
          <code className="font-mono">{entity.modelRef}</code>
        </p>
        <p className="mt-1">
          <span className="text-ink">Connectivity:</span> {entity.connectivity.replace('_', ' ')}
        </p>
        <p className="mt-1 text-warn">
          No measured telemetry feed is connected to this workspace. Dynamic values are simulated
          projections from the backend physics twin.
        </p>
      </div>
    </section>
  )
}

function stateForHealth(health: HealthAssessment): import('../model/types').OperatingState {
  if (health.status === 'critical') return 'critical'
  if (health.status === 'attention') return 'warning'
  if (health.status === 'nominal') return 'running'
  return 'offline'
}

function sparkSeriesFor(
  entity: EquipmentEntity,
  trajectory: TwinTrajectoryPoint[],
): { values: number[]; label: string; color: string } {
  if (entity.kind === 'reservoir') {
    return {
      values: trajectorySeries(trajectory, 'reservoirs_bar').map((point) => point.value),
      label: 'Simulated reservoir pressure',
      color: '#38bdf8',
    }
  }
  if (entity.kind === 'cooler') {
    return {
      values: trajectorySeries(trajectory, 'oil_temp_c').map((point) => point.value),
      label: 'Simulated oil temperature',
      color: '#f59e0b',
    }
  }
  if (entity.kind === 'motor') {
    return {
      values: trajectorySeries(trajectory, 'rolling_duty').map((point) => point.value),
      label: 'Simulated load duty',
      color: '#a78bfa',
    }
  }
  return {
    values: trajectorySeries(trajectory, 'tp3_bar').map((point) => point.value),
    label: 'Simulated TP3 pressure',
    color: '#22c55e',
  }
}
