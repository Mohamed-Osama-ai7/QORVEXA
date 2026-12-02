import { LineChart } from 'echarts/charts'
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
} from 'echarts/components'
import * as echarts from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { useEffect, useRef } from 'react'
import type { TwinSimulationResponse } from '../../../../api/generated/model'
import type { TrajectoryNumericKey } from '../model/telemetryMapping'

echarts.use([
  LineChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  MarkLineComponent,
  CanvasRenderer,
])

export type TrendMetric = 'pressure' | 'temperature' | 'duty'

const METRIC_CONFIG: Record<
  TrendMetric,
  { key: TrajectoryNumericKey; label: string; unit: string; color: string }
> = {
  pressure: { key: 'tp3_bar', label: 'TP3 pressure', unit: 'bar', color: '#38bdf8' },
  temperature: { key: 'oil_temp_c', label: 'Oil temperature', unit: 'degC', color: '#f59e0b' },
  duty: { key: 'rolling_duty', label: 'Load duty', unit: 'fraction', color: '#a78bfa' },
}

export interface TrendChartProps {
  baseline: TwinSimulationResponse
  scenario: TwinSimulationResponse
  metric: TrendMetric
  activeMinute: number
  onMetricChange: (metric: TrendMetric) => void
}

export function TrendChart({
  baseline,
  scenario,
  metric,
  activeMinute,
  onMetricChange,
}: TrendChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const chartRef = useRef<echarts.ECharts | null>(null)

  useEffect(() => {
    const container = containerRef.current
    if (!container) return
    const chart = echarts.init(container, undefined, { renderer: 'canvas' })
    chartRef.current = chart
    const observer =
      typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => chart.resize())
    observer?.observe(container)
    return () => {
      observer?.disconnect()
      chart.dispose()
      chartRef.current = null
    }
  }, [])

  useEffect(() => {
    const chart = chartRef.current
    if (!chart) return
    const config = METRIC_CONFIG[metric]
    const baselineData = baseline.trajectory.map((point) => [point.minute, point[config.key]])
    const scenarioData = scenario.trajectory.map((point) => [point.minute, point[config.key]])
    chart.setOption(
      {
        backgroundColor: 'transparent',
        animation: false,
        grid: { left: 52, right: 18, top: 34, bottom: 40 },
        tooltip: {
          trigger: 'axis',
          valueFormatter: (value: unknown) =>
            typeof value === 'number' ? `${value.toFixed(2)} ${config.unit}` : String(value),
        },
        legend: {
          top: 0,
          right: 0,
          textStyle: { color: '#8a96ad', fontSize: 10 },
          data: ['Baseline', 'Scenario'],
        },
        xAxis: {
          type: 'value',
          name: 'sim min',
          nameTextStyle: { color: '#8a96ad', fontSize: 10 },
          axisLabel: { color: '#8a96ad', fontSize: 10 },
          axisLine: { lineStyle: { color: '#1f2a40' } },
          splitLine: { lineStyle: { color: '#162136' } },
        },
        yAxis: {
          type: 'value',
          name: config.unit,
          nameTextStyle: { color: '#8a96ad', fontSize: 10 },
          axisLabel: { color: '#8a96ad', fontSize: 10 },
          axisLine: { lineStyle: { color: '#1f2a40' } },
          splitLine: { lineStyle: { color: '#162136' } },
        },
        dataZoom: [{ type: 'inside' }],
        series: [
          {
            name: 'Baseline',
            type: 'line',
            showSymbol: false,
            data: baselineData,
            lineStyle: { color: '#64748b', width: 1.5, type: 'dashed' },
            itemStyle: { color: '#64748b' },
          },
          {
            name: 'Scenario',
            type: 'line',
            showSymbol: false,
            data: scenarioData,
            lineStyle: { color: config.color, width: 2 },
            itemStyle: { color: config.color },
            markLine: {
              symbol: 'none',
              silent: true,
              label: { color: '#e6ebf5', fontSize: 9, formatter: 'playhead' },
              lineStyle: { color: '#e6ebf5', type: 'dotted', width: 1 },
              data: [{ xAxis: activeMinute }],
            },
          },
        ],
      },
      { notMerge: true },
    )
  }, [baseline, scenario, metric, activeMinute])

  return (
    <div className="rounded-lg border border-border bg-panel/50 p-2">
      <div className="flex flex-wrap items-center justify-between gap-2 px-1 pb-1">
        <h3 className="text-xs font-semibold text-ink">Trajectory comparison</h3>
        <fieldset className="m-0 flex gap-1 border-0 p-0">
          <legend className="sr-only">Trend metric</legend>
          {(Object.keys(METRIC_CONFIG) as TrendMetric[]).map((option) => (
            <button
              key={option}
              type="button"
              aria-pressed={metric === option}
              onClick={() => onMetricChange(option)}
              className={`rounded border px-2 py-0.5 text-[10px] ${
                metric === option
                  ? 'border-accent bg-accent/10 text-ink'
                  : 'border-border text-muted hover:text-ink'
              }`}
            >
              {METRIC_CONFIG[option].label}
            </button>
          ))}
        </fieldset>
      </div>
      <div
        ref={containerRef}
        role="img"
        aria-label="Trajectory comparison chart"
        className="h-56 w-full"
      />
      <p className="px-1 pt-1 text-[10px] text-muted">
        Solid: selected scenario. Dashed: baseline. Both are simulated projections.
      </p>
    </div>
  )
}
