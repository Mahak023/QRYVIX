"use client";

import type { CleaningReport } from "@/lib/types";
import { CheckCircle2, Download, Loader2, ShieldAlert, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";

interface DataCleaningPanelProps {
  datasetName: string;
  cleaning: CleaningReport;
  applying: boolean;
  onApprove: (actionIds: string[]) => void;
  onDownload: (version: "cleaned" | "original") => void;
}

export function DataCleaningPanel({
  datasetName,
  cleaning,
  applying,
  onApprove,
  onDownload,
}: DataCleaningPanelProps) {
  const [selected, setSelected] = useState<string[]>([]);

  useEffect(() => {
    setSelected([]);
  }, [cleaning.cleaned_at_utc, datasetName]);

  const ba = cleaning.before_after;

  function toggleAction(id: string) {
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }

  return (
    <div className="space-y-5">
      {/* Before / After Summary */}
      <div className="rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-white">
              Before / After Cleaning Summary — {datasetName}
            </h3>
            <p className="text-xs text-[#9ca3af]">
              Original upload is preserved verbatim in <code className="text-[#c7aaff]">raw_data</code>.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              data-testid="download-cleaned-btn"
              onClick={() => onDownload("cleaned")}
              className="qv-gradient-btn qv-keep-white inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold text-white"
            >
              <Download className="h-3.5 w-3.5" />
              Download Cleaned CSV
            </button>
            <button
              type="button"
              data-testid="download-original-btn"
              onClick={() => onDownload("original")}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#2a2d3a] bg-[#0d0f12] px-3 py-1.5 text-xs font-semibold text-[#e5e7eb] hover:border-[#6366f1]"
            >
              <Download className="h-3.5 w-3.5" />
              Original File
            </button>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-[#2a2d3a] bg-[#0d0f12] p-3">
            <div className="text-[11px] text-[#9ca3af]">Rows (Before → After)</div>
            <div data-testid="clean-rows-diff" className="mt-1 text-base font-bold text-white">
              {ba.rows_before.toLocaleString()} → {ba.rows_after.toLocaleString()}
            </div>
            <div className="text-[11px] text-emerald-400">
              {ba.duplicates_removed} duplicates removed
            </div>
          </div>
          <div className="rounded-xl border border-[#2a2d3a] bg-[#0d0f12] p-3">
            <div className="text-[11px] text-[#9ca3af]">Columns (Before → After)</div>
            <div className="mt-1 text-base font-bold text-white">
              {ba.cols_before} → {ba.cols_after}
            </div>
            <div className="text-[11px] text-[#c7aaff]">
              {ba.empty_cols_dropped.length} empty cols dropped
            </div>
          </div>
          <div className="rounded-xl border border-[#2a2d3a] bg-[#0d0f12] p-3">
            <div className="text-[11px] text-[#9ca3af]">Missing Cells</div>
            <div className="mt-1 text-base font-bold text-white">
              {ba.nulls_before.toLocaleString()} → {ba.nulls_after.toLocaleString()}
            </div>
            <div className="text-[11px] text-[#9ca3af]">
              {ba.placeholders_normalized} placeholders normalized
            </div>
          </div>
          <div className="rounded-xl border border-[#2a2d3a] bg-[#0d0f12] p-3">
            <div className="text-[11px] text-[#9ca3af]">Formatting Fixes</div>
            <div className="mt-1 text-base font-bold text-white">
              {ba.whitespace_cells_trimmed.toLocaleString()}
            </div>
            <div className="text-[11px] text-[#c7aaff]">
              {ba.date_cols_parsed.length} date • {ba.numeric_cols_coerced.length} numeric parsed
            </div>
          </div>
        </div>
      </div>

      {/* Pending Risky Changes Requiring Approval */}
      <div className="rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-[#ffd21f]" />
            <h3 className="text-sm font-semibold text-white">
              Approval Required — Risky Changes ({cleaning.pending_approvals.length})
            </h3>
          </div>
          {cleaning.pending_approvals.length > 0 && (
            <button
              type="button"
              data-testid="apply-cleaning-btn"
              disabled={selected.length === 0 || applying}
              onClick={() => onApprove(selected)}
              className="qv-gradient-btn qv-keep-white inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
            >
              {applying ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <CheckCircle2 className="h-3.5 w-3.5" />
              )}
              Apply Selected ({selected.length})
            </button>
          )}
        </div>

        {cleaning.pending_approvals.length === 0 ? (
          <p className="text-xs text-emerald-400">
            No pending risky cleaning actions — all detected issues are handled or approved.
          </p>
        ) : (
          <div className="space-y-2">
            {cleaning.pending_approvals.map((act) => {
              const checked = selected.includes(act.action_id);
              return (
                <label
                  key={act.action_id}
                  data-testid={`pending-action-${act.action_id}`}
                  className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 text-xs transition-colors ${
                    checked
                      ? "border-[#6366f1] bg-[#6366f1]/15"
                      : "border-[#2a2d3a] bg-[#0d0f12] hover:border-[#6366f1]/60"
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleAction(act.action_id)}
                    className="mt-0.5 h-4 w-4 accent-[#6366f1]"
                  />
                  <div className="flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                          act.risk === "high"
                            ? "bg-red-500/20 text-red-300"
                            : act.risk === "medium"
                              ? "bg-amber-400/20 text-amber-200"
                              : "bg-sky-500/20 text-sky-300"
                        }`}
                      >
                        {act.risk} risk
                      </span>
                      <span className="font-mono text-[#c7aaff]">{act.column}</span>
                    </div>
                    <p className="mt-1 text-[#e5e7eb]">{act.description}</p>
                  </div>
                </label>
              );
            })}
          </div>
        )}
      </div>

      {/* Full Cleaning Log */}
      <div className="rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-4">
        <div className="mb-3 flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-[#c7aaff]" />
          <h3 className="text-sm font-semibold text-white">
            Cleaning Audit Log ({cleaning.cleaning_log.length} action(s))
          </h3>
        </div>
        {cleaning.cleaning_log.length === 0 ? (
          <p className="text-xs text-[#9ca3af]">
            Dataset arrived spotless — no automatic modifications were required.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-left text-xs">
              <thead className="border-b border-[#2a2d3a] text-[#9ca3af]">
                <tr>
                  <th className="px-3 py-2">Mode</th>
                  <th className="px-3 py-2">Rule</th>
                  <th className="px-3 py-2">Column</th>
                  <th className="px-3 py-2">Summary</th>
                  <th className="px-3 py-2 text-right">Affected</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#2a2d3a]/60">
                {cleaning.cleaning_log.map((entry, idx) => (
                  <tr key={idx}>
                    <td className="px-3 py-2">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                          entry.mode === "approved"
                            ? "bg-emerald-500/20 text-emerald-300"
                            : "bg-[#6366f1]/20 text-[#c7aaff]"
                        }`}
                      >
                        {entry.mode}
                      </span>
                    </td>
                    <td className="px-3 py-2 font-mono text-[#d1d5db]">{entry.rule}</td>
                    <td className="px-3 py-2 font-mono text-[#c7aaff]">{entry.column}</td>
                    <td className="px-3 py-2 text-[#e5e7eb]">{entry.summary}</td>
                    <td className="px-3 py-2 text-right">{entry.affected.toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
