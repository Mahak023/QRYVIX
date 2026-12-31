"use client";

import { AuthModal } from "@/components/AuthModal";
import { ChatPanel } from "@/components/ChatPanel";
import { DataCleaningPanel } from "@/components/DataCleaningPanel";
import { DatasetOverviewPanel } from "@/components/DatasetOverviewPanel";
import { Sidebar } from "@/components/Sidebar";
import { api } from "@/lib/api";
import type {
  AuthTokenResponse,
  AuthenticatedUser,
  ChatSummary,
  CleaningReport,
  DatasetAnalysis,
  DatasetPreview,
  DatasetRecord,
  StoredMessage,
} from "@/lib/types";
import {
  BarChart3,
  Database,
  FileSpreadsheet,
  Loader2,
  Menu,
  MessageSquareText,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Table2,
  Trash2,
  Upload,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

type TabKey = "overview" | "chat" | "cleaning" | "schema";
const TOKEN_STORAGE_KEY = "qryvix_jwt_v2";
const THEME_STORAGE_KEY = "qryvix_theme";

export default function HomePage() {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const activeDsRef = useRef<string | null>(null);
  const fetchAbortRef = useRef<AbortController | null>(null);
  const pendingUploadAfterAuth = useRef(false);

  const [tab, setTab] = useState<TabKey>("overview");
  const [theme, setTheme] = useState<"dark" | "light">("dark");
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [authModalOpen, setAuthModalOpen] = useState(false);

  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<AuthenticatedUser | null>(null);
  const [llmBackend, setLlmBackend] = useState("offline");

  const [datasets, setDatasets] = useState<DatasetRecord[]>([]);
  const [activeDatasetId, setActiveDatasetId] = useState<string | null>(null);
  const [activeDataset, setActiveDataset] = useState<DatasetRecord | null>(null);
  const [analysis, setAnalysis] = useState<DatasetAnalysis | null>(null);
  const [cleaning, setCleaning] = useState<CleaningReport | null>(null);
  const [preview, setPreview] = useState<DatasetPreview | null>(null);
  const [previewTable, setPreviewTable] = useState<string>("data");

  const [chats, setChats] = useState<ChatSummary[]>([]);
  const [activeChatId, setActiveChatId] = useState<string | null>(null);
  const [messages, setMessages] = useState<StoredMessage[]>([]);

  const [uploading, setUploading] = useState(false);
  const [loadingSample, setLoadingSample] = useState(false);
  const [applyingClean, setApplyingClean] = useState(false);
  const [sendingChat, setSendingChat] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);

  activeDsRef.current = activeDatasetId;

  useEffect(() => {
    const savedTheme =
      typeof window !== "undefined" ? localStorage.getItem(THEME_STORAGE_KEY) : null;
    if (savedTheme === "light" || savedTheme === "dark") {
      setTheme(savedTheme);
      document.documentElement.setAttribute("data-theme", savedTheme);
    }
  }, []);

  function toggleTheme() {
    setTheme((prev) => {
      const next = prev === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem(THEME_STORAGE_KEY, next);
      return next;
    });
  }

  // Clear all dataset-specific UI state cleanly (prevents stale A -> B leaks!)
  const clearWorkspaceState = useCallback(() => {
    if (fetchAbortRef.current) {
      fetchAbortRef.current.abort();
      fetchAbortRef.current = null;
    }
    setAnalysis(null);
    setCleaning(null);
    setPreview(null);
    setPreviewTable("data");
    setChats([]);
    setActiveChatId(null);
    setMessages([]);
    setErrorMsg(null);
  }, []);

  // Load health + restore saved auth token
  useEffect(() => {
    api
      .health()
      .then((h) => setLlmBackend(h.llm_backend))
      .catch((err) =>
        setBootError(
          err instanceof Error
            ? `Backend unavailable at ${api.baseUrl}: ${err.message}`
            : `Unable to reach API at ${api.baseUrl}`
        )
      );

    const saved = typeof window !== "undefined" ? localStorage.getItem(TOKEN_STORAGE_KEY) : null;
    if (saved) {
      api
        .me(saved)
        .then((u) => {
          setToken(saved);
          setUser(u);
        })
        .catch(() => localStorage.removeItem(TOKEN_STORAGE_KEY));
    }
  }, []);

  const refreshDatasetList = useCallback(async (tok: string) => {
    const res = await api.listDatasets(tok);
    setDatasets(res.datasets);
    return res.datasets;
  }, []);

  // When authenticated, load user's datasets list
  useEffect(() => {
    if (!token) return;
    refreshDatasetList(token).catch(() => {
      /* ignore transient error */
    });
  }, [token, refreshDatasetList]);

  // Fetch full ready workspace bundle (strictly guarded by AbortController + activeDsRef)
  const loadReadyBundle = useCallback(
    async (tok: string, dsId: string, tableName = "data") => {
      if (fetchAbortRef.current) {
        fetchAbortRef.current.abort();
      }
      const controller = new AbortController();
      fetchAbortRef.current = controller;

      try {
        const [a, cl, pv, ch] = await Promise.all([
          api.getDatasetAnalysis(tok, dsId, controller.signal),
          api.getDatasetCleaning(tok, dsId, controller.signal),
          api.getDatasetPreview(tok, dsId, tableName, 50, controller.signal),
          api.listDatasetChats(tok, dsId, controller.signal),
        ]);
        if (controller.signal.aborted || activeDsRef.current !== dsId) return;
        setAnalysis(a);
        setCleaning(cl);
        setPreview(pv);
        setChats(ch.chats);
      } catch (err) {
        if (controller.signal.aborted || activeDsRef.current !== dsId) return;
        setErrorMsg(err instanceof Error ? err.message : "Failed to load dataset analysis.");
      }
    },
    []
  );

  // Switch active dataset cleanly (never keeps stale previous dataset results)
  const handleSelectDataset = useCallback(
    async (dsId: string) => {
      if (!token) return;
      clearWorkspaceState();
      setActiveDatasetId(dsId);
      activeDsRef.current = dsId;
      setTab("overview");
      try {
        const { dataset } = await api.getDataset(token, dsId);
        if (activeDsRef.current !== dsId) return;
        setActiveDataset(dataset);
        if (dataset.status === "ready") {
          await loadReadyBundle(token, dsId, "data");
        }
      } catch (err) {
        if (activeDsRef.current !== dsId) return;
        setErrorMsg(err instanceof Error ? err.message : "Unable to load selected dataset.");
      }
    },
    [token, clearWorkspaceState, loadReadyBundle]
  );

  // Poll active dataset status while processing
  useEffect(() => {
    if (!token || !activeDatasetId || !activeDataset) return;
    if (!["uploading", "cleaning", "analyzing"].includes(activeDataset.status)) return;

    const dsId = activeDatasetId;
    const timer = window.setInterval(async () => {
      try {
        const { dataset } = await api.getDataset(token, dsId);
        if (activeDsRef.current !== dsId) return;
        setActiveDataset(dataset);
        setDatasets((prev) => prev.map((d) => (d.dataset_id === dsId ? dataset : d)));
        if (dataset.status === "ready") {
          window.clearInterval(timer);
          await loadReadyBundle(token, dsId, "data");
        } else if (dataset.status === "failed" || dataset.status === "cancelled") {
          window.clearInterval(timer);
        }
      } catch {
        // retry on next tick
      }
    }, 600);

    return () => window.clearInterval(timer);
  }, [token, activeDatasetId, activeDataset?.status, loadReadyBundle]);

  // Reload preview table when switching between data / raw_data / extra sheets
  async function handlePreviewTableChange(nextTable: string) {
    if (!token || !activeDatasetId) return;
    setPreviewTable(nextTable);
    try {
      const pv = await api.getDatasetPreview(token, activeDatasetId, nextTable, 50);
      if (activeDsRef.current === activeDatasetId) setPreview(pv);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Preview failed.");
    }
  }

  function handleAuthenticated(auth: AuthTokenResponse) {
    setToken(auth.access_token);
    setUser(auth.user);
    localStorage.setItem(TOKEN_STORAGE_KEY, auth.access_token);
    clearWorkspaceState();
    setActiveDatasetId(null);
    setActiveDataset(null);
    if (pendingUploadAfterAuth.current) {
      pendingUploadAfterAuth.current = false;
      window.setTimeout(() => fileInputRef.current?.click(), 100);
    }
  }

  function handleSignOut() {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    clearWorkspaceState();
    setToken(null);
    setUser(null);
    setDatasets([]);
    setActiveDatasetId(null);
    setActiveDataset(null);
  }

  function handleNewAnalysis() {
    clearWorkspaceState();
    setActiveDatasetId(null);
    setActiveDataset(null);
    setTab("overview");
  }

  function triggerFilePicker() {
    if (!token) {
      pendingUploadAfterAuth.current = true;
      setAuthModalOpen(true);
      return;
    }
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
      fileInputRef.current.click();
    }
  }

  async function handleFilesSelected(e: React.ChangeEvent<HTMLInputElement>) {
    const files = e.target.files;
    if (!files || files.length === 0 || !token) return;
    setUploading(true);
    setErrorMsg(null);
    let lastCreated: DatasetRecord | null = null;
    try {
      for (const file of Array.from(files)) {
        const res = await api.uploadDataset(token, file);
        lastCreated = res.dataset;
      }
      await refreshDatasetList(token);
      if (lastCreated) {
        clearWorkspaceState();
        setActiveDatasetId(lastCreated.dataset_id);
        activeDsRef.current = lastCreated.dataset_id;
        setActiveDataset(lastCreated);
        setTab("overview");
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  }

  async function handleLoadSample() {
    if (!token) {
      setAuthModalOpen(true);
      return;
    }
    setLoadingSample(true);
    setErrorMsg(null);
    try {
      const res = await api.loadSampleDataset(token);
      await refreshDatasetList(token);
      clearWorkspaceState();
      setActiveDatasetId(res.dataset.dataset_id);
      activeDsRef.current = res.dataset.dataset_id;
      setActiveDataset(res.dataset);
      setTab("overview");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load sample dataset.");
    } finally {
      setLoadingSample(false);
    }
  }

  async function handleDeleteDataset(dsId: string) {
    if (!token) return;
    try {
      await api.deleteDataset(token, dsId);
      const nextList = await refreshDatasetList(token);
      if (activeDatasetId === dsId) {
        clearWorkspaceState();
        if (nextList.length > 0) {
          await handleSelectDataset(nextList[0].dataset_id);
        } else {
          setActiveDatasetId(null);
          setActiveDataset(null);
        }
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to delete dataset.");
    }
  }

  async function handleCancelJob() {
    if (!token || !activeDatasetId) return;
    const res = await api.cancelDataset(token, activeDatasetId);
    setActiveDataset(res.dataset);
    await refreshDatasetList(token);
  }

  async function handleRetryOrRefresh() {
    if (!token || !activeDatasetId) return;
    setErrorMsg(null);
    const res = await api.refreshDataset(token, activeDatasetId);
    setActiveDataset(res.dataset);
    await refreshDatasetList(token);
  }

  async function handleApproveCleaning(actionIds: string[]) {
    if (!token || !activeDatasetId) return;
    setApplyingClean(true);
    setErrorMsg(null);
    try {
      const res = await api.approveCleaning(token, activeDatasetId, actionIds);
      if (activeDsRef.current !== activeDatasetId) return;
      setCleaning(res.cleaning);
      setAnalysis(res.analysis);
      setActiveDataset(res.dataset);
      const pv = await api.getDatasetPreview(token, activeDatasetId, previewTable, 50);
      setPreview(pv);
      await refreshDatasetList(token);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to apply cleaning changes.");
    } finally {
      setApplyingClean(false);
    }
  }

  async function handleDownloadDataset(version: "cleaned" | "original") {
    if (!token || !activeDataset) return;
    const fallback =
      version === "original"
        ? `original_${activeDataset.original_filename}`
        : `${activeDataset.name.replace(/\s+/g, "_")}_cleaned.csv`;
    try {
      await api.downloadDatasetFile(token, activeDataset.dataset_id, version, fallback);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Download failed.");
    }
  }

  async function handleSendChat(question: string) {
    if (!token || !activeDatasetId) return;
    const dsId = activeDatasetId;
    setSendingChat(true);
    setErrorMsg(null);
    const optimistic: StoredMessage = {
      message_id: `tmp-${Date.now()}`,
      role: "user",
      content: question,
      metadata: {},
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimistic]);
    try {
      const res = await api.datasetChat(token, dsId, {
        question,
        chat_id: activeChatId,
      });
      if (activeDsRef.current !== dsId) return;
      setActiveChatId(res.chat_id);
      setMessages((prev) => [
        ...prev,
        {
          message_id: `asst-${Date.now()}`,
          role: "assistant",
          content: res.response.answer,
          metadata: res.response,
          created_at: new Date().toISOString(),
        },
      ]);
      const ch = await api.listDatasetChats(token, dsId);
      if (activeDsRef.current === dsId) setChats(ch.chats);
    } catch (err) {
      if (activeDsRef.current === dsId) {
        setErrorMsg(err instanceof Error ? err.message : "Query failed.");
      }
    } finally {
      if (activeDsRef.current === dsId) setSendingChat(false);
    }
  }

  async function handleSelectChat(chatId: string) {
    if (!token || !activeDatasetId) return;
    const dsId = activeDatasetId;
    try {
      const data = await api.getDatasetChat(token, dsId, chatId);
      if (activeDsRef.current !== dsId) return;
      setActiveChatId(chatId);
      setMessages(data.messages);
      setTab("chat");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Unable to load chat.");
    }
  }

  async function handleExportChat(format: "md" | "json") {
    if (!token || !activeDatasetId || !activeChatId) return;
    try {
      await api.downloadDatasetExport(token, activeDatasetId, activeChatId, format);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Export failed.");
    }
  }

  const isProcessing =
    activeDataset && ["uploading", "cleaning", "analyzing"].includes(activeDataset.status);
  const pendingCount = cleaning?.pending_approvals.length ?? 0;

  return (
    <div className="flex min-h-screen bg-[#0d0f12] text-white">
      {/* Real hidden multi-file picker */}
      <input
        ref={fileInputRef}
        data-testid="file-upload-input"
        type="file"
        accept=".csv,.xlsx,.xls"
        multiple
        onChange={handleFilesSelected}
        className="hidden"
      />

      <Sidebar
        openMobile={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
        user={user}
        theme={theme}
        onToggleTheme={toggleTheme}
        datasets={datasets}
        activeDatasetId={activeDatasetId}
        onSelectDataset={handleSelectDataset}
        onDeleteDataset={handleDeleteDataset}
        onTriggerUpload={triggerFilePicker}
        uploading={uploading}
        chats={chats}
        activeChatId={activeChatId}
        onNewAnalysis={handleNewAnalysis}
        onSelectChat={handleSelectChat}
        onExport={handleExportChat}
        onOpenAuth={() => {
          setMobileMenuOpen(false);
          setAuthModalOpen(true);
        }}
        onSignOut={handleSignOut}
        llmBackend={llmBackend}
      />

      <main className="min-w-0 flex-1 px-4 py-5 sm:px-6 lg:px-8">
        {/* Top Header */}
        <header className="mb-5 flex flex-wrap items-center justify-between gap-3 border-b border-[#2a2d3a] pb-4">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open menu"
              className="rounded-lg border border-[#2a2d3a] bg-[#16181e] p-2 text-white lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/qryvix-icon.png"
              alt="QRYVIX Icon"
              data-testid="header-icon"
              className="h-10 w-10 shrink-0 object-contain"
            />
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="qv-gradient-btn qv-keep-white rounded-full px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-white">
                  QRYVIX
                </span>
                {activeDataset && (
                  <span
                    data-testid="active-dataset-badge"
                    className="inline-flex items-center gap-1 rounded-full border border-[#6366f1]/45 bg-[#6366f1]/15 px-2.5 py-0.5 text-[10px] font-semibold text-[#c7aaff]"
                  >
                    <Database className="h-3 w-3" /> {activeDataset.name}
                  </span>
                )}
              </div>
              <h1 className="mt-1 text-xl font-bold tracking-tight sm:text-2xl">
                <span className="qv-gradient-text">Ask. Analyze. Understand.</span>
              </h1>
              <p className="text-xs text-[#9ca3af]">
                AI-Powered Business Intelligence Platform
              </p>
            </div>
          </div>

          {activeDataset && (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                data-testid="refresh-dataset-btn"
                onClick={handleRetryOrRefresh}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#2a2d3a] bg-[#16181e] px-3 py-1.5 text-xs font-medium text-[#e5e7eb] hover:border-[#6366f1]"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Refresh
              </button>
              <button
                type="button"
                data-testid="delete-active-dataset-btn"
                onClick={() => handleDeleteDataset(activeDataset.dataset_id)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#2a2d3a] bg-[#16181e] px-3 py-1.5 text-xs font-medium text-red-400 hover:border-red-500/60"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Delete
              </button>
            </div>
          )}
        </header>

        {bootError && (
          <div className="mb-4 flex items-center gap-2 rounded-xl border border-red-500/40 bg-red-500/10 p-3 text-xs text-red-400">
            <ShieldAlert className="h-4 w-4 shrink-0" />
            <span>{bootError}</span>
          </div>
        )}

        {errorMsg && (
          <div className="mb-4 flex items-center justify-between gap-2 rounded-xl border border-red-500/40 bg-red-500/10 px-3 py-2.5 text-xs text-red-400">
            <span>{errorMsg}</span>
            <button
              type="button"
              onClick={() => setErrorMsg(null)}
              className="rounded px-2 py-0.5 hover:bg-red-500/20"
            >
              Dismiss
            </button>
          </div>
        )}

        {/* EMPTY / NEW ANALYSIS UPLOAD WORKSPACE */}
        {!activeDataset ? (
          <section className="mx-auto max-w-2xl rounded-2xl border border-dashed border-[#6366f1]/60 bg-[#16181e] p-8 text-center">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={theme === "light" ? "/qryvix-logo.png" : "/qryvix-logo-dark.png"}
              alt="QRYVIX"
              className="mx-auto mb-4 h-auto w-32 object-contain"
            />
            <h2 className="text-xl font-bold text-white">Start a New Dataset Analysis</h2>
            <p className="mx-auto mt-2 max-w-md text-xs leading-relaxed text-[#9ca3af]">
              Upload any <strong>CSV, XLSX, or XLS</strong> dataset. QRYVIX creates an isolated
              DuckDB workspace, automatically cleans safe issues, generates KPIs, trends,
              correlations, anomalies, and connects your AI Analyst strictly to that dataset.
            </p>
            <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
              <button
                type="button"
                data-testid="empty-upload-btn"
                onClick={triggerFilePicker}
                disabled={uploading}
                className="qv-gradient-btn qv-keep-white inline-flex items-center gap-2 rounded-xl px-5 py-2.5 text-sm font-semibold text-white"
              >
                {uploading ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Upload className="h-4 w-4" />
                )}
                Upload CSV / XLSX / XLS
              </button>
              <button
                type="button"
                data-testid="load-sample-btn"
                onClick={handleLoadSample}
                disabled={loadingSample}
                className="inline-flex items-center gap-2 rounded-xl border border-[#2a2d3a] bg-[#0d0f12] px-4 py-2.5 text-xs font-semibold text-[#c7aaff] hover:border-[#6366f1]"
              >
                {loadingSample ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <FileSpreadsheet className="h-4 w-4" />
                )}
                Load Sample Dataset
              </button>
            </div>
            <p className="mt-4 text-[11px] text-[#6b7280]">
              Original files are always preserved untouched • Max 50 MB • Strict read-only SQL
            </p>
          </section>
        ) : isProcessing ? (
          /* LIVE ASYNC PROGRESS PANEL */
          <section
            data-testid="processing-panel"
            className="mx-auto max-w-xl rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-6"
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Loader2 className="h-5 w-5 animate-spin text-[#6366f1]" />
                <h2 className="text-base font-bold text-white">
                  Analyzing {activeDataset.name}…
                </h2>
              </div>
              <span className="text-sm font-bold text-[#c7aaff]">
                {activeDataset.progress_pct}%
              </span>
            </div>
            <div className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-[#0d0f12]">
              <div
                className="qv-gradient-btn h-full transition-all duration-300"
                style={{ width: `${activeDataset.progress_pct}%` }}
              />
            </div>
            <p className="mt-3 text-xs text-[#9ca3af]">{activeDataset.stage_message}</p>
            <div className="mt-4 flex justify-end">
              <button
                type="button"
                data-testid="cancel-job-btn"
                onClick={handleCancelJob}
                className="inline-flex items-center gap-1.5 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-1.5 text-xs font-semibold text-red-400 hover:bg-red-500/20"
              >
                <XCircle className="h-3.5 w-3.5" />
                Cancel Analysis
              </button>
            </div>
          </section>
        ) : activeDataset.status === "failed" || activeDataset.status === "cancelled" ? (
          /* FAILURE / CANCELLED PANEL WITH RETRY */
          <section className="mx-auto max-w-xl rounded-2xl border border-red-500/40 bg-[#16181e] p-6">
            <h2 className="text-base font-bold text-red-400">
              Dataset {activeDataset.status === "cancelled" ? "Cancelled" : "Analysis Failed"}
            </h2>
            <p className="mt-2 text-xs text-[#e5e7eb]">
              {activeDataset.error_message || activeDataset.stage_message}
            </p>
            <div className="mt-4 flex gap-2">
              <button
                type="button"
                data-testid="retry-job-btn"
                onClick={handleRetryOrRefresh}
                className="qv-gradient-btn qv-keep-white inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-xs font-semibold text-white"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Retry Analysis
              </button>
              <button
                type="button"
                onClick={() => handleDeleteDataset(activeDataset.dataset_id)}
                className="rounded-lg border border-[#2a2d3a] bg-[#0d0f12] px-4 py-2 text-xs font-semibold text-[#e5e7eb]"
              >
                Remove Dataset
              </button>
            </div>
          </section>
        ) : (
          /* READY DATASET WORKSPACE */
          <>
            <nav
              aria-label="Dataset workspace tabs"
              className="mb-5 flex flex-wrap gap-2 border-b border-[#2a2d3a] pb-3"
            >
              {[
                { key: "overview" as TabKey, label: "Overview & Insights", icon: BarChart3 },
                { key: "chat" as TabKey, label: "AI Analyst Chat", icon: MessageSquareText },
                {
                  key: "cleaning" as TabKey,
                  label: `Data Cleaning${pendingCount > 0 ? ` (${pendingCount})` : ""}`,
                  icon: Sparkles,
                },
                { key: "schema" as TabKey, label: "Schema & Preview", icon: Table2 },
              ].map((item) => {
                const Icon = item.icon;
                const active = tab === item.key;
                return (
                  <button
                    key={item.key}
                    type="button"
                    data-testid={`tab-${item.key}`}
                    onClick={() => setTab(item.key)}
                    className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-semibold transition-colors ${
                      active
                        ? "qv-gradient-btn qv-keep-white text-white"
                        : "border border-[#2a2d3a] bg-[#16181e] text-[#9ca3af] hover:text-white"
                    }`}
                  >
                    <Icon className="h-4 w-4" />
                    {item.label}
                  </button>
                );
              })}
            </nav>

            {tab === "overview" && analysis && <DatasetOverviewPanel analysis={analysis} />}
            {tab === "overview" && !analysis && (
              <div className="flex items-center gap-2 text-xs text-[#9ca3af]">
                <Loader2 className="h-4 w-4 animate-spin" /> Loading analysis…
              </div>
            )}

            {tab === "chat" && (
              <ChatPanel
                datasetName={activeDataset.name}
                messages={messages}
                suggestedQuestions={analysis?.suggested_questions || []}
                sending={sendingChat}
                error={errorMsg}
                onSend={handleSendChat}
              />
            )}

            {tab === "cleaning" && cleaning && (
              <DataCleaningPanel
                datasetName={activeDataset.name}
                cleaning={cleaning}
                applying={applyingClean}
                onApprove={handleApproveCleaning}
                onDownload={handleDownloadDataset}
              />
            )}

            {tab === "schema" && (
              <div className="space-y-5">
                <div className="rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-4">
                  <div className="mb-3 flex items-center gap-2">
                    <ShieldCheck className="h-4 w-4 text-[#c7aaff]" />
                    <h3 className="text-sm font-semibold text-white">
                      Schema &amp; Quality Profile ({analysis?.columns.length ?? 0} columns)
                    </h3>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="min-w-full text-left text-xs">
                      <thead className="border-b border-[#2a2d3a] text-[#9ca3af]">
                        <tr>
                          <th className="px-3 py-2">Column</th>
                          <th className="px-3 py-2">DuckDB Type</th>
                          <th className="px-3 py-2">Role</th>
                          <th className="px-3 py-2 text-right">Nulls</th>
                          <th className="px-3 py-2 text-right">Null %</th>
                          <th className="px-3 py-2 text-right">Distinct</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#2a2d3a]/60">
                        {(analysis?.columns || []).map((col) => (
                          <tr key={col.name}>
                            <td className="px-3 py-2 font-mono text-[#c7aaff]">{col.name}</td>
                            <td className="px-3 py-2 text-[#d1d5db]">{col.type}</td>
                            <td className="px-3 py-2 capitalize text-[#9ca3af]">{col.role}</td>
                            <td className="px-3 py-2 text-right">{col.null_count}</td>
                            <td className="px-3 py-2 text-right">{col.null_pct}%</td>
                            <td className="px-3 py-2 text-right">{col.distinct_count}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="rounded-2xl border border-[#2a2d3a] bg-[#16181e] p-4">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold text-white">
                      Data Preview ({preview?.total_rows.toLocaleString() ?? 0} total rows)
                    </h3>
                    <div className="flex flex-wrap gap-1.5">
                      {(activeDataset.tables || ["data", "raw_data"]).map((tbl) => (
                        <button
                          key={tbl}
                          type="button"
                          onClick={() => handlePreviewTableChange(tbl)}
                          className={`rounded-lg px-2.5 py-1 text-xs font-medium ${
                            previewTable === tbl
                              ? "qv-gradient-btn qv-keep-white text-white"
                              : "border border-[#2a2d3a] bg-[#0d0f12] text-[#9ca3af]"
                          }`}
                        >
                          {tbl === "data" ? "Cleaned (data)" : tbl}
                        </button>
                      ))}
                    </div>
                  </div>
                  {preview && (
                    <div className="overflow-x-auto rounded-xl border border-[#2a2d3a] bg-[#0d0f12]">
                      <table className="min-w-full text-left text-xs">
                        <thead className="border-b border-[#2a2d3a] bg-[#16181e] text-[#9ca3af]">
                          <tr>
                            {preview.columns.map((c) => (
                              <th key={c} className="whitespace-nowrap px-3 py-2 font-semibold">
                                {c}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#2a2d3a]/60">
                          {preview.rows.slice(0, 30).map((row, ri) => (
                            <tr key={ri}>
                              {preview.columns.map((c) => (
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
              </div>
            )}
          </>
        )}
      </main>

      <AuthModal
        open={authModalOpen}
        theme={theme}
        onClose={() => {
          pendingUploadAfterAuth.current = false;
          setAuthModalOpen(false);
        }}
        onAuthenticated={handleAuthenticated}
      />
    </div>
  );
}
