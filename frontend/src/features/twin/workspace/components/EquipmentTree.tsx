import { useMemo, useState } from 'react'
import type { EquipmentEntity, OperatingState } from '../model/types'
import type { SceneEquipmentState } from '../scene/types'
import { stateLabel } from './StatusPill'

const DOT_CLASS: Record<OperatingState, string> = {
  running: 'bg-ok',
  idle: 'bg-accent',
  warning: 'bg-warn',
  critical: 'bg-critical',
  offline: 'bg-muted',
  maintenance: 'bg-purple-400',
  simulating: 'bg-accent animate-pulse',
}

export interface EquipmentTreeProps {
  registry: EquipmentEntity[]
  states: Map<string, SceneEquipmentState>
  selectedId: string | null
  onSelect: (equipmentId: string) => void
  onFocus: (equipmentId: string) => void
}

export function EquipmentTree({
  registry,
  states,
  selectedId,
  onSelect,
  onFocus,
}: EquipmentTreeProps) {
  const [query, setQuery] = useState('')
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    if (needle === '') return registry
    return registry.filter((entity) =>
      [entity.name, entity.id, entity.kind, entity.description]
        .join(' ')
        .toLowerCase()
        .includes(needle),
    )
  }, [query, registry])

  return (
    <section aria-label="Equipment tree" className="flex min-h-0 flex-col gap-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-ink">Equipment</h2>
        <span className="text-[10px] text-muted">{registry.length} logical nodes</span>
      </div>
      <label className="flex flex-col gap-1 text-[10px] uppercase tracking-wide text-muted">
        Filter
        <input
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Compressor, reservoir…"
          className="w-full rounded border border-border bg-surface px-2 py-1.5 text-xs normal-case tracking-normal text-ink placeholder:text-muted focus:border-accent focus:outline-none"
        />
      </label>
      <ul className="min-h-0 space-y-1 overflow-auto pr-1">
        {filtered.map((entity) => {
          const state = states.get(entity.id)
          const operatingState = state?.operatingState ?? 'offline'
          const selected = selectedId === entity.id
          return (
            <li key={entity.id} className={entity.parentId ? 'ml-3' : ''}>
              <div
                className={`flex items-stretch gap-1 rounded border ${
                  selected ? 'border-accent bg-accent/10' : 'border-transparent hover:border-border'
                }`}
              >
                <button
                  type="button"
                  aria-pressed={selected}
                  onClick={() => onSelect(entity.id)}
                  className="flex min-w-0 flex-1 flex-col gap-0.5 rounded px-2 py-1.5 text-left focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                >
                  <span className="flex min-w-0 items-center gap-1.5">
                    <span
                      aria-hidden="true"
                      className={`h-1.5 w-1.5 shrink-0 rounded-full ${DOT_CLASS[operatingState]}`}
                    />
                    <span className="truncate text-xs font-medium text-ink">{entity.name}</span>
                  </span>
                  <span className="truncate text-[10px] text-muted">
                    {entity.kind.replace('_', ' ')} · {stateLabel(operatingState)}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => onFocus(entity.id)}
                  aria-label={`Focus ${entity.name} in 3D view`}
                  title="Focus in 3D view"
                  className="shrink-0 rounded px-2 text-[10px] text-muted hover:bg-border hover:text-ink focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                >
                  Focus
                </button>
              </div>
            </li>
          )
        })}
        {filtered.length === 0 ? (
          <li className="rounded border border-border px-2 py-3 text-xs text-muted">
            No equipment matches this filter.
          </li>
        ) : null}
      </ul>
      <p className="text-[10px] leading-relaxed text-muted">
        Component identities are logical navigation nodes for the single registered APU asset. They
        are not separately metered machines.
      </p>
    </section>
  )
}
