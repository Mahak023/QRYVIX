"use client";

import type { AuthenticatedUser, ChatSummary, DatasetRecord } from "@/lib/types";
import {
  Database,
  Download,
  Loader2,
  LogIn,
  LogOut,
  MessageSquare,
  Moon,
  Plus,
  ShieldCheck,
  Sun,
  Trash2,
  Upload,
  X,
} from "lucide-react";

interface SidebarProps {
  openMobile: boolean;
  onCloseMobile: () => void;
  user: AuthenticatedUser | null;
  theme: "dark" | "light";
  onToggleTheme: () => void;
  datasets: DatasetRecord[];
  activeDatasetId: string | null;
  onSelectDataset: (datasetId: string) => void;
  onDeleteDataset: (datasetId: string) => void;
  onTriggerUpload: () => void;
  uploading: boolean;
  chats: ChatSummary[];
  activeChatId: string | null;
  onNewAnalysis: () => void;
  onSelectChat: (chatId: string) => void;
  onExport: (format: "md" | "json") => void;
  onOpenAuth: () => void;
  onSignOut: () => void;
  llmBackend: string;
}

function statusDot(status: DatasetRecord["status"]) {
  if (status === "ready") return "bg-emerald-400";
  if (status === "failed" || status === "cancelled") return "bg-red-400";
  return "bg-amber-400 animate-pulse";
}

