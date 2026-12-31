"use client";

import { downloadCsv } from "@/lib/api";
import type { StoredMessage } from "@/lib/types";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  Download,
  Send,
  ShieldAlert,
  Sparkles,
  Table2,
} from "lucide-react";
import { useState } from "react";
import { DynamicChart } from "./DynamicChart";

interface ChatPanelProps {
  datasetName: string;
  messages: StoredMessage[];
  suggestedQuestions: string[];
  sending: boolean;
  error: string | null;
  onSend: (question: string) => void;
}

function renderInlineBold(text: string): React.ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, idx) =>
    part.startsWith("**") && part.endsWith("**") ? (
      <strong key={idx} className="font-semibold text-white">
        {part.slice(2, -2)}
      </strong>
    ) : (
      <span key={idx}>{part}</span>
    )
  );
}

function FormattedAnswer({ content }: { content: string }) {
  const lines = content.split("\n");
  return (
    <div className="space-y-1.5 leading-relaxed">
      {lines.map((line, i) => {
        const trimmed = line.trim();
        if (!trimmed) return <div key={i} className="h-1" />;
        if (trimmed.startsWith("- ")) {
          return (
            <div key={i} className="flex gap-2 pl-1">
              <span className="text-[#c7aaff]">•</span>
              <span>{renderInlineBold(trimmed.slice(2))}</span>
            </div>
          );
        }
        return <p key={i}>{renderInlineBold(line)}</p>;
      })}
    </div>
  );
}

