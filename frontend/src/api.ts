export type Workspace = { id: string; name: string };
export type Doc = {
  id: string;
  name: string;
  role: "source" | "template";
  doc_type?: string;
  data_types?: string[];
  summary?: string;
  created_at?: string;
};
export type SessionDocumentGroup = {
  id: string;
  title: string;
  updated_at?: string;
  template_id?: string | null;
  template_name?: string | null;
  task_count: number;
  document_ids: string[];
  documents: Doc[];
};
export type SessionDocumentGroupsResponse = {
  sessions: SessionDocumentGroup[];
  unlinked: Doc[];
};
export type Citation = {
  document_id: string;
  address: string;
  quote: string;
  source_task_id?: string | null;
  value_mode?: "display" | "raw";
};
export type ArtifactValue = string | number | boolean;
export type MissingTarget = {
  address: string;
  placeholder?: string;
  slot_index?: number;
};
export type Resolution = {
  description: string;
  targets: MissingTarget[];
  task_id?: string;
  method?: string;
  sources?: Citation[];
};
export type Patch = {
  address: string;
  value: ArtifactValue;
  sources: Citation[];
  source?: "人工修订";
  explanation?: string;
  placeholder?: string;
  slot_index?: number;
  record_group?: string;
  data_type?: string;
};
export type Artifact = {
  id: string;
  name: string;
  download_url: string;
  versions?: ArtifactVersion[];
  report: {
    kind?: string;
    title?: string;
    template_id?: string;
    document_id?: string;
    patches?: Patch[];
    fields?: Patch[];
    missing?: string[];
    notices?: string[];
    resolved_this_run?: Resolution[];
    resolved_history?: Resolution[];
    notices_history?: { notice: string; task_id?: string }[];
    operations?: string[];
    field_count?: number;
    source_count?: number;
    operation_count?: number;
    replacements?: number;
    parent_artifact_id?: string;
    partial?: boolean;
    partial_reason?: string;
    remaining_placeholder_count?: number;
    unresolved_count?: number;
  };
};
export type ArtifactVersion = Pick<Artifact, "id" | "name" | "download_url"> & {
  version: number;
  task_id?: string;
  parent_id?: string | null;
  link_type?: "initial" | "continue" | "edit";
  kind?: string;
  created_at?: string;
  filled_count?: number;
  manual_count?: number;
  operation_count?: number;
  missing_count?: number;
  resolved_count?: number;
  delta_filled?: number;
  is_leaf?: boolean;
  request_summary?: string;
};
export type MemoryCandidate = {
  label: string;
  value: string;
  address: string;
  source_type?: string;
};
export type TaskStatus =
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "interrupted"
  | "cancelled"
  | "recovery_failed";
export type FileConfirmation = { id: number; files: { id: string; name: string }[] };
export type SessionConfirmation = {
  id: number;
  sessions: { id: string; title: string; task_count: number; artifact_names: string[] }[];
};
export type MemorySuggestion = { id: number; label: string; value: string; category?: string };
export type Task = {
  thinking_mode?: ThinkingMode | null;
  id: string;
  conversation_id?: string | null;
  request: string;
  status: TaskStatus;
  result: { message: string; duration_ms?: number } | null;
  file_confirmation?: FileConfirmation | null;
  session_confirmation?: SessionConfirmation | null;
  memory_suggestions?: MemorySuggestion[];
  error: string | null;
  artifacts: Artifact[];
  created_at: string;
  conversation_title?: string;
  duration_ms?: number | null;
};
export type AnnotationColor = "amber" | "blue" | "green" | "rose";
export type AnnotationBBox = {
  x: number;
  y: number;
  w: number;
  h: number;
};
export type AnnotationItem = {
  id: string;
  workspace: string;
  target_kind: "document" | "artifact";
  target_id: string;
  address: string;
  page?: number | null;
  bbox?: AnnotationBBox | null;
  quote: string;
  content: string;
  author: string;
  color: AnnotationColor;
  status: "open" | "resolved";
  created_at: string;
};
export type RenderInfo = {
  supported: boolean;
  name?: string;
  page_count: number;
  pages: { page: number; url: string }[];
  availability: { pdf: boolean; office: boolean };
};
export type AnnotationExportResult = {
  id: string;
  name: string;
  file: string;
  annotation_count: number;
  operations: string[];
  download_url: string;
};
export type Conversation = {
  id: string;
  title: string;
  template_id: string | null;
  tasks?: Task[];
  next_before?: string | null;
};
export type Memory = {
  id: string;
  label: string;
  value: string;
  category?: string;
  document_id: string;
};
export type ExtractionRecord = {
  id: string;
  record_group: string;
  field_name: string;
  field_value: string;
  data_type: string;
  document_id: string;
  document_name: string;
  address: string;
  quote: string;
  source_task_id?: string | null;
  created_at: string;
};
export type ClassificationJob = {
  id: string;
  status: string;
  error?: string | null;
  items: {
    document_id: string;
    name: string;
    role: string;
    doc_type: string;
    data_types: string[];
    summary: string;
    recognition_source?: "结构识别" | "语义识别";
  }[];
};
export type SeedResult = {
  added_sources: number;
  added_templates: number;
  added_memories: number;
  default_template_id: string | null;
};
export type ThinkingMode = "disabled" | "low" | "medium" | "high" | "default" | "enabled";
export type RuntimeSettings = {
  max_steps: number;
  model_timeout: number;
  max_input_tokens: number;
  max_output_tokens: number;
  max_retries: number;
  thinking_mode: ThinkingMode;
  auto_approve: boolean;
  log_level: "DEBUG" | "INFO" | "WARNING" | "ERROR" | "CRITICAL";
};
export type RuntimeNumberField = Exclude<
  keyof RuntimeSettings,
  "thinking_mode" | "log_level" | "auto_approve"
