import type {
  AnalystResponse,
  AuthTokenResponse,
  AuthenticatedUser,
  ChatSummary,
  CleaningReport,
  DatasetAnalysis,
  DatasetPreview,
  DatasetRecord,
  HealthInfo,
  StoredMessage,
} from "./types";

const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null
): Promise<T> {
  const headers = new Headers(options.headers);
  const isFormData = typeof FormData !== "undefined" && options.body instanceof FormData;
  if (!isFormData && !headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    cache: "no-store",
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = (await res.json()) as { detail?: string };
      if (data?.detail) detail = data.detail;
    } catch {
      // ignore non-JSON body
    }
    throw new ApiError(detail, res.status);
  }
  return (await res.json()) as T;
}

export const api = {
  baseUrl: API_BASE,

  health: () => request<HealthInfo>("/api/v1/health"),

  // Auth
  register: (email: string, password: string, displayName: string) =>
    request<AuthTokenResponse>("/api/v1/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password, display_name: displayName }),
    }),
  login: (email: string, password: string) =>
    request<AuthTokenResponse>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  guest: (displayName = "Demo Analyst") =>
    request<AuthTokenResponse>("/api/v1/auth/guest", {
      method: "POST",
      body: JSON.stringify({ display_name: displayName }),
    }),
  me: (token: string) => request<AuthenticatedUser>("/api/v1/auth/me", {}, token),

  // Dynamic Datasets
  uploadDataset: (token: string, file: File, name?: string) => {
    const fd = new FormData();
    fd.append("file", file);
    if (name?.trim()) fd.append("name", name.trim());
    return request<{ dataset: DatasetRecord }>("/api/v1/datasets/upload", { method: "POST", body: fd }, token);
  },
  loadSampleDataset: (token: string) =>
    request<{ dataset: DatasetRecord }>("/api/v1/datasets/load-sample", { method: "POST" }, token),
  listDatasets: (token: string, signal?: AbortSignal) =>
    request<{ datasets: DatasetRecord[] }>("/api/v1/datasets", { signal }, token),
  getDataset: (token: string, datasetId: string, signal?: AbortSignal) =>
    request<{ dataset: DatasetRecord }>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}`,
      { signal },
      token
    ),
  getDatasetAnalysis: (token: string, datasetId: string, signal?: AbortSignal) =>
    request<DatasetAnalysis>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}/analysis`,
      { signal },
      token
    ),
  getDatasetCleaning: (token: string, datasetId: string, signal?: AbortSignal) =>
    request<CleaningReport>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}/cleaning`,
      { signal },
      token
    ),
  approveCleaning: (token: string, datasetId: string, actionIds: string[]) =>
    request<{
      applied_action_ids: string[];
      cleaning: CleaningReport;
      analysis: DatasetAnalysis;
      dataset: DatasetRecord;
    }>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}/cleaning/approve`,
      { method: "POST", body: JSON.stringify({ action_ids: actionIds }) },
      token
    ),
  getDatasetPreview: (
    token: string,
    datasetId: string,
    table = "data",
    limit = 50,
    signal?: AbortSignal
  ) =>
    request<DatasetPreview>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}/preview?table=${encodeURIComponent(table)}&limit=${limit}`,
      { signal },
      token
    ),
  cancelDataset: (token: string, datasetId: string) =>
    request<{ dataset: DatasetRecord }>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}/cancel`,
      { method: "POST" },
      token
    ),
  retryDataset: (token: string, datasetId: string) =>
    request<{ dataset: DatasetRecord }>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}/retry`,
      { method: "POST" },
      token
    ),
  refreshDataset: (token: string, datasetId: string) =>
    request<{ dataset: DatasetRecord }>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}/refresh`,
      { method: "POST" },
      token
    ),
  deleteDataset: (token: string, datasetId: string) =>
    request<{ deleted: boolean; dataset_id: string }>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}`,
      { method: "DELETE" },
      token
    ),

  async downloadDatasetFile(
    token: string,
    datasetId: string,
    version: "cleaned" | "original",
    fallbackName: string
  ): Promise<void> {
    const res = await fetch(
      `${API_BASE}/api/v1/datasets/${encodeURIComponent(datasetId)}/download?version=${version}`,
      { headers: { Authorization: `Bearer ${token}` } }
    );
    if (!res.ok) {
      throw new ApiError(`Download failed (${res.status})`, res.status);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fallbackName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  // Dataset-scoped Chat & History
  datasetChat: (
    token: string,
    datasetId: string,
    payload: { question: string; chat_id?: string | null },
    signal?: AbortSignal
  ) =>
    request<{ chat_id: string; response: AnalystResponse }>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}/chat`,
      { method: "POST", body: JSON.stringify(payload), signal },
      token
    ),
  listDatasetChats: (token: string, datasetId: string, signal?: AbortSignal) =>
    request<{ chats: ChatSummary[] }>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}/chats`,
      { signal },
      token
    ),
  getDatasetChat: (token: string, datasetId: string, chatId: string, signal?: AbortSignal) =>
    request<{ chat: ChatSummary; messages: StoredMessage[] }>(
      `/api/v1/datasets/${encodeURIComponent(datasetId)}/chats/${encodeURIComponent(chatId)}`,
      { signal },
      token
    ),
  async downloadDatasetExport(
    token: string,
    datasetId: string,
    chatId: string,
    format: "md" | "json"
  ): Promise<void> {
    const res = await fetch(
      `${API_BASE}/api/v1/datasets/${encodeURIComponent(datasetId)}/chats/${encodeURIComponent(chatId)}/export?format=${format}`,
      { headers: { Authorization: `Bearer ${token}` } }
    );
    if (!res.ok) {
      throw new ApiError(`Export failed (${res.status})`, res.status);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `qryvix_${datasetId}_${chatId.slice(0, 8)}.${format}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },
};

export function downloadCsv(
  rows: Record<string, string | number | boolean | null>[],
  columns: string[],
  filename = "qryvix_query.csv"
): void {
  const header = columns.join(",");
  const escape = (val: unknown) => {
    const str = val === null || val === undefined ? "" : String(val);
    return /[",\n]/.test(str) ? `"${str.replace(/"/g, '""')}"` : str;
  };
  const body = rows.map((row) => columns.map((c) => escape(row[c])).join(",")).join("\n");
  const blob = new Blob([`${header}\n${body}\n`], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
