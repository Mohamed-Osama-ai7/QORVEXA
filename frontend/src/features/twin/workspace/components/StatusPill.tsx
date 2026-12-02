import type { OperatingState } from '../model/types'

const LABELS: Record<OperatingState, string> = {
  running: 'Running',
  idle: 'Idle',
  warning: 'Warning',
  critical: 'Critical',
  offline: 'Offline',
  maintenance: 'Maintenance',
  simulating: 'Simulating',
}

const STYLES: Record<OperatingState, string> = {
  running: 'border-ok/40 bg-ok/10 text-ok',
  idle: 'border-accent/40 bg-accent/10 text-accent',
  warning: 'border-warn/40 bg-warn/10 text-warn',
  critical: 'border-critical/40 bg-critical/10 text-critical',
  offline: 'border-border bg-surface text-muted',
  maintenance: 'border-purple-400/40 bg-purple-400/10 text-purple-300',
  simulating: 'border-accent/40 bg-accent/10 text-accent',
}

export interface StatusPillProps {
  state: OperatingState
  className?: string
}

export function StatusPill({ state, className = '' }: StatusPillProps) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-xs font-medium ${STYLES[state]} ${className}`}
    >
      <span
        aria-hidden="true"
        className="h-1.5 w-1.5 rounded-full bg-current"
      />
      {LABELS[state]}
    </span>
  )
}

export function stateLabel(state: OperatingState): string {
  return LABELS[state]
}
