export interface AuthenticatedUser {
  user_id: string;
  email: string;
  display_name: string;
  is_guest: boolean;
  created_at?: string;
}

export interface AuthTokenResponse {
  access_token: string;
  token_type: string;
  expires_in_seconds: number;
  user: AuthenticatedUser;
}

export type DatasetStatus =
  | "uploading"
  | "cleaning"
  | "analyzing"
  | "ready"
  | "failed"
  | "cancelled";

export interface DatasetRecord {
  dataset_id: string;
  name: string;
  original_filename: string;
  file_ext: string;
  file_size_bytes: number;
  file_sha256: string;
  status: DatasetStatus;
  progress_pct: number;
  stage_message: string;
  error_message: string | null;
  cancel_requested: boolean;
  raw_rows: number;
  clean_rows: number;
  raw_cols: number;
  clean_cols: number;
  tables: string[];
  column_map: Record<string, string>;
  cleaning_version: number;
  created_at: string;
  updated_at: string;
}

export interface DatasetKpi {
  id: string;
  label: string;
  value: string;
  numeric_value: number;
  subtitle: string;
}

export interface DatasetColumnInfo {
  name: string;
  type: string;
  role: "numeric" | "date" | "categorical" | "text";
  null_count: number;
  null_pct: number;
  distinct_count: number;
}

export interface NumericStat {
  column: string;
  sum: number | null;
  mean: number | null;
  median: number | null;
  min: number | null;
  max: number | null;
  stddev: number | null;
}

export interface AutoChart {
  title: string;
  chart_type: "line" | "bar" | "pie" | "stacked_bar";
  x_column: string;
  y_columns: string[];
  rows: Record<string, string | number | boolean | null>[];
}

export interface CorrelationRow {
  col_a: string;
  col_b: string;
  pearson_r: number;
  strength: "strong" | "moderate" | "weak";
}

export interface AnomalyRow {
  column: string;
  zscore_anomalies: number;
  iqr_outliers: number;
  min_value: number;
  max_value: number;
  mean_value: number;
}

export interface DatasetAnalysis {
  dataset_name: string;
  generated_at_utc: string;
  overview: {
    row_count: number;
    raw_row_count: number;
    column_count: number;
    numeric_columns: string[];
    date_columns: string[];
    categorical_columns: string[];
    completeness_pct: number;
    total_missing_cells: number;
    duplicate_rows: number;
    primary_metric: string | null;
    primary_date: string | null;
    primary_category: string | null;
  };
  kpis: DatasetKpi[];
  columns: DatasetColumnInfo[];
  numeric_stats: NumericStat[];
  charts: AutoChart[];
  correlations: CorrelationRow[];
  anomalies: AnomalyRow[];
  insights: string[];
  suggested_questions: string[];
}

export interface CleaningLogEntry {
  timestamp: string;
  mode: "auto" | "approved";
  rule: string;
  column: string;
  affected: number;
  summary: string;
}

export interface PendingCleaningAction {
  action_id: string;
  action_type: string;
  column: string;
  risk: "low" | "medium" | "high";
  description: string;
  affected_rows: number;
  params: Record<string, number | string>;
}

export interface CleaningReport {
  cleaned_at_utc: string;
  before_after: {
    rows_before: number;
    rows_after: number;
    cols_before: number;
    cols_after: number;
    duplicates_detected: number;
    duplicates_removed: number;
    nulls_before: number;
    nulls_after: number;
    empty_cols_dropped: string[];
    whitespace_cells_trimmed: number;
    placeholders_normalized: number;
    numeric_cols_coerced: string[];
    date_cols_parsed: string[];
    category_cols_standardized: string[];
  };
  outlier_summary: Array<{
    column: string;
    outlier_count: number;
    pct_rows: number;
    lower_bound: number;
    upper_bound: number;
    min_value: number;
    max_value: number;
  }>;
  cleaning_log: CleaningLogEntry[];
  pending_approvals: PendingCleaningAction[];
  approved_actions: Array<PendingCleaningAction & { applied_at: string }>;
}

export interface DatasetPreview {
  table: string;
  total_rows: number;
  columns: string[];
  rows: Record<string, string | number | boolean | null>[];
}

export interface ChartRecommendation {
  chart_type: "none" | "line" | "bar" | "stacked_bar" | "pie" | "scatter" | "table";
  x_column: string | null;
  y_columns: string[];
  color_column: string | null;
  title: string;
}

export interface SQLValidationResult {
  is_valid: boolean;
  sanitized_sql: string | null;
  original_sql: string;
  referenced_tables: string[];
  referenced_functions: string[];
  limit_applied: number | null;
  was_limit_modified: boolean;
  error_code: string | null;
  error_message: string | null;
}

export interface GroundingCheck {
  is_grounded: boolean;
  checked_numbers: string[];
  ungrounded_numbers: string[];
  notes: string;
}

export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

export interface AnalystResponse {
  answer: string;
  intent: string;
  language: string;
  queries: string[];
  validation_results: SQLValidationResult[];
  data_rows: Record<string, string | number | boolean | null>[];
  data_columns: string[];
  chart: ChartRecommendation;
  tables_used: string[];
  data_warnings: string[];
  grounding: GroundingCheck;
  attempts: number;
  latency_ms: number;
  token_usage: TokenUsage;
  llm_backend: string;
  blocked: boolean;
  error: string | null;
}

export interface ChatSummary {
  chat_id: string;
  title: string;
  language: string;
  created_at: string;
  updated_at: string;
}

export interface StoredMessage {
  message_id: string;
  role: "user" | "assistant";
  content: string;
  metadata: Partial<AnalystResponse>;
  created_at: string;
}

export interface HealthInfo {
  status: string;
  service: string;
  version: string;
  llm_backend: string;
  environment: string;
}
