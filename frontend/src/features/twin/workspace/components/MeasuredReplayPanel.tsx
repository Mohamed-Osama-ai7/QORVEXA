import { useEffect, useMemo, useState } from 'react'
import type { ModelInfo, ReplayResponse, WindowResult } from '../../../../api/generated/model'
import {
  defaultReplayRange,
  formatReplayTimestamp,
  validateReplayRange,
  type MeasuredReplayRange,
} from '../api/measuredReplay'
import { ProvenanceBadge } from './ProvenanceBadge'

export interface MeasuredReplayPanelProps {
  canRead: boolean
  model: ModelInfo | null
  modelLoading: boolean
  modelError: string | null
  replay: ReplayResponse | null
  replayLoading: boolean
  replayError: string | null
  onLoad: (range: MeasuredReplayRange) => void
}

const STATUS_STYLES: Record<string, string> = {
  normal: 'border-ok/40 bg-ok/10 text-ok',
  anomalous: 'border-critical/40 bg-critical/10 text-critical',
  stopped: 'border-border bg-surface text-muted',
  insufficient_data: 'border-warn/40 bg-warn/10 text-warn',
}

/**
 * Recorded-telemetry replay tab.
 *
 * This is deliberately separate from the simulated 3D scene. The replay endpoint returns
 * measured-telemetry-derived anomaly windows, regimes, evidence and operator reports. It is not a
 * live feed and its scores are advisory model outputs, not failure probabilities.
 */
