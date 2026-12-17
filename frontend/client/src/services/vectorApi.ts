/**
  * Vector FastAPI 的类型化客户端。
  * 负责发送账户凭据、解析结构化错误和读取 SSE。
 */

const USER_ID_KEY = 'vector_user_id';
const JWT_TOKEN_KEY = 'vector_jwt_token';
const DEFAULT_DEV_USER = 'demo-user';

export function getVectorUserId(): string {
  try {
    const stored = window.localStorage.getItem(USER_ID_KEY)?.trim();
    if (stored && /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$/.test(stored)) {
      return stored;
    }
  } catch {
    // 浏览器禁止读取存储时，继续使用当前会话状态。
  }
  return DEFAULT_DEV_USER;
}

export function setVectorUserId(userId: string): void {
  const clean = userId.trim();
  if (!clean) return;
  try {
    window.localStorage.setItem(USER_ID_KEY, clean);
    window.dispatchEvent(new CustomEvent('vector-user-changed', { detail: clean }));
  } catch {
    // 浏览器禁止写入存储时，跳过账户偏好的更新。
  }
}

export function getVectorJwtToken(): string | null {
  try {
    return (
      window.localStorage.getItem(JWT_TOKEN_KEY) ||
      window.sessionStorage.getItem(JWT_TOKEN_KEY) ||
      null
    );
  } catch {
    return null;
  }
}

export function setVectorJwtToken(token: string | null, remember = true): void {
  try {
    if (token) {
      if (remember) {
        window.localStorage.setItem(JWT_TOKEN_KEY, token);
        window.sessionStorage.removeItem(JWT_TOKEN_KEY);
      } else {
        window.sessionStorage.setItem(JWT_TOKEN_KEY, token);
        window.localStorage.removeItem(JWT_TOKEN_KEY);
      }
    } else {
      window.localStorage.removeItem(JWT_TOKEN_KEY);
      window.sessionStorage.removeItem(JWT_TOKEN_KEY);
    }
    window.dispatchEvent(new CustomEvent('vector-auth-changed'));
  } catch {
    // 浏览器存储不可用时，跳过本次令牌写入或清理。
  }
}

export function buildVectorAuthHeaders(extra?: HeadersInit): Headers {
  const headers = new Headers(extra);
  const jwt = getVectorJwtToken();
  if (jwt) {
    headers.set('Authorization', `Bearer ${jwt}`);
  } else {
    headers.set('X-User-ID', getVectorUserId());
  }
  return headers;
}

export class VectorApiError extends Error {
  status: number;
  code: string;
  requestId?: string;

  constructor(status: number, code: string, message: string, requestId?: string) {
    super(message);
    this.name = 'VectorApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

async function parseError(resp: Response): Promise<VectorApiError> {
  try {
    const data = await resp.json();
    return new VectorApiError(
      resp.status,
      typeof data?.code === 'string' ? data.code : 'http_error',
      typeof data?.message === 'string' ? data.message : `HTTP ${resp.status}`,
      typeof data?.request_id === 'string' ? data.request_id : undefined,
    );
  } catch {
    return new VectorApiError(resp.status, 'http_error', `HTTP ${resp.status}`);
  }
}

async function requestJson<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = buildVectorAuthHeaders(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const resp = await fetch(path, { ...init, headers });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  if (resp.status === 204) {
    return undefined as T;
  }
  return resp.json() as Promise<T>;
}

function toQuery(params?: Record<string, string | number | boolean | null | undefined>): string {
  if (!params) return '';
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') {
      search.set(k, String(v));
    }
  }
  const str = search.toString();
  return str ? `?${str}` : '';
}

export interface SseEventHandlers {
  onEvent: (event: string, data: unknown) => void;
  onError?: (err: Error) => void;
}

export async function streamVectorSse(
  path: string,
  options: { method?: 'GET' | 'POST'; body?: unknown; signal?: AbortSignal },
  handlers: SseEventHandlers,
): Promise<void> {
  const headers = buildVectorAuthHeaders({ Accept: 'text/event-stream' });
  const init: RequestInit = {
    method: options.method ?? 'POST',
    headers,
    signal: options.signal,
  };
  if (options.body !== undefined) {
    headers.set('Content-Type', 'application/json');
    init.body = JSON.stringify(options.body);
  }
  const resp = await fetch(path, init);
  if (!resp.ok) {
    throw await parseError(resp);
  }
  if (!resp.body) {
    return;
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  let currentEvent = 'message';
  let dataLines: string[] = [];

  const flush = () => {
    if (dataLines.length === 0) {
      currentEvent = 'message';
      return;
    }
    const raw = dataLines.join('\n');
    let parsed: unknown = raw;
    try {
      parsed = JSON.parse(raw);
    } catch {
      // 非 JSON 响应保留原始文本。
    }
    handlers.onEvent(currentEvent, parsed);
    currentEvent = 'message';
    dataLines = [];
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() ?? '';
      for (const line of lines) {
        if (line === '') {
          flush();
        } else if (line.startsWith('event:')) {
          currentEvent = line.slice(6).trim();
        } else if (line.startsWith('data:')) {
          dataLines.push(line.slice(5).trimStart());
        }
      }
    }
    flush();
  } catch (err) {
    if ((err as Error)?.name === 'AbortError') return;
    if (handlers.onError) {
      handlers.onError(err instanceof Error ? err : new Error(String(err)));
    } else {
      throw err;
    }
  }
}

