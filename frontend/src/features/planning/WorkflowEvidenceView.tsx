import type { WorkflowTrace } from '../../api/planningApi'

export function AssuranceBanner() {
  return (
    <div
      role="note"
      aria-label="Assurance status"
      className="rounded-lg border border-warn/40 bg-warn/10 px-4 py-3 text-xs text-ink"
    >
      <p className="font-semibold text-warn">
        NOT PRODUCTION APPROVED · independent verification pending audit
      </p>
      <p className="mt-1">
        Results are advisory and are not verified correct. No optimality is proven. QORVEXA never
        writes to a PLC or machine.
      </p>
    </div>
  )
}

function show(value: unknown): string {
  if (value === null || value === undefined) return '—'
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

interface Props {
  trace: WorkflowTrace | null
  onRefresh: () => void
}

export function WorkflowEvidenceView({ trace, onRefresh }: Props) {
  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold text-ink">Workflow Evidence Trace</h2>
          <p className="text-xs text-muted">
            Each stage as the server reports it, from industrial input to reported outcome.
          </p>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          className="rounded border border-border px-3 py-1.5 text-xs font-medium text-ink hover:bg-border"
        >
          Refresh trace
        </button>
      </div>

      {!trace ? (
        <p className="rounded-lg border border-border bg-panel p-6 text-sm text-muted">
          No trace loaded for this session.
        </p>
      ) : (
        <>
          <ol className="space-y-2">
            {trace.stages.map((stage, index) => (
              <li key={stage.stage} className="rounded-lg border border-border bg-panel p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono text-xs font-semibold text-ink">
                    {index + 1}. {stage.stage}
                  </span>
                  <span className="rounded border border-border px-2 py-0.5 font-mono text-xs text-warn">
                    {stage.status}
                  </span>
                </div>
                <dl className="mt-2 grid grid-cols-1 gap-x-4 gap-y-0.5 text-xs md:grid-cols-2">
                  {Object.entries(stage.evidence).map(([key, value]) => (
                    <div key={key} className="flex gap-2 overflow-hidden">
                      <dt className="shrink-0 text-muted">{key}</dt>
                      <dd className="truncate font-mono text-ink" title={show(value)}>
                        {show(value)}
                      </dd>
                    </div>
                  ))}
                </dl>
              </li>
            ))}
          </ol>

          {trace.executions.length > 0 && (
            <div className="overflow-x-auto rounded-lg border border-border bg-panel p-4">
              <h3 className="text-sm font-semibold text-ink">Solver selection and execution</h3>
              <table className="mt-2 w-full text-left font-mono text-xs">
                <thead>
                  <tr className="border-b border-border text-muted">
                    <th className="px-2 py-1.5">Scenario</th>
                    <th className="px-2 py-1.5">Engine</th>
                    <th className="px-2 py-1.5">Selection reason</th>
                    <th className="px-2 py-1.5">Termination</th>
                    <th className="px-2 py-1.5">Outcome</th>
                    <th className="px-2 py-1.5">Gap tier</th>
                    <th className="px-2 py-1.5">Trust gate</th>
                    <th className="px-2 py-1.5">Model hash</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border text-ink">
                  {trace.executions.map((run) => (
                    <tr key={run.scenario_id}>
                      <td className="px-2 py-1.5">{run.scenario_id}</td>
                      <td className="px-2 py-1.5">{run.selected_engine}</td>
                      <td className="px-2 py-1.5" title={run.selection_detail}>
                        {run.selection_reason}
                      </td>
                      <td className="px-2 py-1.5">{run.solver_termination ?? '—'}</td>
                      <td className="px-2 py-1.5">{run.outcome ?? '—'}</td>
                      <td className="px-2 py-1.5">{run.optimality_tier ?? '—'}</td>
                      <td className="px-2 py-1.5">{run.trust_gate}</td>
                      <td className="px-2 py-1.5">{run.model_sha256?.slice(0, 12) ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {trace.outcomes.length > 0 && (
            <div className="rounded-lg border border-border bg-panel p-4 text-xs">
              <h3 className="text-sm font-semibold text-ink">Reported outcomes</h3>
              <ul className="mt-2 space-y-1">
                {trace.outcomes.map((o) => (
                  <li key={o.seq} className="text-ink">
                    #{o.seq} [{o.data_classification.toUpperCase()}] {o.summary}
                    {o.observed_objective ? ` · observed objective ${o.observed_objective}` : ''} ·
                    reported by {o.recorded_by}
                  </li>
                ))}
              </ul>
            </div>
          )}

          <p className="text-xs text-muted">{trace.assurance.statement}</p>
        </>
      )}
    </div>
  )
}