function MessageCard({ msg }: { msg: StoredMessage }) {
  const [showSql, setShowSql] = useState(false);
  const [showTable, setShowTable] = useState(false);
  const meta = msg.metadata || {};

  if (msg.role === "user") {
    return (
      <div className="flex justify-end">
        <div
          data-testid="chat-msg-user"
          className="max-w-2xl rounded-2xl rounded-tr-sm border border-[#6366f1]/50 bg-[#6366f1]/20 px-4 py-3 text-sm text-white"
        >
          {msg.content}
        </div>
      </div>
    );
  }

  const rows = meta.data_rows || [];
  const cols = meta.data_columns || (rows[0] ? Object.keys(rows[0]) : []);
  const queries = meta.queries || [];
  const warnings = meta.data_warnings || [];
  const isGrounded = meta.grounding?.is_grounded ?? true;

  return (
    <div
      data-testid="chat-msg-assistant"
      className="rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-4 text-sm text-[#e5e7eb]"
    >
      <FormattedAnswer content={msg.content} />

      <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px]">
        {meta.blocked ? (
          <span
            data-testid="badge-blocked"
            className="inline-flex items-center gap-1 rounded-full border border-red-500/40 bg-red-500/15 px-2.5 py-0.5 font-semibold text-red-300"
          >
            <ShieldAlert className="h-3 w-3" /> Blocked by SQL Guard
          </span>
        ) : queries.length > 0 ? (
          <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 font-semibold text-emerald-300">
            <CheckCircle2 className="h-3 w-3" /> AST Verified • Read-Only
          </span>
        ) : null}

        {rows.length > 0 && (
          <span
            className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 font-semibold ${
              isGrounded
                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                : "border-amber-400/40 bg-amber-400/15 text-amber-200"
            }`}
          >
            {isGrounded ? "Grounded" : "Check Figures"}
          </span>
        )}

        {typeof meta.latency_ms === "number" && (
          <span className="text-[#9ca3af]">
            {Math.round(meta.latency_ms)} ms • {meta.token_usage?.total_tokens ?? 0} tokens •{" "}
            {meta.llm_backend || "offline"}
          </span>
        )}
      </div>

      {warnings.length > 0 && (
        <div className="mt-3 space-y-1 rounded-xl border border-amber-400/30 bg-amber-400/10 p-2.5 text-xs text-amber-100">
          {warnings.map((w, idx) => (
            <div key={idx} className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#ffd21f]" />
              <span>{w}</span>
            </div>
          ))}
        </div>
      )}

      {rows.length > 0 && meta.chart && <DynamicChart rows={rows} chart={meta.chart} />}

      {(queries.length > 0 || rows.length > 0) && (
        <div className="mt-3 flex flex-wrap gap-2">
          {queries.length > 0 && (
            <button
              type="button"
              data-testid="toggle-sql-btn"
              onClick={() => setShowSql((s) => !s)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#2a2d3a] bg-[#0d0f12] px-3 py-1.5 text-xs font-medium text-[#c7aaff] hover:border-[#6366f1]"
            >
              <Code2 className="h-3.5 w-3.5" />
              Inspect SQL
              {showSql ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            </button>
          )}
          {rows.length > 0 && (
            <button
              type="button"
              onClick={() => setShowTable((s) => !s)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#2a2d3a] bg-[#0d0f12] px-3 py-1.5 text-xs font-medium text-[#e5e7eb] hover:border-[#6366f1]"
            >
              <Table2 className="h-3.5 w-3.5" />
              Data Table ({rows.length} rows)
              {showTable ? (
                <ChevronUp className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>
          )}
          {rows.length > 0 && (
            <button
              type="button"
              onClick={() =>
                downloadCsv(rows, cols, `qryvix_${msg.message_id.slice(0, 8)}.csv`)
              }
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#2a2d3a] bg-[#0d0f12] px-3 py-1.5 text-xs font-medium text-[#ffd21f] hover:border-[#ffd21f]/60"
            >
              <Download className="h-3.5 w-3.5" />
              CSV
            </button>
          )}
        </div>
      )}

      {showSql && queries.length > 0 && (
        <div
          data-testid="sql-inspector-box"
          className="mt-2 space-y-2 rounded-xl border border-[#2a2d3a] bg-[#0d0f12] p-3"
        >
          {queries.map((q, idx) => {
            const v = meta.validation_results?.[idx];
            return (
              <div key={idx}>
                <div className="mb-1 text-[11px] text-[#9ca3af]">
                  Query {idx + 1}:{" "}
                  <span className={v?.is_valid === false ? "text-red-400" : "text-emerald-400"}>
                    {v?.is_valid === false ? `BLOCKED (${v.error_code})` : "VALID"}
                  </span>
                  {v?.limit_applied ? ` • LIMIT ${v.limit_applied}` : ""}
                </div>
                <pre className="overflow-x-auto rounded-lg bg-[#16181e] p-2.5 text-xs text-[#c7aaff]">
                  <code>{q}</code>
                </pre>
              </div>
            );
          })}
          {meta.tables_used && meta.tables_used.length > 0 && (
            <div className="text-[11px] text-[#9ca3af]">
              Tables used: {meta.tables_used.join(", ")}
            </div>
          )}
        </div>
      )}

      {showTable && rows.length > 0 && (
        <div className="mt-2 overflow-x-auto rounded-xl border border-[#2a2d3a] bg-[#0d0f12]">
          <table className="min-w-full text-left text-xs">
            <thead className="border-b border-[#2a2d3a] bg-[#16181e] text-[#9ca3af]">
              <tr>
                {cols.map((c) => (
                  <th key={c} className="whitespace-nowrap px-3 py-2 font-semibold">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-[#2a2d3a]/60">
              {rows.slice(0, 50).map((row, ri) => (
                <tr key={ri}>
                  {cols.map((c) => (
                    <td key={c} className="whitespace-nowrap px-3 py-2 text-[#e5e7eb]">
                      {row[c] === null || row[c] === undefined ? "—" : String(row[c])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function ChatPanel({
  datasetName,
  messages,
  suggestedQuestions,
  sending,
  error,
  onSend,
}: ChatPanelProps) {
  const [input, setInput] = useState("");

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || sending) return;
    onSend(trimmed);
    setInput("");
  }

  return (
    <div className="flex flex-col gap-4">
      {messages.length === 0 ? (
        <div className="rounded-2xl border border-[#2a2d3a] bg-[#16181e]/70 p-5">
          <div className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[#c7aaff]">
            <Sparkles className="h-4 w-4 text-[#ffd21f]" />
            Ask questions about {datasetName}
          </div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {suggestedQuestions.map((q) => (
              <button
                key={q}
                type="button"
                onClick={() => onSend(q)}
                className="rounded-xl border border-[#2a2d3a] bg-[#0d0f12] p-3 text-left text-xs leading-relaxed text-[#e5e7eb] transition-colors hover:border-[#6366f1]"
              >
                {q}
              </button>
            ))}
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          {messages.map((m) => (
            <MessageCard key={m.message_id} msg={m} />
          ))}
        </div>
      )}

      {sending && (
        <div className="flex items-center gap-2 rounded-xl border border-[#2a2d3a] bg-[#16181e] px-4 py-3 text-xs text-[#c7aaff]">
          <span className="h-2 w-2 animate-ping rounded-full bg-[#6366f1]" />
          Running SQLGlot-validated DuckDB query on {datasetName}…
        </div>
      )}

      {error && (
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-2.5 text-xs text-red-400">
          {error}
        </div>
      )}

      <form
        onSubmit={handleSubmit}
        className="sticky bottom-3 flex items-center gap-2 rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-2 shadow-xl focus-within:border-[#6366f1]"
      >
        <input
          type="text"
          data-testid="chat-input"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={`Ask a question about ${datasetName}...`}
          className="flex-1 bg-transparent px-3 py-2 text-sm text-white placeholder:text-[#6b7280] focus:outline-none"
        />
        <button
          type="submit"
          data-testid="chat-send-btn"
          disabled={sending || !input.trim()}
          className="qv-gradient-btn qv-keep-white inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-sm font-semibold text-white transition-all disabled:opacity-50"
        >
          <Send className="h-4 w-4" />
          <span className="hidden sm:inline">Ask</span>
        </button>
      </form>
    </div>
  );
}
