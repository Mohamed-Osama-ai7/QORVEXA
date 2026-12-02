import type { TwinSimulationResponse } from '../../../../api/generated/model'
import {
  buildComparison,
  comparisonSummary,
  formatDelta,
  scenarioDescription,
  scenarioKpiRows,
  scenarioLabel,
} from '../model/comparison'
import { ProvenanceBadge } from './ProvenanceBadge'

export interface ScenarioComparisonProps {
  baseline: TwinSimulationResponse
  scenario: TwinSimulationResponse
}

export function ScenarioComparison({ baseline, scenario }: ScenarioComparisonProps) {
  const rows = buildComparison(baseline, scenario)
  const summary = comparisonSummary(rows)
  const selected = scenario.scenario
  const sameAsBaseline = selected === 'baseline'

  return (
    <section aria-label="Scenario comparison" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-ink">
            {scenarioLabel(selected)} vs baseline
          </h2>
          <p className="mt-0.5 text-xs text-muted">{scenarioDescription(selected)}</p>
        </div>
        <ProvenanceBadge source="simulated" />
      </div>

      {sameAsBaseline ? (
        <p className="rounded border border-border bg-surface px-2.5 py-2 text-[10px] text-muted">
          Baseline is selected, so the two rollouts are identical. Choose a counterfactual scenario
          to see a directional comparison.
        </p>
      ) : null}

      <div className="grid grid-cols-2 gap-2">
        <KpiCard title="Baseline" summary={scenarioKpiRows(baseline.summary)} tone="muted" />
        <KpiCard title={scenarioLabel(selected)} summary={scenarioKpiRows(scenario.summary)} tone="accent" />
      </div>

      <div className="overflow-x-auto rounded border border-border">
        <table className="w-full min-w-[420px] border-collapse text-xs">
          <caption className="sr-only">
            KPI comparison between baseline and selected simulated scenario
          </caption>
          <thead>
            <tr className="border-b border-border bg-surface text-left text-[10px] uppercase tracking-wide text-muted">
              <th scope="col" className="px-2 py-1.5 font-medium">KPI</th>
              <th scope="col" className="px-2 py-1.5 text-right font-medium">Baseline</th>
              <th scope="col" className="px-2 py-1.5 text-right font-medium">Scenario</th>
              <th scope="col" className="px-2 py-1.5 text-right font-medium">Delta</th>
              <th scope="col" className="px-2 py-1.5 text-right font-medium">Direction</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.key} className="border-b border-border/60 last:border-0">
                <th scope="row" className="px-2 py-1.5 text-left font-normal text-ink">
                  {row.label}
                </th>
                <td className="px-2 py-1.5 text-right font-mono text-muted">{row.format(row.baseline)}</td>
                <td className="px-2 py-1.5 text-right font-mono text-ink">{row.format(row.scenario)}</td>
                <td className="px-2 py-1.5 text-right font-mono text-muted">
                  {formatDelta(row.delta, row.unit)}
                </td>
                <td className="px-2 py-1.5 text-right text-[10px]">
                  {row.improved === null ? (
                    <span className="text-muted">neutral</span>
                  ) : row.improved ? (
                    <span className="text-ok">improved</span>
                  ) : (
                    <span className="text-warn">worsened</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="rounded border border-border bg-surface px-2.5 py-2 text-[10px] leading-relaxed text-muted">
        {summary}
      </p>
      <p className="text-[10px] leading-relaxed text-muted">
        Directional KPI labels use lower-is-better for duty, LPS excursion, time above threshold,
        final oil temperature and violations; higher-is-better for minimum TP3 pressure. This is not
        an optimisation guarantee or an approval.
      </p>
    </section>
  )
}

function KpiCard({
  title,
  summary,
  tone,
}: {
  title: string
  summary: Array<{ label: string; value: string }>
  tone: 'muted' | 'accent'
}) {
  return (
    <div
      className={`rounded border p-2 ${
        tone === 'accent' ? 'border-accent/40 bg-accent/5' : 'border-border bg-panel/40'
      }`}
    >
      <p className="text-[10px] uppercase tracking-wide text-muted">{title}</p>
      <dl className="mt-1 grid grid-cols-2 gap-x-2 gap-y-1">
        {summary.map((item) => (
          <div key={item.label}>
            <dt className="text-[9px] text-muted">{item.label}</dt>
            <dd className="font-mono text-[11px] text-ink">{item.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}
