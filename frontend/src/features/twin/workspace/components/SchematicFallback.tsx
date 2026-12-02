import type { EquipmentEntity, OperatingState } from '../model/types'
import type { SceneEquipmentState } from '../scene/types'
import { stateLabel } from './StatusPill'

const STATE_COLORS: Record<OperatingState, string> = {
  running: '#22c55e',
  idle: '#38bdf8',
  warning: '#f59e0b',
  critical: '#ef4444',
  offline: '#64748b',
  maintenance: '#a78bfa',
  simulating: '#3b82f6',
}

interface NodeBox {
  x: number
  y: number
  width: number
  height: number
  shape?: 'rect' | 'circle'
}

const NODE_LAYOUT: Record<string, NodeBox> = {
  compressor: { x: 225, y: 165, width: 150, height: 92 },
  motor: { x: 80, y: 180, width: 96, height: 70 },
  reservoir: { x: 560, y: 110, width: 112, height: 178 },
  valve: { x: 425, y: 195, width: 62, height: 62, shape: 'circle' },
  cooler: { x: 250, y: 300, width: 112, height: 64 },
  panel: { x: 92, y: 300, width: 112, height: 64 },
}

export interface SchematicFallbackProps {
  registry: EquipmentEntity[]
  states: Map<string, SceneEquipmentState>
  selectedId: string | null
  onSelect: (equipmentId: string) => void
}

/**
 * Accessible 2D fallback used when WebGL is unavailable. It is also useful on low-end devices
 * and in automated tests. It shows the same equipment identities and state model as the 3D scene.
 */
export function SchematicFallback({
  registry,
  states,
  selectedId,
  onSelect,
}: SchematicFallbackProps) {
  const components = registry.filter((entity) => entity.parentId !== undefined)
  const pipeline = registry.find((entity) => entity.kind === 'pipeline')
  const pipelineState = pipeline ? states.get(pipeline.id) : undefined
  const pipelineColor = STATE_COLORS[pipelineState?.operatingState ?? 'offline']

  return (
    <div className="relative flex h-full min-h-[360px] w-full flex-col overflow-hidden rounded-lg border border-border bg-surface">
      <div className="flex items-center justify-between gap-3 border-b border-border bg-panel/60 px-3 py-2">
        <p className="text-xs font-medium text-ink">Schematic fallback</p>
        <p className="text-[10px] text-muted">WebGL unavailable — same state model, no 3D</p>
      </div>
      <svg viewBox="0 0 760 420" className="min-h-0 flex-1">
        <title>Digital twin schematic</title>
        <defs>
          <pattern id="twin-grid" width="24" height="24" patternUnits="userSpaceOnUse">
            <path d="M 24 0 L 0 0 0 24" fill="none" stroke="#162136" strokeWidth="1" />
          </pattern>
        </defs>
        <rect width="760" height="420" fill="#070d18" />
        <rect width="760" height="420" fill="url(#twin-grid)" opacity="0.8" />
        <text x="24" y="34" fill="#8a96ad" fontSize="11" fontFamily="ui-monospace, Consolas, monospace">
          APU-1 · LOGICAL COMPONENT SCHEMATIC
        </text>

        {pipeline ? (
          // biome-ignore lint/a11y/useSemanticElements: SVG groups cannot be native buttons.
          <g
            role="button"
            tabIndex={0}
            aria-label={`${pipeline.name}: ${stateLabel(pipelineState?.operatingState ?? 'offline')}`}
            onClick={() => onSelect(pipeline.id)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault()
                onSelect(pipeline.id)
              }
            }}
            className="cursor-pointer outline-none"
          >
            <title>{pipeline.name}</title>
            <path
              d="M 176 215 L 225 215 M 375 215 L 425 215 M 487 215 L 560 215"
              stroke={selectedId === pipeline.id ? '#38bdf8' : pipelineColor}
              strokeWidth={selectedId === pipeline.id ? 8 : 6}
              strokeLinecap="round"
              fill="none"
              opacity="0.9"
            />
            <text x="384" y="178" fill="#8a96ad" fontSize="10" textAnchor="middle">
              Supply pipeline
            </text>
          </g>
        ) : null}

        <path d="M 306 300 L 306 257" stroke="#52637a" strokeWidth="4" fill="none" />
        <path d="M 148 300 L 148 250 L 225 250" stroke="#52637a" strokeWidth="4" fill="none" />

        {components.map((entity) => {
          const box = NODE_LAYOUT[entity.sceneNodeId]
          if (!box) return null
          const state = states.get(entity.id)
          const operatingState = state?.operatingState ?? 'offline'
          const color = STATE_COLORS[operatingState]
          const selected = selectedId === entity.id
          const visual = state?.visual
          const detail =
            entity.kind === 'reservoir'
              ? visual
                ? `${visual.reservoirBar.toFixed(2)} bar`
                : 'No value'
              : entity.kind === 'cooler'
                ? visual
                  ? `${visual.oilTempC.toFixed(1)} degC`
                  : 'No value'
                : entity.kind === 'motor'
                  ? visual
                    ? visual.motorLoaded
                      ? `Duty ${visual.loadDuty.toFixed(2)}`
                      : 'Not loaded'
                    : 'No value'
                  : visual
                    ? `${visual.pressureBar.toFixed(2)} bar`
                    : 'No value'

          const common = {
            role: 'button' as const,
            tabIndex: 0,
            'aria-label': `${entity.name}: ${stateLabel(operatingState)}. ${detail}`,
            onClick: () => onSelect(entity.id),
            onKeyDown: (event: React.KeyboardEvent<SVGGElement>) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault()
                onSelect(entity.id)
              }
            },
            className: 'cursor-pointer outline-none',
          }

          return (
            <g key={entity.id} {...common}>
              <title>{`${entity.name}: ${stateLabel(operatingState)}. ${detail}`}</title>
              {box.shape === 'circle' ? (
                <circle
                  cx={box.x + box.width / 2}
                  cy={box.y + box.height / 2}
                  r={box.width / 2}
                  fill="#111a2c"
                  stroke={selected ? '#38bdf8' : color}
                  strokeWidth={selected ? 4 : 2}
                />
              ) : (
                <rect
                  x={box.x}
                  y={box.y}
                  width={box.width}
                  height={box.height}
                  rx="6"
                  fill="#111a2c"
                  stroke={selected ? '#38bdf8' : color}
                  strokeWidth={selected ? 4 : 2}
                />
              )}
              <circle cx={box.x + 12} cy={box.y + 12} r="4" fill={color} />
              <text
                x={box.x + box.width / 2}
                y={box.y + box.height / 2 - 2}
                fill="#e6ebf5"
                fontSize="11"
                textAnchor="middle"
              >
                {entity.kind === 'control_panel'
                  ? 'Control panel'
                  : entity.kind === 'valve'
                    ? 'LPS'
                    : entity.name.replace('Screw ', '').replace('Drive ', '')}
              </text>
              <text
                x={box.x + box.width / 2}
                y={box.y + box.height / 2 + 15}
                fill={color}
                fontSize="9"
                textAnchor="middle"
              >
                {stateLabel(operatingState)}
              </text>
              <text
                x={box.x + box.width / 2}
                y={box.y + box.height / 2 + 28}
                fill="#8a96ad"
                fontSize="9"
                textAnchor="middle"
              >
                {detail}
              </text>
            </g>
          )
        })}
      </svg>
      <p className="border-t border-border px-3 py-2 text-[10px] text-muted">
        Schematic values are simulated projections from the backend twin, not live sensor readings.
        A WebGL2-capable browser is required for the 3D viewport.
      </p>
    </div>
  )
}