export function MeasuredReplayPanel({
  canRead,
  model,
  modelLoading,
  modelError,
  replay,
  replayLoading,
  replayError,
  onLoad,
}: MeasuredReplayPanelProps) {
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [rangeError, setRangeError] = useState<string | null>(null)
  const [selectedIndex, setSelectedIndex] = useState(0)

  useEffect(() => {
    const next = model ? defaultReplayRange(model) : null
    if (!next) return
    setStart((current) => current || next.start)
    setEnd((current) => current || next.end)
  }, [model])

  useEffect(() => {
    if (replay) setSelectedIndex(0)
  }, [replay])

  const selectedWindow = replay?.windows[selectedIndex] ?? null
  const anomalousWindows = useMemo(
    () => replay?.windows.filter((window) => window.status === 'anomalous').length ?? 0,
    [replay],
  )

  if (!canRead) {
    return (
      <section className="rounded-lg border border-border bg-panel/40 p-4">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-semibold text-ink">Measured replay</h2>
          <ProvenanceBadge source="measured" />
        </div>
        <p className="mt-2 text-xs leading-relaxed text-muted">
          Your identity has <code className="font-mono">asset:read</code> but not{' '}
          <code className="font-mono">anomaly:read</code>, so recorded telemetry replay is not
          available. The simulated 3D workspace remains usable.
        </p>
      </section>
    )
  }

  if (modelLoading) {
    return (
      <section className="rounded-lg border border-border bg-panel/40 p-4">
        <h2 className="text-sm font-semibold text-ink">Measured replay</h2>
        <p role="status" className="mt-2 text-xs text-muted">
          Loading the recorded telemetry model card…
        </p>
      </section>
    )
  }

  if (modelError) {
    return (
      <section className="rounded-lg border border-border bg-panel/40 p-4">
        <h2 className="text-sm font-semibold text-ink">Measured replay</h2>
        <p role="alert" className="mt-2 text-xs text-critical">
          Recorded telemetry replay is unavailable: {modelError}
        </p>
        <p className="mt-1 text-[10px] text-muted">
          The simulated 3D workspace remains available. No measured values are fabricated.
        </p>
      </section>
    )
  }

  if (!model) {
    return (
      <section className="rounded-lg border border-border bg-panel/40 p-4">
        <h2 className="text-sm font-semibold text-ink">Measured replay</h2>
        <p className="mt-2 text-xs text-muted">No recorded telemetry model card is available.</p>
      </section>
    )
  }

  const handleLoad = () => {
    const range = { start, end }
    const error = validateReplayRange(range)
    setRangeError(error)
    if (error) return
    onLoad(range)
  }

  return (
    <section aria-label="Measured replay" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-semibold text-ink">Measured replay</h2>
            <ProvenanceBadge source="measured" />
          </div>
          <p className="mt-1 max-w-3xl text-xs leading-relaxed text-muted">
            Recorded MetroPT-3 telemetry, replayed through the existing anomaly service. This is not
            a live feed. Window status and scores are advisory model outputs, not measurements or
            failure probabilities.
          </p>
        </div>
        <span className="rounded border border-border bg-panel px-2 py-0.5 font-mono text-[10px] text-muted">
          {model.model_version}
        </span>
      </div>

      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <InfoCard label="Dataset" value={model.dataset_id} />
        <InfoCard label="Recorded from" value={formatReplayTimestamp(model.replay_available_from ?? '')} />
        <InfoCard label="Recorded to" value={formatReplayTimestamp(model.replay_available_to ?? '')} />
        <InfoCard label="Window length" value={model.window_length} />
      </div>

      <div className="rounded-lg border border-border bg-panel/40 p-3">
        <h3 className="text-[10px] uppercase tracking-wide text-muted">Replay range</h3>
        <div className="mt-2 flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-0.5 text-[10px] text-muted">
            Start (naive local train time)
            <input
              type="datetime-local"
              value={start}
              onChange={(event) => setStart(event.target.value)}
              className="rounded border border-border bg-surface px-2 py-1 font-mono text-xs text-ink focus:border-accent focus:outline-none"
            />
          </label>
          <label className="flex flex-col gap-0.5 text-[10px] text-muted">
            End (exclusive)
            <input
              type="datetime-local"
              value={end}
              onChange={(event) => setEnd(event.target.value)}
              className="rounded border border-border bg-surface px-2 py-1 font-mono text-xs text-ink focus:border-accent focus:outline-none"
            />
          </label>
          <button
            type="button"
            onClick={handleLoad}
            disabled={replayLoading}
            className="rounded bg-accent px-3 py-1.5 text-xs font-medium text-white hover:bg-accent/90 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {replayLoading ? 'Loading replay…' : 'Load measured replay'}
          </button>
        </div>
        <p className="mt-2 text-[10px] text-muted">
          The backend accepts at most 7 days per request. A shorter range is faster and easier to
          inspect.
        </p>
        {rangeError ? (
          <p role="alert" className="mt-2 text-[10px] text-warn">
            {rangeError}
          </p>
        ) : null}
        {replayError ? (
          <p role="alert" className="mt-2 text-[10px] text-critical">
            {replayError}
          </p>
        ) : null}
      </div>

      {replay ? (
        <>
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
            <MetricCard label="Windows" value={String(replay.windows.length)} />
            <MetricCard label="Anomalous" value={String(anomalousWindows)} tone="critical" />
            <MetricCard label="Alarm episodes" value={String(replay.episodes.length)} tone="warn" />
            <MetricCard label="Warnings" value={String(replay.warnings?.length ?? 0)} />
            <MetricCard label="Operator reports" value={String(replay.operator_reports.length)} />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-xs font-semibold text-ink">Replay windows</h3>
              <p className="mt-0.5 text-[10px] text-muted">
                Loaded {formatReplayTimestamp(replay.start)} to{' '}
                {formatReplayTimestamp(replay.end)} (end exclusive).
              </p>
            </div>
            <div className="flex items-center gap-1.5 text-[10px] text-muted">
              <span>Window status and score</span>
              <ProvenanceBadge source="predicted" />
            </div>
          </div>

          <div className="overflow-x-auto rounded border border-border">
            <table className="w-full min-w-[760px] border-collapse text-xs">
              <caption className="sr-only">
                Recorded telemetry replay windows with anomaly status, operating regime and evidence
              </caption>
              <thead>
                <tr className="border-b border-border bg-surface text-left text-[10px] uppercase tracking-wide text-muted">
                  <th scope="col" className="px-2 py-1.5 font-medium">Window start</th>
                  <th scope="col" className="px-2 py-1.5 font-medium">Status</th>
                  <th scope="col" className="px-2 py-1.5 font-medium">Regime</th>
                  <th scope="col" className="px-2 py-1.5 text-right font-medium">Load duty</th>
                  <th scope="col" className="px-2 py-1.5 text-right font-medium">Score</th>
                  <th scope="col" className="px-2 py-1.5 text-right font-medium">Exceedance</th>
                  <th scope="col" className="px-2 py-1.5 text-right font-medium">Samples</th>
                  <th scope="col" className="px-2 py-1.5 text-right font-medium">Evidence</th>
                </tr>
              </thead>
              <tbody>
                {replay.windows.slice(0, 200).map((window, index) => (
                  <tr
                    key={`${window.window_start}-${index}`}
                    className={`border-b border-border/60 last:border-0 ${
                      index === selectedIndex ? 'bg-accent/5' : ''
                    }`}
                  >
                    <th scope="row" className="px-2 py-1.5 text-left font-normal text-ink">
                      <button
                        type="button"
                        onClick={() => setSelectedIndex(index)}
                        aria-pressed={index === selectedIndex}
                        className="rounded text-left hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                      >
                        {formatReplayTimestamp(window.window_start)}
                      </button>
                    </th>
                    <td className="px-2 py-1.5">
                      <span
                        className={`inline-flex rounded border px-1.5 py-0.5 text-[10px] ${
                          STATUS_STYLES[window.status] ?? STATUS_STYLES.insufficient_data
                        }`}
                      >
                        {window.status.replace(/_/g, ' ')}
                      </span>
                      {window.warning_active ? (
                        <span className="ml-1 rounded border border-warn/40 bg-warn/10 px-1 text-[9px] text-warn">
                          warning
                        </span>
                      ) : null}
                    </td>
                    <td className="px-2 py-1.5 text-muted">
                      {window.regime.regime.replace(/_/g, ' ')}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-ink">
                      {window.regime.load_duty === null ||
                      window.regime.load_duty === undefined
                        ? 'n/a'
                        : window.regime.load_duty.toFixed(2)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-ink">
                      {window.score === null ? 'n/a' : window.score.toFixed(2)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-muted">
                      {window.exceedance === null
                        ? 'n/a'
                        : `${(window.exceedance * 100).toFixed(1)}%`}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-muted">
                      {window.n_samples}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-muted">
                      {window.evidence.length}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {replay.windows.length > 200 ? (
            <p className="text-[10px] text-muted">
              Showing the first 200 of {replay.windows.length} windows. Narrow the range to inspect
              the rest.
            </p>
          ) : null}

          <div className="grid gap-3 lg:grid-cols-2">
            <EvidencePanel window={selectedWindow} />
            <div className="space-y-3">
              <EpisodeList replay={replay} />
              <OperatorReportList replay={replay} />
            </div>
          </div>

          <p className="rounded border border-border bg-surface px-2.5 py-2 text-[10px] leading-relaxed text-muted">
            Measured telemetry is shown only in this replay tab. The 3D viewport and scenario
            comparison remain simulated projections from the calibrated physics twin.
          </p>
        </>
      ) : null}
    </section>
  )
}

function InfoCard({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded border border-border bg-panel/40 px-2.5 py-2">
      <p className="text-[9px] uppercase tracking-wide text-muted">{label}</p>
      <p className="mt-0.5 font-mono text-[11px] text-ink">{value || 'unavailable'}</p>
    </div>
  )
}

function MetricCard({
  label,
  value,
  tone = 'muted',
}: {
  label: string
  value: string
  tone?: 'muted' | 'warn' | 'critical'
}) {
  const toneClass =
    tone === 'critical' ? 'text-critical' : tone === 'warn' ? 'text-warn' : 'text-ink'
  return (
    <div className="rounded border border-border bg-panel/40 px-2.5 py-2">
      <p className="text-[9px] uppercase tracking-wide text-muted">{label}</p>
      <p className={`mt-0.5 font-mono text-lg ${toneClass}`}>{value}</p>
    </div>
  )
}

function EvidencePanel({ window }: { window: WindowResult | null }) {
  if (!window) {
    return (
      <div className="rounded-lg border border-border bg-panel/40 p-3">
        <h3 className="text-xs font-semibold text-ink">Window evidence</h3>
        <p className="mt-1 text-[10px] text-muted">Select a window to inspect its evidence.</p>
      </div>
    )
  }
  return (
    <div className="rounded-lg border border-border bg-panel/40 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-ink">Window evidence</h3>
        <ProvenanceBadge source="estimated" />
      </div>
      <p className="mt-1 text-[10px] text-muted">
        {formatReplayTimestamp(window.window_start)} to{' '}
        {formatReplayTimestamp(window.window_end)} · {window.event_meaning}
      </p>
      {window.evidence.length === 0 ? (
        <p className="mt-2 text-[10px] text-muted">No evidence items for this window.</p>
      ) : (
        <ul className="mt-2 space-y-1.5">
          {window.evidence.map((item) => (
            <li key={`${item.group}-${item.feature}`} className="rounded border border-border px-2 py-1.5">
              <div className="flex flex-wrap items-center justify-between gap-1">
                <p className="text-[11px] text-ink">{item.group_label}</p>
                <span className="font-mono text-[10px] text-muted">{item.feature}</span>
              </div>
              <p className="mt-0.5 font-mono text-[11px] text-ink">
                value {formatNumber(item.value)} · training median {formatNumber(item.training_median)}
                {item.robust_z === null ? ' · robust z n/a' : ` · robust z ${item.robust_z.toFixed(2)}`}
              </p>
              <p className="mt-0.5 text-[10px] text-muted">{item.meaning}</p>
              {item.novel ? (
                <p className="mt-0.5 text-[10px] text-warn">
                  Feature never varied in training and now differs.
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      <p className="mt-2 text-[10px] text-muted">
        Evidence is descriptive. A deviation is not a cause and the anomaly score is not a failure
        probability.
      </p>
    </div>
  )
}

function EpisodeList({ replay }: { replay: ReplayResponse }) {
  return (
    <div className="rounded-lg border border-border bg-panel/40 p-3">
      <h3 className="text-xs font-semibold text-ink">Alarm episodes</h3>
      {replay.episodes.length === 0 ? (
        <p className="mt-1 text-[10px] text-muted">No alarm episode in this range.</p>
      ) : (
        <ul className="mt-1 space-y-1.5">
          {replay.episodes.map((episode) => (
            <li key={`${episode.start}-${episode.raised_at}`} className="rounded border border-border px-2 py-1.5">
              <p className="text-[11px] text-ink">
                {formatReplayTimestamp(episode.start)} to {formatReplayTimestamp(episode.end)}
              </p>
              <p className="text-[10px] text-muted">
                {(episode.event_class ?? 'informational').replace(/_/g, ' ')} · peak score{' '}
                {episode.peak_score.toFixed(2)}
                {episode.ongoing ? ' · ongoing' : ''}
                {episode.truncated ? ' · truncated' : ''}
              </p>
              {episode.hypothesis ? (
                <p className="mt-0.5 text-[10px] text-muted">{episode.hypothesis}</p>
              ) : null}
              {episode.uncertainty_note ? (
                <p className="mt-0.5 text-[10px] text-warn">{episode.uncertainty_note}</p>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {(replay.warnings?.length ?? 0) > 0 ? (
        <>
          <h4 className="mt-3 text-[10px] uppercase tracking-wide text-muted">Warnings</h4>
          <ul className="mt-1 space-y-1.5">
            {replay.warnings?.map((warning) => (
              <li key={`${warning.start}-${warning.detector_name}`} className="rounded border border-warn/30 px-2 py-1.5">
                <p className="text-[11px] text-warn">
                  {warning.warning_kind.replace(/_/g, ' ')} · {warning.detector_name}
                </p>
                <p className="text-[10px] text-muted">
                  {formatReplayTimestamp(warning.start)} to {formatReplayTimestamp(warning.end)}
                  {warning.ongoing ? ' · ongoing' : ''}
                </p>
                {warning.hypothesis ? (
                  <p className="mt-0.5 text-[10px] text-muted">{warning.hypothesis}</p>
                ) : null}
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  )
}

function OperatorReportList({ replay }: { replay: ReplayResponse }) {
  return (
    <div className="rounded-lg border border-border bg-panel/40 p-3">
      <h3 className="text-xs font-semibold text-ink">Operator reports</h3>
      {replay.operator_reports.length === 0 ? (
        <p className="mt-1 text-[10px] text-muted">No operator report in this range.</p>
      ) : (
        <ul className="mt-1 space-y-1.5">
          {replay.operator_reports.map((report) => (
            <li key={report.report_id} className="rounded border border-border px-2 py-1.5">
              <p className="text-[11px] text-ink">{report.failure}</p>
              <p className="text-[10px] text-muted">
                {formatReplayTimestamp(report.start)} to {formatReplayTimestamp(report.end)}
              </p>
              <p className="font-mono text-[9px] text-muted">{report.report_id}</p>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function formatNumber(value: number): string {
  if (!Number.isFinite(value)) return 'n/a'
  return Math.abs(value) >= 100 ? value.toFixed(1) : value.toFixed(3)
}