/* =========================================================================
  * 接口类型与 FastAPI 的响应结构保持一致。
 * ========================================================================= */

export type SourceKind = 'file' | 'code' | 'database';
export type VersionStatus =
  | 'pending'
  | 'processing'
  | 'evaluating'
  | 'published'
  | 'failed'
  | 'deleted';
export type JobStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled';
export type JobKind =
  | 'index'
  | 'project'
  | 'delete'
  | 'sync'
  | 'memory_extract'
  | 'agent_task'
  | 'eval_run';

export interface SourceConfig {
  description?: string;
  domain?: string;
  chunk_size?: number;
  chunk_overlap?: number;
  min_chunk_size?: number;
}

export interface VectorSource {
  id: string;
  name: string;
  kind: SourceKind;
  config: SourceConfig;
  created_at: string;
}

export interface VectorDocument {
  chunk_count?: number;
  published_at?: string | null;
  id: string;
  source_id: string;
  file_path: string;
  latest_version: number;
  active_version: number | null;
  deleted_at: string | null;
  created_at: string;
  status: VersionStatus | null;
  source_type?: SourceKind;
}

export interface VectorDocVersion {
  version: number;
  status: VersionStatus;
  raw_sha256: string;
  chunk_count: number;
  skipped_chunks: number;
  embedding_ms: number;
  created_at: string;
  published_at: string | null;
}

export interface VectorLineageChunk {
  id: string;
  parent_id: string;
  position: number;
  content_hash: string;
  locator: Record<string, unknown>;
  parent_locator: Record<string, unknown>;
}

export interface VectorDocLineage {
  source: VectorSource;
  raw_file: { sha256: string; size_bytes: number };
  version: number;
  provenance: Record<string, unknown>;
  cleaning_report: Record<string, unknown> | null;
  qdrant_collection: string;
  chunks: VectorLineageChunk[];
}

export interface VectorParentChunk {
  id: string;
  doc_id: string;
  version: number;
  content: string;
  locator: Record<string, unknown>;
}

