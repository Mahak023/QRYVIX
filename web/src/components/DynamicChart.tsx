"use client";

import type { ChartRecommendation } from "@/lib/types";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

const COLORS = ["#7833fe", "#ffd21f", "#38bdf8", "#22c55e", "#c7aaff", "#fb7185"];

interface DynamicChartProps {
  rows: Record<string, string | number | boolean | null>[];
  chart: ChartRecommendation;
}

export function DynamicChart({ rows, chart }: DynamicChartProps) {
  if (!rows.length || !chart || chart.chart_type === "none" || chart.chart_type === "table") {
    return null;
  }

  const columns = Object.keys(rows[0] || {});
  const xKey = chart.x_column && columns.includes(chart.x_column) ? chart.x_column : columns[0];
  let yKeys = (chart.y_columns || []).filter((k) => columns.includes(k));
  if (!yKeys.length) {
    yKeys = columns.filter((k) => k !== xKey && typeof rows[0][k] === "number").slice(0, 2);
  }
  if (!xKey || !yKeys.length) return null;

  // Handle grouped series when color_column is set (e.g. month comparison by region)
  let plotData: Record<string, string | number | null>[] = rows.map((r) => ({ ...r })) as Record<
    string,
    string | number | null
  >[];
  let seriesKeys = yKeys;

  if (chart.color_column && columns.includes(chart.color_column) && yKeys.length === 1) {
    const colorKey = chart.color_column;
    const valKey = yKeys[0];
    const groups = Array.from(new Set(rows.map((r) => String(r[colorKey] ?? "N/A"))));
    const xVals = Array.from(new Set(rows.map((r) => String(r[xKey] ?? ""))));
    plotData = xVals.map((xv) => {
      const entry: Record<string, string | number | null> = { [xKey]: xv };
      for (const g of groups) {
        const match = rows.find(
          (r) => String(r[xKey] ?? "") === xv && String(r[colorKey] ?? "N/A") === g
        );
        entry[g] = match && typeof match[valKey] === "number" ? (match[valKey] as number) : 0;
      }
      return entry;
    });
    seriesKeys = groups;
  }

  return (
    <div className="mt-3 rounded-xl border border-[#2a2d3a] bg-[#0f1116] p-3">
      {chart.title && (
        <div className="mb-2 text-xs font-semibold text-[#c7aaff]">{chart.title}</div>
      )}
      <div className="h-64 w-full">
        <ResponsiveContainer width="100%" height="100%">
          {chart.chart_type === "line" ? (
            <LineChart data={plotData} margin={{ top: 8, right: 16, left: 4, bottom: 4 }}>
              <CartesianGrid stroke="rgba(255,255,255,0.06)" vertical={false} />
              <XAxis dataKey={xKey} stroke="#9ca3af" fontSize={11} tickLine={false} />
              <YAxis stroke="#9ca3af" fontSize={11} tickLine={false} />
              <Tooltip
                contentStyle={{
                  backgroundColor: "#16181e",
                  border: "1px solid #2a2d3a",
                  borderRadius: "10px",
                  fontSize: "12px",
                  color: "#fff",
                }}
              />
              <Legend wrapperStyle={{ fontSize: "11px" }} />
              {seriesKeys.map((sk, idx) => (
                <Line
                  key={sk}
                  type="monotone"
                  dataKey={sk}
                  stroke={COLORS[idx % COLORS.length]}
                  strokeWidth={2.5}
                  dot={{ r: 3 }}
                  activeDot={{ r: 5 }}
                  isAnimationActive={false}
                />
              ))}
            </LineChart>
          ) : chart.chart_type === "pie" ? (
            <PieChart>
              <Pie
                data={plotData}
                dataKey={seriesKeys[0]}
                nameKey={xKey}
                cx="50%"
                cy="50%"
                innerRadius={52}
                outerRadius={86}
                paddingAngle={2}
                isAnimationActive={false}
              >
                {plotData.map((_, idx) => (
                  <Cell key={idx} fill={COLORS[idx % COLORS.length]} />
                ))}
              </Pie>
              <Tooltip
                contentStyle={{
                  backgroundColor: "#16181e",
                  border: "1px solid #2a2d3a",
                  borderRadius: "10px",
                  fontSize: "12px",
                  color: "#fff",
                }}
              />
              <Legend wrapperStyle={{ fontSize: "11px" }} />
            </PieChart>
          ) : (
            <BarChart data={plotData} margin={{ top: 8, right: 16, left: 4, bottom: 4 }}>
              <CartesianGrid stroke="rgba(255,255,255,0.06)" vertical={false} />
              <XAxis dataKey={xKey} stroke="#9ca3af" fontSize={11} tickLine={false} />
              <YAxis stroke="#9ca3af" fontSize={11} tickLine={false} />
              <Tooltip
                contentStyle={{
                  backgroundColor: "#16181e",
                  border: "1px solid #2a2d3a",
                  borderRadius: "10px",
                  fontSize: "12px",
                  color: "#fff",
                }}
              />
              <Legend wrapperStyle={{ fontSize: "11px" }} />
              {seriesKeys.map((sk, idx) => (
                <Bar
                  key={sk}
                  dataKey={sk}
                  fill={COLORS[idx % COLORS.length]}
                  radius={[5, 5, 0, 0]}
                  stackId={chart.chart_type === "stacked_bar" ? "a" : undefined}
                  isAnimationActive={false}
                />
              ))}
            </BarChart>
          )}
        </ResponsiveContainer>
      </div>
    </div>
  );
}
