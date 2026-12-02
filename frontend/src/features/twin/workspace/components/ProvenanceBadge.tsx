import type { DataProvenance } from '../model/types'

const STYLES: Record<DataProvenance, string> = {
  measured: 'border-ok/40 bg-ok/10 text-ok',
  simulated: 'border-warn/40 bg-warn/10 text-warn',
  estimated: 'border-accent/40 bg-accent/10 text-accent',
  predicted: 'border-purple-400/40 bg-purple-400/10 text-purple-300',
  unavailable: 'border-border bg-surface text-muted',
}

const LABELS: Record<DataProvenance, string> = {
  measured: 'Measured',
  simulated: 'Simulated projection',
  estimated: 'Estimated / derived',
  predicted: 'Predicted',
  unavailable: 'Unavailable',
}

export interface ProvenanceBadgeProps {
  source: DataProvenance
  className?: string
}

/**
 * Every value in the twin workspace carries an explicit provenance label. A simulated or
 * unavailable value is never presented as a measurement.
 */
export function ProvenanceBadge({ source, className = '' }: ProvenanceBadgeProps) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide ${STYLES[source]} ${className}`}
      title={
        source === 'simulated'
          ? 'Produced by the backend physics twin; not a live sensor measurement.'
          : source === 'measured'
            ? 'Produced by a telemetry source; the surrounding view states whether it is live or recorded.'
            : source === 'estimated'
              ? 'Derived from another value; see the channel description.'
              : source === 'predicted'
                ? 'Model prediction, not an observation.'
                : 'The current data contract does not provide this value.'
      }
    >
      {LABELS[source]}
    </span>
  )
}