export function Sidebar({
  openMobile,
  onCloseMobile,
  user,
  theme,
  onToggleTheme,
  datasets,
  activeDatasetId,
  onSelectDataset,
  onDeleteDataset,
  onTriggerUpload,
  uploading,
  chats,
  activeChatId,
  onNewAnalysis,
  onSelectChat,
  onExport,
  onOpenAuth,
  onSignOut,
  llmBackend,
}: SidebarProps) {
  const logoSrc = theme === "light" ? "/qryvix-logo.png" : "/qryvix-logo-dark.png";

  const content = (
    <aside className="flex h-full w-72 flex-col border-r border-[#2a2d3a] bg-[#16181e] p-4">
      <div className="mb-3 flex items-start justify-between gap-2">
        <div className="flex flex-1 justify-center pt-1">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={logoSrc}
            alt="QRYVIX — Ask. Analyze. Understand."
            data-testid="sidebar-logo"
            className="h-auto w-32 object-contain"
          />
        </div>
        <div className="flex flex-col gap-1">
          <button
            type="button"
            data-testid="theme-toggle-btn"
            onClick={onToggleTheme}
            title={theme === "dark" ? "Switch to Light Mode" : "Switch to Dark Mode"}
            aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
            className="rounded-lg border border-[#2a2d3a] bg-[#0d0f12] p-1.5 text-[#9ca3af] hover:border-[#6366f1] hover:text-white"
          >
            {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close sidebar"
            className="rounded-lg p-1.5 text-[#9ca3af] hover:bg-[#2a2d3a] hover:text-white lg:hidden"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* User / Auth status */}
      <div className="mb-3 rounded-xl border border-[#2a2d3a] bg-[#0d0f12] p-2.5">
        {user ? (
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="truncate text-xs font-semibold text-white">{user.display_name}</div>
              <div className="truncate text-[10px] text-[#9ca3af]">
                {user.is_guest ? "Isolated Guest Session" : user.email}
              </div>
            </div>
            <button
              type="button"
              onClick={onSignOut}
              title="Sign out"
              aria-label="Sign out"
              className="rounded-lg p-1.5 text-[#9ca3af] hover:bg-[#2a2d3a] hover:text-white"
            >
              <LogOut className="h-4 w-4" />
            </button>
          </div>
        ) : (
          <button
            type="button"
            data-testid="sidebar-auth-btn"
            onClick={onOpenAuth}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-[#6366f1]/15 py-2 text-xs font-semibold text-[#c7aaff] hover:bg-[#6366f1]/25"
          >
            <LogIn className="h-3.5 w-3.5" />
            Sign In / Guest Demo
          </button>
        )}
      </div>

      {/* Primary Workspace Actions */}
      <div className="mb-4 space-y-2">
        <button
          type="button"
          data-testid="upload-dataset-btn"
          disabled={uploading}
          onClick={() => {
            onTriggerUpload();
            onCloseMobile();
          }}
          className="qv-gradient-btn qv-keep-white flex w-full items-center justify-center gap-2 rounded-xl py-2.5 text-sm font-semibold text-white transition-all disabled:opacity-60"
        >
          {uploading ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <Upload className="h-4 w-4" />
          )}
          {uploading ? "Uploading…" : "Upload Dataset"}
        </button>

        <button
          type="button"
          data-testid="new-analysis-btn"
          onClick={() => {
            onNewAnalysis();
            onCloseMobile();
          }}
          className="flex w-full items-center justify-center gap-2 rounded-xl border border-[#2a2d3a] bg-[#0d0f12] py-2 text-xs font-semibold text-[#e5e7eb] transition-colors hover:border-[#6366f1]"
        >
          <Plus className="h-3.5 w-3.5" />
          New Analysis
        </button>
      </div>

      {/* Datasets List */}
      <div className="mb-1.5 flex items-center justify-between">
        <span className="text-[10px] font-semibold uppercase tracking-wider text-[#9ca3af]">
          Datasets ({datasets.length})
        </span>
      </div>
      <div className="mb-3 max-h-44 space-y-1 overflow-y-auto pr-1">
        {datasets.length === 0 ? (
          <p className="py-2 text-xs text-[#6b7280]">No datasets uploaded yet.</p>
        ) : (
          datasets.map((ds) => {
            const active = ds.dataset_id === activeDatasetId;
            return (
              <div
                key={ds.dataset_id}
                data-testid={`dataset-item-${ds.dataset_id}`}
                className={`flex items-center gap-1.5 rounded-xl border px-2 py-2 transition-colors ${
                  active
                    ? "border-[#6366f1] bg-[#6366f1]/15 text-[#c7aaff]"
                    : "border-transparent text-[#d1d5db] hover:bg-[#1e2029]"
                }`}
              >
                <button
                  type="button"
                  onClick={() => {
                    onSelectDataset(ds.dataset_id);
                    onCloseMobile();
                  }}
                  className="flex min-w-0 flex-1 items-center gap-2 text-left"
                >
                  <Database className="h-3.5 w-3.5 shrink-0 opacity-80" />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${statusDot(ds.status)}`} />
                      <span className="truncate text-xs font-medium">{ds.name}</span>
                    </div>
                    <div className="truncate text-[10px] text-[#9ca3af]">
                      {ds.status === "ready"
                        ? `${ds.clean_rows.toLocaleString()} rows × ${ds.clean_cols} cols`
                        : `${ds.status} ${ds.progress_pct}%`}
                    </div>
                  </div>
                </button>
                <button
                  type="button"
                  onClick={() => onDeleteDataset(ds.dataset_id)}
                  aria-label={`Delete dataset ${ds.name}`}
                  title="Delete dataset"
                  className="rounded p-1 opacity-60 hover:bg-red-500/20 hover:text-red-300 hover:opacity-100"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            );
          })
        )}
      </div>

      {/* Dataset-scoped Chat History */}
      <div className="mb-1.5 border-t border-[#2a2d3a] pt-2.5 text-[10px] font-semibold uppercase tracking-wider text-[#9ca3af]">
        Dataset Chats
      </div>
      <div className="flex-1 space-y-1 overflow-y-auto pr-1">
        {chats.length === 0 ? (
          <p className="py-2 text-xs text-[#6b7280]">
            {activeDatasetId ? "No questions asked yet." : "Select or upload a dataset."}
          </p>
        ) : (
          chats.map((chat) => {
            const active = chat.chat_id === activeChatId;
            return (
              <button
                key={chat.chat_id}
                type="button"
                onClick={() => {
                  onSelectChat(chat.chat_id);
                  onCloseMobile();
                }}
                className={`flex w-full items-center gap-2 rounded-xl border px-2.5 py-2 text-left text-xs transition-colors ${
                  active
                    ? "border-[#6366f1] bg-[#6366f1]/15 text-[#c7aaff]"
                    : "border-transparent text-[#d1d5db] hover:bg-[#1e2029]"
                }`}
              >
                <MessageSquare className="h-3.5 w-3.5 shrink-0 opacity-70" />
                <span className="truncate">{chat.title}</span>
              </button>
            );
          })
        )}
      </div>

      {/* Report Downloads */}
      {activeDatasetId && activeChatId && user && (
        <div className="mt-2 space-y-1.5 border-t border-[#2a2d3a] pt-2.5">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[#9ca3af]">
            Export Analysis
          </div>
          <button
            type="button"
            onClick={() => onExport("md")}
            className="flex w-full items-center gap-2 rounded-lg border border-[#2a2d3a] bg-[#0d0f12] px-3 py-1.5 text-xs text-[#e5e7eb] hover:border-[#6366f1]"
          >
            <Download className="h-3.5 w-3.5 text-[#c7aaff]" />
            Markdown Report (.md)
          </button>
          <button
            type="button"
            onClick={() => onExport("json")}
            className="flex w-full items-center gap-2 rounded-lg border border-[#2a2d3a] bg-[#0d0f12] px-3 py-1.5 text-xs text-[#e5e7eb] hover:border-[#6366f1]"
          >
            <Download className="h-3.5 w-3.5 text-[#ffd21f]" />
            JSON Audit (.json)
          </button>
        </div>
      )}

      {/* Security footer */}
      <div className="mt-3 border-t border-[#2a2d3a] pt-2.5 text-[11px] leading-relaxed text-[#9ca3af]">
        <div className="mb-0.5 flex items-center gap-1.5 text-emerald-500">
          <ShieldCheck className="h-3.5 w-3.5" />
          SQLGlot AST Read-Only
        </div>
        <div>Engine: {llmBackend === "groq" ? "Live Groq LLM" : "Dynamic SQL Engine"}</div>
      </div>
    </aside>
  );

  return (
    <>
      <div className="hidden h-screen shrink-0 lg:sticky lg:top-0 lg:block">{content}</div>
      {openMobile && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div className="fixed inset-0 bg-black/70" onClick={onCloseMobile} />
          <div className="relative z-10 h-full">{content}</div>
        </div>
      )}
    </>
  );
}
