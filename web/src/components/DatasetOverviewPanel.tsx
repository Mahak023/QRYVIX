"use client";

import type { DatasetAnalysis } from "@/lib/types";
import { AlertTriangle, Lightbulb, Sparkles, TrendingUp } from "lucide-react";
import { DynamicChart } from "./DynamicChart";

interface DatasetOverviewPanelProps {
  analysis: DatasetAnalysis;
}

export function DatasetOverviewPanel({ analysis }: DatasetOverviewPanelProps) {
  return (
    <div className="space-y-5">
      {/* KPI Strip */}
      <section
        aria-label="Dataset KPIs"
        className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5"
      >
        {analysis.kpis.map((kpi) => (
          <div
            key={kpi.id}
            data-testid={`ds-kpi-${kpi.id}`}
            className="rounded-xl border border-[#2a2d3a] bg-[#16181e] p-4"
          >
            <div className="text-xs font-medium text-[#9ca3af]">{kpi.label}</div>
            <div className="mt-1.5 text-xl font-bold tracking-tight text-white sm:text-2xl">
              {kpi.value}
            </div>
            <div className="mt-1 truncate text-[11px] text-[#c7aaff]">{kpi.subtitle}</div>
          </div>
        ))}
      </section>

      {/* Actionable SQL-Backed Insights */}
      <div className="rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-4">
        <div className="mb-3 flex items-center gap-2">
          <Lightbulb className="h-4 w-4 text-[#ffd21f]" />
          <h3 className="text-sm font-semibold text-white">
            Automated Insights — {analysis.dataset_name}
          </h3>
        </div>
        <ul className="space-y-2 text-xs text-[#e5e7eb]">
          {analysis.insights.map((ins, i) => (
            <li
              key={i}
              className="flex items-start gap-2 rounded-xl border border-[#2a2d3a] bg-[#0d0f12] px-3 py-2.5"
            >
              <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#c7aaff]" />
              <span>{ins}</span>
            </li>
          ))}
        </ul>
      </div>

      {/* Auto-Generated Interactive Charts */}
      {analysis.charts.length > 0 && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {analysis.charts.map((c, idx) => (
            <div key={idx} className="rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-4">
              <DynamicChart
                rows={c.rows}
                chart={{
                  chart_type: c.chart_type,
                  x_column: c.x_column,
                  y_columns: c.y_columns,
                  color_column: null,
                  title: c.title,
                }}
              />
            </div>
          ))}
        </div>
      )}

      {/* Correlations & Anomalies */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-4">
          <div className="mb-3 flex items-center gap-2">
            <TrendingUp className="h-4 w-4 text-[#c7aaff]" />
            <h3 className="text-sm font-semibold text-white">Numeric Correlations (Pearson r)</h3>
          </div>
          {analysis.correlations.length === 0 ? (
            <p className="text-xs text-[#9ca3af]">
              Upload a dataset with at least 2 varying numeric columns to compute correlations.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-left text-xs">
                <thead className="border-b border-[#2a2d3a] text-[#9ca3af]">
                  <tr>
                    <th className="px-2 py-2">Column A</th>
                    <th className="px-2 py-2">Column B</th>
                    <th className="px-2 py-2 text-right">r</th>
                    <th className="px-2 py-2">Strength</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#2a2d3a]/60">
                  {analysis.correlations.slice(0, 10).map((r, i) => (
                    <tr key={i}>
                      <td className="px-2 py-2 font-mono text-[#c7aaff]">{r.col_a}</td>
                      <td className="px-2 py-2 font-mono text-[#c7aaff]">{r.col_b}</td>
                      <td className="px-2 py-2 text-right font-semibold text-white">
                        {r.pearson_r.toFixed(3)}
                      </td>
                      <td className="px-2 py-2 capitalize text-[#9ca3af]">{r.strength}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-4">
          <div className="mb-3 flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-[#ffd21f]" />
            <h3 className="text-sm font-semibold text-white">Outlier &amp; Anomaly Detection</h3>
          </div>
          {analysis.anomalies.length === 0 ? (
            <p className="text-xs text-[#9ca3af]">No extreme numeric outliers detected.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-left text-xs">
                <thead className="border-b border-[#2a2d3a] text-[#9ca3af]">
                  <tr>
                    <th className="px-2 py-2">Column</th>
                    <th className="px-2 py-2 text-right">IQR</th>
                    <th className="px-2 py-2 text-right">|z|&gt;3</th>
                    <th className="px-2 py-2 text-right">Min</th>
                    <th className="px-2 py-2 text-right">Max</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#2a2d3a]/60">
                  {analysis.anomalies.map((a) => (
                    <tr key={a.column}>
                      <td className="px-2 py-2 font-mono text-[#c7aaff]">{a.column}</td>
                      <td className="px-2 py-2 text-right text-[#ffd21f]">{a.iqr_outliers}</td>
                      <td className="px-2 py-2 text-right text-red-400">{a.zscore_anomalies}</td>
                      <td className="px-2 py-2 text-right text-[#d1d5db]">
                        {a.min_value.toLocaleString()}
                      </td>
                      <td className="px-2 py-2 text-right text-[#d1d5db]">
                        {a.max_value.toLocaleString()}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* Numeric Summary Statistics */}
      {analysis.numeric_stats.length > 0 && (
        <div className="rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-4">
          <h3 className="mb-3 text-sm font-semibold text-white">Numeric Summary Statistics</h3>
          <div className="overflow-x-auto">
            <table className="min-w-full text-left text-xs">
              <thead className="border-b border-[#2a2d3a] text-[#9ca3af]">
                <tr>
                  <th className="px-3 py-2">Column</th>
                  <th className="px-3 py-2 text-right">Sum</th>
                  <th className="px-3 py-2 text-right">Mean</th>
                  <th className="px-3 py-2 text-right">Median</th>
                  <th className="px-3 py-2 text-right">Min</th>
                  <th className="px-3 py-2 text-right">Max</th>
                  <th className="px-3 py-2 text-right">Std Dev</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#2a2d3a]/60">
                {analysis.numeric_stats.map((s) => (
                  <tr key={s.column}>
                    <td className="px-3 py-2 font-mono text-[#c7aaff]">{s.column}</td>
                    <td className="px-3 py-2 text-right">{s.sum?.toLocaleString() ?? "—"}</td>
                    <td className="px-3 py-2 text-right">{s.mean?.toLocaleString() ?? "—"}</td>
                    <td className="px-3 py-2 text-right">{s.median?.toLocaleString() ?? "—"}</td>
                    <td className="px-3 py-2 text-right">{s.min?.toLocaleString() ?? "—"}</td>
                    <td className="px-3 py-2 text-right">{s.max?.toLocaleString() ?? "—"}</td>
                    <td className="px-3 py-2 text-right">{s.stddev?.toLocaleString() ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
