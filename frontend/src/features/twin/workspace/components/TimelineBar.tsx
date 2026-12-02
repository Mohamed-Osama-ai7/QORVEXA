import { formatTimelineMinute, PLAYBACK_SPEEDS, type TimelineState } from '../model/timeline'
import { ProvenanceBadge } from './ProvenanceBadge'

export interface TimelineBarProps {
  timeline: TimelineState
  durationMinutes: number
  onToggle: () => void
  onReset: () => void
  onSeek: (minute: number) => void
  onSpeed: (speed: number) => void
}

export function TimelineBar({
  timeline,
  durationMinutes,
  onToggle,
  onReset,
  onSeek,
  onSpeed,
}: TimelineBarProps) {
  const disabled = durationMinutes <= 0
  return (
    <section
      aria-label="Simulation timeline"
      className="flex flex-col gap-2 rounded-lg border border-border bg-panel/60 p-2.5"
    >
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={onToggle}
          disabled={disabled}
          aria-label={timeline.playing ? 'Pause simulation playback' : 'Play simulation playback'}
          className="rounded border border-border bg-surface px-2.5 py-1 text-xs text-ink hover:border-accent disabled:cursor-not-allowed disabled:opacity-50"
        >
          {timeline.playing ? 'Pause' : 'Play'}
        </button>
        <button
          type="button"
          onClick={onReset}
          disabled={disabled}
          aria-label="Reset simulation playback to start"
          className="rounded border border-border bg-surface px-2 py-1 text-xs text-muted hover:border-accent hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
        >
          Reset
        </button>
        <p className="font-mono text-xs text-ink">
          {formatTimelineMinute(timeline.minute)}{' '}
          <span className="text-muted">/ {formatTimelineMinute(durationMinutes)} sim</span>
        </p>
        <label className="ml-auto flex items-center gap-1 text-[10px] text-muted">
          Speed
          <select
            value={timeline.speed}
            onChange={(event) => onSpeed(Number(event.target.value))}
            disabled={disabled}
            className="rounded border border-border bg-surface px-1.5 py-0.5 font-mono text-[11px] text-ink focus:border-accent focus:outline-none disabled:opacity-50"
          >
            {PLAYBACK_SPEEDS.map((speed) => (
              <option key={speed} value={speed}>
                {speed}x
              </option>
            ))}
          </select>
        </label>
        <ProvenanceBadge source="simulated" />
      </div>
      <input
        type="range"
        min={0}
        max={Math.max(0.1, durationMinutes)}
        step={0.1}
        value={Math.min(timeline.minute, durationMinutes)}
        onChange={(event) => onSeek(Number(event.target.value))}
        disabled={disabled}
        aria-label="Simulation timeline position"
        className="w-full accent-[var(--color-accent)] disabled:opacity-50"
      />
      <p className="text-[10px] text-muted">
        Playback shows the backend rollout at the selected simulated minute. Values between recorded
        samples are interpolated for smooth animation only.
      </p>
    </section>
  )
}