>;
export type Provider = RuntimeSettings & {
  model: string;
  base_url: string;
  configured: boolean;
  runtime_defaults: RuntimeSettings;
  runtime_limits: Record<RuntimeNumberField, { min: number; max: number }>;
};
export type ModelList = { models: string[] };
export type ActivityReference = {
  kind: "document" | "artifact" | "task_input";
  id?: string;
  address?: string;
  slot_index?: number;
  source_task_id?: string;
  label?: string;
  available?: boolean;
};
export type ActivityValidation = {
  code: string;
  label: string;
  status: "passed" | "failed" | "not_run";
};
export type ActivityError = {
  code: string;
  message: string;
  path?: string | (string | number)[];
  received_keys?: string[];
  allowed?: (string | number | boolean)[];
  slots?: { address?: string; placeholder?: string; slot_index?: number }[];
  issues?: { code: string; path: (string | number)[]; message: string }[];
};
export type AgentEvent = {
  seq: number;
  kind: string;
  payload: {
    name?: string;
    actor?: string;
    text?: string;
    done?: boolean;
    subagent_type?: string;
    description?: string;
    error?: string;
    call_id?: string;
    summary?: string;
    status?: string;
    detail?: string;
    refs?: ActivityReference[];
    validation?: ActivityValidation[];
    receipt?: {
      artifact_id?: string;
      missing?: string[];
      resolved_this_run?: Resolution[];
      missing_count?: number;
      resolved_count?: number;
      remaining_placeholder_count?: number;
      notices?: string[];
      written_count?: number;
      commit_state?: "pending_task_commit";
      saved_records?: number;
    };
    error_info?: ActivityError;
    duration_ms?: number;
    hit_count?: number;
    written_count?: number;
    attempt?: number;
    retry_of?: string;
    public_summary?: { text: string; provider: string; source: string };
  };
};
export type DisplayValue = {
  cell_type?: string;
  raw_value?: string | number | boolean | null;
  display_text?: string;
  number_format?: string;
  display_kind?: "raw" | "number" | "identifier" | "percentage" | "date";
  format_supported?: boolean;
  format_notice?: string;
  cached_raw_value?: string | number | boolean | null;
  cached_display_text?: string | null;
  cached_value_status?: "available_unverified" | "unavailable" | "error";
  formula_notice?: string;
  formula_anchor?: string;
};
export type Block = DisplayValue & {
  address: string;
  text: string;
  cells?: (DisplayValue & { address: string })[];
};
export type ArtifactPlaceholder = {
  address: string;
  placeholder: string;
  slot_index?: number;
  occurrence?: number;
  label?: string;
  text?: string;
};
export type ArtifactDownloadCheck = Pick<
  Artifact,
  "id" | "name" | "download_url" | "report"
> & {
  placeholders: ArtifactPlaceholder[];
  placeholder_count?: number;
  truncated?: boolean;
};
export type ArtifactGridCell = {
  address: string | null;
  placeholder?: string;
  slot_index?: number;
  value: string;
  colSpan: number;
  rowSpan: number;
  sourceColSpan?: number;
  sourceRowSpan?: number;
  editable?: boolean;
  edit_type?: string;
  edit_value?: ArtifactValue;
  edit_prefix?: string;
  edit_suffix?: string;
  edit_slots?: {
    pending?: boolean;
    placeholder: string;
    slot_index?: number;
    edit_value: ArtifactValue;
    edit_type: string;
    edit_prefix?: string;
    edit_suffix?: string;
  }[];
};
export type ArtifactGridData = {
  id: string;
  label: string;
  columns: string[];
  rows: {
    label: string;
    isHeader?: boolean;
    cells: ArtifactGridCell[];
  }[];
};
export type Preview = {
  name: string;
  total: number;
  blocks: Block[];
  report?: Artifact["report"];
  grids?: ArtifactGridData[];
  versions?: ArtifactVersion[];
  memory_candidates?: MemoryCandidate[];
  missing_addresses?: Record<string, string>;
  missing_targets?: Record<
    string,
    { address: string; placeholder?: string; slot_index?: number }[]
  >;
  missing_unlocated?: Record<string, string>;
};

export async function api<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options);
  if (!response.ok) {
    let message =
      response.status === 524 || response.status === 504
        ? "上传或处理超时（文件较大或网络较慢），请重试"
        : `请求失败 (${response.status})`;
    try {
      const data = await response.json();
      message = typeof data.detail === "string" ? data.detail : message;
    } catch {
      /* retain status */
    }
    throw new Error(message);
  }
  return response.json();
}

export function json(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
}