export interface VectorJob {
  id: string;
  kind: JobKind;
  doc_id: string | null;
  version: number | null;
  connection_id: string | null;
  source_id: string | null;
  table_name: string | null;
  status: JobStatus;
  attempts: number;
  error_code: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface DashboardOverview {
  assets: {
    sources: number;
    connections: number;
    documents: number;
    versions: number;
    indexed_chunks: number;
  };
  pipeline: {
    versions: Record<string, number>;
    jobs: Record<string, number>;
    backlog: number;
    failure_rate: number;
  };
  quality: {
    redactions: Record<string, number>;
    gate_rejections: number;
  };
  incremental: {
    total_chunks: number;
    skipped_chunks: number;
    saved_embedding_ratio: number;
    embedding_ms: number;
  };
  database: {
    connections: Record<string, number>;
    queries_24h: number;
    average_query_ms_24h: number;
    blocked_queries_24h: number;
  };
}

export type MaskRule = 'none' | 'phone' | 'email' | 'id_card' | 'name' | 'bank_card' | 'mask_all';

export interface TableAccessSpec {
  schema_name: string;
  table_name: string;
  watermark?: string | null;
  index_mode?: 'batch' | 'rows';
}

export interface ColumnGovernanceConfig {
  alias?: string;
  comment?: string;
  mask?: MaskRule;
}

export interface TableGovernanceConfig {
  alias?: string;
  comment?: string;
  columns?: Record<string, ColumnGovernanceConfig>;
}

export interface DBConnectionGovernance {
  tables?: Record<string, TableGovernanceConfig>;
}

export interface VectorDBConnection {
  id: string;
  name: string;
  dialect: 'postgres' | 'mysql';
  tables: TableAccessSpec[];
  governance: DBConnectionGovernance;
  health: 'online' | 'offline' | 'unchecked';
  checked_at: string | null;
  created_at: string;
  revision: number;
}

export interface DBSchemaTable {
  schema_name: string;
  table_name: string;
  watermark?: string | null;
  index_mode?: string;
  comment?: string | null;
  columns: Array<{
    name: string;
    data_type: string;
    nullable: boolean;
    comment?: string | null;
  }>;
  primary_key: string[];
  foreign_keys: Array<Record<string, unknown>>;
}

export interface DBSchemaResponse {
  tables: DBSchemaTable[];
  checked_at: string | null;
  health: string;
}

export interface ProbePreviewResponse {
  ok: boolean;
  dialect: 'postgres' | 'mysql' | null;
  latency_ms: number;
  tables: Array<{ schema_name: string; table_name: string }>;
  message: string;
}

export interface SQLQueryResponse {
  columns: string[];
  rows: unknown[][];
  row_count: number;
  duration_ms: number;
}

export type ModelProtocol = 'openai' | 'anthropic' | 'google' | 'ollama';

export interface VectorUserModel {
  id: string;
  name: string;
  provider_id: string;
  protocol: ModelProtocol;
  model_id: string;
  base_url: string;
  has_api_key: boolean;
  api_key_hint: string | null;
  is_default: boolean;
  extra: Record<string, unknown>;
  created_at: string;
}

export interface ModelProbeResponse {
  ok: boolean;
  models: string[];
  latency_ms: number;
  error?: string;
}

export type RerankProtocol = 'auto' | 'dashscope' | 'openai';

export interface VectorRerankerExternalConfig {
  id: string;
  provider_id: string;
  model_id: string;
  base_url: string;
  protocol: RerankProtocol;
  has_api_key: boolean;
  api_key_hint: string | null;
}

export interface VectorRerankerConfig {
  mode: 'local' | 'external';
  default_model: string;
  default_enabled: boolean;
  external: VectorRerankerExternalConfig | null;
}

export interface RerankerProbeResponse {
  ok: boolean;
  latency_ms: number;
  top_score?: number | null;
  error?: string;
}

export type AssetPermissionType = 'source' | 'db_connection' | 'db_table';

export interface VectorAssetPermission {
  id: string;
  asset_type: AssetPermissionType;
  asset_id: string;
  enabled: boolean;
  allowed_projects: string[];
  allowed_subagents: string[];
  allowed_roles: string[];
  created_at: string;
  updated_at: string;
}

export type RagRetrievalMode = 'hybrid' | 'dense' | 'sparse' | 'hybrid_graph';

export interface RagCapabilities {
  engine: string;
  collection: string;
  embedding_model: string;
  dense_dimensions: number;
  retrieval_modes: RagRetrievalMode[];
  rerank_enabled: boolean;
  rerank_model: string | null;
  llm_enabled: boolean;
  llm_model: string | null;
  pipeline_components: string[];
}

export interface VectorEvidence {
  ref_id: string;
  chunk_id: string;
  doc_id: string;
  version: number;
  source_id: string;
  source_type: string;
  file_path: string;
  score: number;
  rerank_score?: number | null;
  content: string;
  parent_content?: string | null;
  locator: Record<string, unknown>;
  graph_path?: Array<{
    entity_key: string;
    related_key: string;
    relation: string;
    doc_id: string;
    version: number;
    chunk_id: string;
  }>;
}

export interface VectorRetrievalTrace {
  mode: string;
  effective_query: string;
  candidate_count: number;
  visible_count: number;
  returned_count: number;
  reranked: boolean;
  retrieval_ms: number;
  graph_ms?: number;
  graph_candidate_count?: number;
  rerank_ms?: number;
  total_ms?: number;
}

export interface VectorSearchResponse {
  query: string;
  effective_query: string;
  evidences: VectorEvidence[];
  trace: VectorRetrievalTrace;
  warnings: string[];
}

export type AgentMode = 'auto' | 'rag_first' | 'sql_first' | 'plan' | 'goal';
export type AgentPermissionMode = 'ask_every' | 'default' | 'auto' | 'full_auto';

export interface AgentCapabilities {
  engine: string;
  agno_version: string;
  db_schema: string;
  llm_enabled: boolean;
  llm_model: string | null;
  memory_enabled: boolean;
  async_memory_queue: boolean;
  task_queue: boolean;
  workspace_enabled: boolean;
  web_fetch_enabled: boolean;
  guardrails_enabled: boolean;
  modes: AgentMode[];
  permission_modes: AgentPermissionMode[];
  tools: string[];
  subagents: Array<{ name: string; description: string }>;
  skills: Array<{ name: string; description: string; scripts: string[]; references: string[] }>;
  mcp_servers: string[];
}

export interface AgentInvocationsResponse {
  mentions: Record<
    string,
    Array<{ id: string; label: string; kind: string; description?: string; meta?: Record<string, unknown> }>
  >;
  commands: Record<
    string,
    Array<{ id: string; label: string; kind: string; description?: string }>
  >;
}

export interface AgentPendingApproval {
  tool_call_id: string;
  tool_name: string;
  risk_level?: string;
  arguments: Record<string, unknown>;
  reason?: string;
}

export interface AgentToolStep {
  tool: string;
  status: string;
  summary?: string;
  duration_ms?: number;
}

export interface AgentChatRequest {
  message: string;
  stream_plain_text?: boolean;
  stream_draft?: boolean;
  project_id?: string;
  session_id?: string;
  mode?: AgentMode;
  permission_mode?: AgentPermissionMode;
  top_k?: number;
  use_rerank?: boolean;
  rewrite_query?: boolean;
  strict_citations?: boolean;
  enable_memory?: boolean;
  async_memory?: boolean;
  enable_guardrails?: boolean;
  execute_plan?: boolean;
  max_goal_iterations?: number;
  enable_subagents?: boolean;
  enable_mcp?: boolean;
  target_subagent?: string;
  selected_db_connection_ids?: string[];
  selected_source_ids?: string[];
  selected_skills?: string[];
  selected_mcp_servers?: string[];
  filters?: { source_ids?: string[]; source_types?: SourceKind[]; doc_ids?: string[] };
}

export interface AgentChatResponse {
  status: 'succeeded' | 'partial' | 'planned' | 'awaiting_approval' | 'failed';
  session_id: string;
  run_id: string | null;
  mode: AgentMode;
  permission_mode: AgentPermissionMode;
  invocations?: Record<string, unknown>;
  answer: string;
  citations: Array<Record<string, unknown>>;
  invalid_citations: string[];
  sql_citations: string[];
  evidences: VectorEvidence[];
  sql_receipts: Array<Record<string, unknown>>;
  steps: AgentToolStep[];
  plan: string[];
  pending_approvals: AgentPendingApproval[];
  iterations: number;
  artifacts_written: string[];
  memory_job_id: string | null;
  usage: Record<string, number>;
  warnings: string[];
}

export interface AgentSessionSummary {
  pinned?: boolean;
  archived?: boolean;
  session_id: string;
  project_id?: string | null;
  title: string | null;
  parent_session_id: string | null;
  branched_from_run_id: string | null;
  branched_from_run_index: number | null;
  created_at: string | null;
  updated_at: string | null;
  run_count: number;
}

export interface AgentSessionDetail extends AgentSessionSummary {
  messages: Array<{
    role: string;
    content: string;
    run_id?: string | null;
    run_index?: number | null;
    created_at?: string | number | null;
    status?: string | null;
    pending_approvals?: AgentPendingApproval[];
    evidences?: VectorEvidence[];
    citations?: Array<Record<string, unknown>>;
  }>;
  pending_run_id?: string | null;
  pending_approvals?: AgentPendingApproval[];
}

export interface AgentMemoryItem {
  memory_id: string;
  memory: string;
  topics: string[];
  updated_at: string | null;
}

export interface AgentTaskSummary {
  task_id: string;
  status: JobStatus;
  mode: string;
  message: string;
  attempts: number;
  error_code: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface AgentTaskDetail extends AgentTaskSummary {
  result: Record<string, unknown> | null;
}

export interface WorkspaceTreeNode {
  name: string;
  path: string;
  type?: 'dir' | 'file';
  kind?: 'dir' | 'file';
  scope?: 'knowledge' | 'artifacts';
  doc_id?: string;
  children?: WorkspaceTreeNode[];
}

export interface WorkspaceFileResponse {
  scope: 'knowledge' | 'artifacts';
  path: string;
  language: string;
  start_line: number;
  end_line: number;
  total_lines: number;
  truncated: boolean;
  content: string;
  size_bytes: number;
}

export interface EvalCapabilities {
  engine: string;
  ragas_version: string;
  telemetry_enabled: boolean;
  live_stream_endpoint: string;
  metrics: string[];
  targets: string[];
}

export interface TraceSummary {
  id: string;
  trace_id?: string;
  otel_trace_id: string;
  kind: string;
  status: string;
  session_id: string | null;
  mode: string | null;
  query: string;
  latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  citation_count: number;
  invalid_citation_count: number;
  tool_count: number;
  scores: Record<string, number>;
  warnings: string[];
  created_at: string;
}

export interface TraceDetail extends TraceSummary {
  spans: Array<{
    name: string;
    duration_ms: number;
    status?: string;
    attributes?: Record<string, unknown>;
  }>;
}

export interface TelemetrySummary {
  window_hours: number;
  total_traces: number;
  success_rate: number;
  avg_latency_ms: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  total_tokens: number;
  avg_citation_accuracy: number;
  avg_overall_score: number;
  invalid_citation_traces: number;
  tool_calls_total: number;
  by_kind: Record<string, number>;
  by_status: Record<string, number>;
  recent_traces: TraceSummary[];
}

export interface EvalRunSummary {
  eval_id: string;
  dataset_id?: string | null;
  id?: string;
  name: string;
  target: 'rag' | 'agent' | 'version_gate';
  doc_id: string | null;
  version: number | null;
  status: 'pending' | 'running' | 'succeeded' | 'failed';
  sample_count: number;
  passed_count: number;
  gate_passed: boolean | null;
  metrics: Record<string, number>;
  thresholds: Record<string, number>;
  gate_decision: Record<string, unknown> | null;
  error_code: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface EvalRunDetail extends EvalRunSummary {
  samples: Array<Record<string, unknown>>;
}

export interface EvalDataset {
  id: string;
  name: string;
  target: 'rag' | 'agent';
  cases: Array<{
    question: string;
    ground_truth?: string;
    expected_doc_ids?: string[];
    expected_paths?: string[];
  }>;
}

export interface EvalCompareResponse {
  run_a: EvalRunSummary;
  run_b: EvalRunSummary;
  comparisons: Array<{
    metric: string;
    value_a: number;
    value_b: number;
    delta: number;
    pct_change: number | null;
    improved: boolean;
  }>;
  improved_metrics: string[];
  regressed_metrics: string[];
}

/* =========================================================================
  * API 方法
 * ========================================================================= */

export const vectorApi = {
  // 服务状态
  getHealth: () => requestJson<{ status: string }>('/health'),

  // 账户认证
  authRegister: (body: {
    username: string;
    email: string;
    password: string;
    display_name?: string;
  }) =>
    requestJson<{
      access_token: string;
      token_type: string;
      user: { user_id: string; email: string; display_name: string };
    }>('/v1/auth/register', { method: 'POST', body: JSON.stringify(body) }),
  authLogin: (body: { identifier: string; password: string }) =>
    requestJson<{
      access_token: string;
      token_type: string;
      user: { user_id: string; email: string; display_name: string };
    }>('/v1/auth/login', { method: 'POST', body: JSON.stringify(body) }),
  authMe: () =>
    requestJson<{ user_id: string; email: string | null; display_name: string }>('/v1/auth/me'),
  authUpdateMe: (body: { email?: string; display_name?: string }) =>
    requestJson<{ user_id: string; email: string | null; display_name: string }>('/v1/auth/me', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  authChangePassword: (body: { current_password: string; new_password: string }) =>
    requestJson<{ status: string }>('/v1/auth/change-password', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // 用户模型配置
  listUserModels: () => requestJson<VectorUserModel[]>('/v1/models'),
  createUserModel: (body: {
    name: string;
    provider_id: string;
    protocol: ModelProtocol;
    model_id: string;
    base_url: string;
    api_key?: string;
    is_default?: boolean;
    extra?: Record<string, unknown>;
  }) => requestJson<VectorUserModel>('/v1/models', { method: 'POST', body: JSON.stringify(body) }),
  updateUserModel: (
    modelId: string,
    body: Partial<{
      name: string;
      provider_id: string;
      protocol: ModelProtocol;
      model_id: string;
      base_url: string;
      api_key: string;
      is_default: boolean;
      extra: Record<string, unknown>;
    }>,
  ) =>
    requestJson<VectorUserModel>(`/v1/models/${modelId}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  deleteUserModel: (modelId: string) =>
    requestJson<{ id: string; status: string }>(`/v1/models/${modelId}`, { method: 'DELETE' }),
  probeModelEndpoint: (body: {
    provider_id?: string;
    protocol: ModelProtocol;
    base_url: string;
    api_key?: string;
  }) =>
    requestJson<ModelProbeResponse>('/v1/models/probe', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  probeSavedModel: (modelId: string) =>
    requestJson<ModelProbeResponse>(`/v1/models/${modelId}/probe`, {
      method: 'POST',
    }),
  getRerankerConfig: () => requestJson<VectorRerankerConfig>('/v1/models/rerank'),
  saveRerankerConfig: (body: {
    provider_id: string;
    model_id: string;
    base_url: string;
    api_key?: string;
    protocol: RerankProtocol;
  }) =>
    requestJson<VectorRerankerConfig>('/v1/models/rerank', {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  resetRerankerConfig: () =>
    requestJson<VectorRerankerConfig>('/v1/models/rerank', {
      method: 'DELETE',
    }),
  probeRerankerEndpoint: (body: {
    model_id: string;
    base_url: string;
    api_key?: string;
    protocol: RerankProtocol;
  }) =>
    requestJson<RerankerProbeResponse>('/v1/models/rerank/probe', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  discoverRerankerModels: (body: {
    base_url: string;
    api_key?: string;
    protocol: RerankProtocol;
  }) =>
    requestJson<ModelProbeResponse>('/v1/models/rerank/discover', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // 数据看板
  getDashboardOverview: () => requestJson<DashboardOverview>('/v1/data/dashboard/overview'),
  listDashboardJobs: (params?: {
    offset?: number;
    limit?: number;
    status?: JobStatus;
    kind?: JobKind;
  }) =>
    requestJson<{ total: number; items: VectorJob[] }>(
      `/v1/data/dashboard/jobs${toQuery(params)}`,
    ),

  // 数据源和文档
  listSources: (params?: { offset?: number; limit?: number }) =>
    requestJson<VectorSource[]>(`/v1/data/sources${toQuery(params)}`),
  createSource: (body: { name: string; kind: SourceKind; config?: SourceConfig }) =>
    requestJson<VectorSource>('/v1/data/sources', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateSource: (sourceId: string, body: { name?: string; config?: SourceConfig }) =>
    requestJson<VectorSource>(`/v1/data/sources/${sourceId}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  deleteSource: (sourceId: string) =>
    requestJson<{ source_id: string; cleanup_job_ids: string[] }>(`/v1/data/sources/${sourceId}`, {
      method: 'DELETE',
    }),
  uploadDocument: (
    sourceId: string,
    file: File,
    opts?: { path?: string; deduplicate?: boolean },
  ) => {
    const form = new FormData();
    form.append('file', file);
    if (opts?.path) form.append('path', opts.path);
    if (opts?.deduplicate !== undefined) form.append('deduplicate', String(opts.deduplicate));
    return requestJson<{
      doc_id: string;
      version: number;
      status: VersionStatus;
      job_id: string | null;
      deduplicated: boolean;
    }>(`/v1/data/sources/${sourceId}/documents`, { method: 'POST', body: form });
  },
  listDocuments: (params?: {
    offset?: number;
    limit?: number;
    source_id?: string;
    source_type?: SourceKind;
    status?: VersionStatus;
    keyword?: string;
  }) => requestJson<VectorDocument[]>(`/v1/data/documents${toQuery(params)}`),
  listDocVersions: (docId: string) =>
    requestJson<VectorDocVersion[]>(`/v1/data/documents/${docId}/versions`),
  getCleaningReport: (docId: string, version: number) =>
    requestJson<Record<string, unknown>>(
      `/v1/data/documents/${docId}/versions/${version}/cleaning-report`,
    ),
  getDocLineage: (docId: string, version: number, params?: { offset?: number; limit?: number }) =>
    requestJson<VectorDocLineage>(
      `/v1/data/documents/${docId}/versions/${version}/lineage${toQuery(params)}`,
    ),
  getParentChunk: (docId: string, version: number, parentId: string) =>
    requestJson<VectorParentChunk>(
      `/v1/data/documents/${docId}/versions/${version}/parents/${parentId}`,
    ),
  rebuildDocument: (docId: string) =>
    requestJson<{
      doc_id: string;
      version: number;
      status: VersionStatus;
      job_id: string | null;
      deduplicated: boolean;
    }>(`/v1/data/documents/${docId}/rebuild`, { method: 'POST' }),
  deleteDocument: (docId: string) =>
    requestJson<{ doc_id: string; status: string; job_id: string | null }>(
      `/v1/data/documents/${docId}`,
      { method: 'DELETE' },
    ),
  getJob: (jobId: string) => requestJson<VectorJob>(`/v1/data/jobs/${jobId}`),
  retryJob: (jobId: string) =>
    requestJson<VectorJob>(`/v1/data/jobs/${jobId}/retry`, { method: 'POST' }),

  // 资源权限
  listAssetPermissions: (params?: { asset_type?: AssetPermissionType; asset_id?: string }) =>
    requestJson<VectorAssetPermission[]>(`/v1/data/permissions${toQuery(params)}`),
  upsertAssetPermission: (
    assetType: AssetPermissionType,
    assetId: string,
    body: {
      enabled: boolean;
      allowed_projects: string[];
      allowed_subagents: string[];
      allowed_roles?: string[];
    },
  ) =>
    requestJson<VectorAssetPermission>(
      `/v1/data/permissions/${assetType}/${encodeURIComponent(assetId)}`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),

  // 外部数据库
  probePreviewDbConnection: (body: { dsn: string; tables?: TableAccessSpec[] }) =>
    requestJson<ProbePreviewResponse>('/v1/data/db-connections/probe-preview', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listDbConnections: (params?: { offset?: number; limit?: number }) =>
    requestJson<VectorDBConnection[]>(`/v1/data/db-connections${toQuery(params)}`),
  createDbConnection: (body: { name: string; dsn: string; tables: TableAccessSpec[] }) =>
    requestJson<VectorDBConnection>('/v1/data/db-connections', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  replaceDbConnection: (
    connId: string,
    body: { name: string; dsn: string; tables: TableAccessSpec[] },
  ) =>
    requestJson<VectorDBConnection>(`/v1/data/db-connections/${connId}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  updateDbGovernance: (connId: string, governance: DBConnectionGovernance) =>
    requestJson<VectorDBConnection>(`/v1/data/db-connections/${connId}/governance`, {
      method: 'PATCH',
      body: JSON.stringify(governance),
    }),
  updateDbTables: (connId: string, tables: TableAccessSpec[]) =>
    requestJson<VectorDBConnection>(`/v1/data/db-connections/${connId}/tables`, {
      method: 'PATCH',
      body: JSON.stringify({ tables }),
    }),
  deleteDbConnection: (connId: string) =>
    requestJson<{ id: string; status: string }>(`/v1/data/db-connections/${connId}`, {
      method: 'DELETE',
    }),
  getDbSchema: (connId: string, refresh = false) =>
    requestJson<DBSchemaResponse>(
      `/v1/data/db-connections/${connId}/schema${toQuery({ refresh })}`,
    ),
  probeDbConnection: (connId: string) =>
    requestJson<{ health: string; checked_at: string }>(`/v1/data/db-connections/${connId}/probe`, {
      method: 'POST',
    }),
  syncDbTable: (
    connId: string,
    body: {
      source_id: string;
      schema_name: string;
      table_name: string;
      reconcile_deleted?: boolean;
    },
  ) =>
    requestJson<{ job_id: string; status: string }>(`/v1/data/db-connections/${connId}/sync`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  runDbQuery: (connId: string, sql: string) =>
    requestJson<SQLQueryResponse>(`/v1/data/db-connections/${connId}/query`, {
      method: 'POST',
      body: JSON.stringify({ sql }),
    }),

  // 检索与问答
  getRagCapabilities: () => requestJson<RagCapabilities>('/v1/rag/capabilities'),
  ragSearch: (body: {
    query: string;
    top_k?: number;
    candidate_k?: number;
    mode?: RagRetrievalMode;
    use_rerank?: boolean;
    include_parent?: boolean;
    rewrite_query?: boolean;
    min_score?: number;
    filters?: { source_ids?: string[]; source_types?: SourceKind[]; doc_ids?: string[] };
  }) =>
    requestJson<VectorSearchResponse>('/v1/rag/search', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Agent 对话和任务
  getAgentCapabilities: () => requestJson<AgentCapabilities>('/v1/agent/capabilities'),
  getAgentInvocations: () => requestJson<AgentInvocationsResponse>('/v1/agent/invocations'),
  agentChat: (body: AgentChatRequest) =>
    requestJson<AgentChatResponse>('/v1/agent/chat', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  agentChatStream: (
    body: AgentChatRequest,
    handlers: SseEventHandlers,
    signal?: AbortSignal,
  ) => streamVectorSse('/v1/agent/chat/stream', { method: 'POST', body, signal }, handlers),
  continueAgentRun: (
    runId: string,
    body: {
      session_id: string;
      permission_mode?: AgentPermissionMode;
      decisions: Array<{ tool_call_id: string; approved: boolean; note?: string }>;
    },
  ) =>
    requestJson<AgentChatResponse>(`/v1/agent/runs/${runId}/continue`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  createAgentTask: (body: AgentChatRequest) =>
    requestJson<AgentTaskSummary>('/v1/agent/tasks', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listAgentTasks: (limit = 50) =>
    requestJson<AgentTaskSummary[]>(`/v1/agent/tasks${toQuery({ limit })}`),
  getAgentTask: (taskId: string) => requestJson<AgentTaskDetail>(`/v1/agent/tasks/${taskId}`),
  cancelAgentTask: (taskId: string) =>
    requestJson<{ task_id: string; status: string }>(`/v1/agent/tasks/${taskId}`, {
      method: 'DELETE',
    }),
  getWorkspaceTree: (scope: 'all' | 'knowledge' | 'artifacts' = 'all', prefix = '') =>
    requestJson<{ scope: string; total_files: number; roots: WorkspaceTreeNode[] }>(
      `/v1/agent/workspace/tree${toQuery({ scope, prefix })}`,
    ),
  getWorkspaceFile: (params: {
    scope: 'knowledge' | 'artifacts';
    path: string;
    doc_id?: string;
    start_line?: number;
    end_line?: number;
  }) => requestJson<WorkspaceFileResponse>(`/v1/agent/workspace/file${toQuery(params)}`),
  writeWorkspaceFile: (body: { path: string; content: string }) =>
    requestJson<{ scope: string; path: string; size_bytes: number; status: string }>(
      '/v1/agent/workspace/file',
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  deleteWorkspaceFile: (path: string) =>
    requestJson<{ scope: string; path: string; status: string }>(
      `/v1/agent/workspace/file${toQuery({ path })}`,
      { method: 'DELETE' },
    ),
  listAgentSessions: (limit = 50, page = 1) =>
    requestJson<AgentSessionSummary[]>(`/v1/agent/sessions${toQuery({ limit, page })}`),
  getAgentSession: (sessionId: string) =>
    requestJson<AgentSessionDetail>(`/v1/agent/sessions/${encodeURIComponent(sessionId)}`),
  branchAgentSession: (
    sessionId: string,
    body: { from_run_id?: string; from_run_index?: number; title?: string },
  ) =>
    requestJson<AgentSessionDetail>(
      `/v1/agent/sessions/${encodeURIComponent(sessionId)}/branch`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
  listAgentSessionBranches: (sessionId: string) =>
    requestJson<AgentSessionSummary[]>(
      `/v1/agent/sessions/${encodeURIComponent(sessionId)}/branches`,
    ),
  updateAgentSession: (sessionId: string, changes: { title?: string; pinned?: boolean; archived?: boolean }) =>
    requestJson<AgentSessionSummary>(`/v1/agent/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    }),
  deleteAgentSession: (sessionId: string) =>
    requestJson<{ session_id: string; status: string }>(
      `/v1/agent/sessions/${encodeURIComponent(sessionId)}`,
      { method: 'DELETE' },
    ),
  listAgentMemories: (limit = 50) =>
    requestJson<AgentMemoryItem[]>(`/v1/agent/memories${toQuery({ limit })}`),
  createAgentMemory: (body: { memory: string; topics: string[] }) =>
    requestJson<AgentMemoryItem>('/v1/agent/memories', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  deleteAgentMemory: (memoryId: string) =>
    requestJson<{ memory_id: string; status: string }>(
      `/v1/agent/memories/${encodeURIComponent(memoryId)}`,
      { method: 'DELETE' },
    ),

  // 评测与运行追踪
  getEvalCapabilities: () => requestJson<EvalCapabilities>('/v1/eval/capabilities'),
  listEvalDatasets: () => requestJson<EvalDataset[]>('/v1/eval/datasets'),
  createEvalDataset: (body: Omit<EvalDataset, 'id'>) =>
    requestJson<EvalDataset>('/v1/eval/datasets', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  runEvalDataset: (
    id: string,
    body: { name: string; use_graph?: boolean; use_llm_judge?: boolean },
  ) =>
    requestJson<EvalRunSummary>(`/v1/eval/datasets/${id}/runs`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  analyzeEvaluation: (body: { message: string; model_id?: string; eval_id?: string }) =>
    requestJson<{ answer: string }>('/v1/eval/assistant-model/analyze', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getTelemetrySummary: (window_hours = 24) =>
    requestJson<TelemetrySummary>(`/v1/eval/telemetry/summary${toQuery({ window_hours })}`),
  listTelemetryTraces: (params?: { kind?: string; status?: string; limit?: number }) =>
    requestJson<TraceSummary[]>(`/v1/eval/telemetry/traces${toQuery(params)}`),
  getTelemetryTrace: (traceId: string) =>
    requestJson<TraceDetail>(`/v1/eval/telemetry/traces/${traceId}`),
  streamTelemetryTraces: (
    include_recent: number,
    handlers: SseEventHandlers,
    signal?: AbortSignal,
  ) =>
    streamVectorSse(
      `/v1/eval/telemetry/stream${toQuery({ include_recent })}`,
      { method: 'GET', signal },
      handlers,
    ),
  createEvalRun: (body: {
    name: string;
    target: 'rag' | 'agent';
    cases: Array<{
      question: string;
      ground_truth?: string;
      expected_doc_ids?: string[];
      expected_paths?: string[];
      mode?: RagRetrievalMode;
    }>;
    thresholds?: Record<string, number>;
    use_llm_judge?: boolean;
    async_run?: boolean;
  }) =>
    requestJson<EvalRunDetail>('/v1/eval/runs', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listEvalRuns: (limit = 50) => requestJson<EvalRunSummary[]>(`/v1/eval/runs${toQuery({ limit })}`),
  getEvalRun: (evalId: string) => requestJson<EvalRunDetail>(`/v1/eval/runs/${evalId}`),
  compareEvalRuns: (run_a: string, run_b: string) =>
    requestJson<EvalCompareResponse>(`/v1/eval/compare${toQuery({ run_a, run_b })}`),
  runVersionGate: (
    docId: string,
    version: number,
    body: {
      name?: string;
      cases?: Array<{ question: string; ground_truth?: string }>;
      thresholds?: Record<string, number>;
      use_llm_judge?: boolean;
      auto_decide?: boolean;
    },
  ) =>
    requestJson<EvalRunDetail>(`/v1/eval/versions/${docId}/${version}/gate`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
};
