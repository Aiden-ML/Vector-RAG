export type AssetHubView = 'dashboard' | 'kb' | 'db';
export type TimeRange = 'today' | '7d' | '30d';
export type AssetKind = 'kb' | 'table';
export type AssetHealth = 'healthy' | 'warning' | 'error';

export type DocParseStatus = 'queued' | 'parsing' | 'ready' | 'failed' | 'deleting';
export type DocStageKey =
  | 'upload'
  | 'parse'
  | 'chunk'
  | 'embed'
  | 'detach'
  | 'purge_vector'
  | 'remove_file';

export interface DocPipelineStage {
  key: DocStageKey;
  label: string;
  status: 'pending' | 'running' | 'done' | 'failed';
  detail?: string;
  errorLocation?: string;
  errorReason?: string;
}

export type ChunkStrategy = 'fixed_overlap' | 'heading_paragraph' | 'semantic';
export type RetrievalMode = 'vector' | 'bm25' | 'hybrid' | 'hybrid_rerank' | 'hybrid_graph';

export interface KnowledgeChunk {
  id: string;
  index: number;
  content: string;
  tokens: number;
  vectorReady: boolean;
  enabled: boolean;
  section?: string;
}

export interface KnowledgeDocument {
  id: string;
  name: string;
  fileType: 'pdf' | 'docx' | 'md' | 'web' | 'local';
  sizeLabel: string;
  status: DocParseStatus;
  progress: number;
  errorMessage?: string;
  errorLocation?: string;
  failedStageKey?: DocStageKey;
  pipelineMode?: 'ingest' | 'delete';
  pipelineStages?: DocPipelineStage[];
  chunkCount: number;
  enabled: boolean;
  updatedAt: string;
  metadata: Record<string, string>;
  rawText: string;
  chunks: KnowledgeChunk[];
}

export interface KnowledgeBaseAsset {
  id: string;
  name: string;
  domain: string;
  owner: string;
  description: string;
  embeddingModel: string;
  vectorDim: number;
  defaultRetrieval: RetrievalMode;
  chunkStrategy: ChunkStrategy;
  chunkSize: number;
  chunkOverlap: number;
  enableOcr: boolean;
  tableToMarkdown: boolean;
  needsReindex?: boolean;
  enabled: boolean;
  calls7d: number;
  callsDeltaPct: number;
  authorizedProjects: string[];
  authorizedSubAgents: string[];
  upstreamSource: string;
  downstreamConsumers: string[];
  documents: KnowledgeDocument[];
}

export type DbEngine = 'PostgreSQL' | 'MySQL' | 'ClickHouse' | 'CSV 托管表';
export type SyncMode = 'realtime_ro' | 'scheduled_full' | 'incremental_meta';
export type MaskRule = 'none' | 'phone' | 'id_card' | 'amount' | 'email';

export interface TableColumnSpec {
  name: string;
  dataType: string;
  isPrimaryKey?: boolean;
  foreignKey?: string;
  alias: string;
  comment: string;
  enumDict?: string;
  nullRatePct: number;
  maskRule: MaskRule;
}

export interface SqlTemplateItem {
  id: string;
  name: string;
  description: string;
  sql: string;
}

export interface DataTableAsset {
  id: string;
  sourceId: string;
  name: string;
  alias: string;
  domain: string;
  owner: string;
  rowCount: number | null;
  updatedAt: string;
  freshnessDelayMin: number;
  qualityStatus: AssetHealth;
  qualityAlerts: string[];
  agentWhitelist: boolean;
  calls7d: number;
  callsDeltaPct: number;
  authorizedProjects: string[];
  authorizedSubAgents: string[];
  upstreamSource: string;
  downstreamConsumers: string[];
  columns: TableColumnSpec[];
  sampleRows: Record<string, string | number>[];
  sqlTemplates: SqlTemplateItem[];
}

export interface DatabaseSource {
  id: string;
  name: string;
  engine: DbEngine;
  host: string;
  readOnlyVerified: boolean;
  status: 'online' | 'disconnected';
  syncMode: SyncMode;
  syncSchedule: string;
  lastSyncAt: string;
  lastSyncDurationSec: number;
  lastError?: string;
  tables: DataTableAsset[];
}

export interface PipelineJobItem {
  id: string;
  kind: 'parse' | 'reindex' | 'sync' | 'quality';
  title: string;
  targetName: string;
  assetKind: AssetKind;
  assetId: string;
  status: 'running' | 'failed' | 'completed';
  progress: number;
  detail: string;
  timestamp: string;
}

export interface TrendPoint {
  label: string;
  ragHits: number;
  sqlQueries: number;
  mcpCalls: number;
  newChunks: number;
  syncedRowsK: number;
  qualityPassPct: number;
  freshnessPct: number;
  anomalies: number;
}

export interface McpConnectorItem {
  id: string;
  name: string;
  endpoint: string;
  toolCount: number;
  calls7d: number;
  status: 'online' | 'disconnected';
  latencyMs: number;
}

export interface AssetAccessLogItem {
  id: string;
  timestamp: string;
  category: 'kb' | 'db' | 'mcp' | 'conn';
  caller: string;
  targetName: string;
  targetKind: AssetKind | 'mcp';
  targetId: string;
  summary: string;
  count: number;
  status: 'ok' | 'error';
}

export interface UnifiedCatalogRow {
  id: string;
  kind: AssetKind;
  name: string;
  subtitle: string;
  domain: string;
  owner: string;
  scaleLabel: string;
  calls7d: number;
  deltaPct: number;
  health: AssetHealth;
  enabled: boolean;
  updatedAt: string;
  parentId?: string;
}

export interface DataHubState {
  knowledgeBases: KnowledgeBaseAsset[];
  databases: DatabaseSource[];
  mcpConnectors: McpConnectorItem[];
  accessLogs: AssetAccessLogItem[];
  jobs: PipelineJobItem[];
  trends: Record<TimeRange, TrendPoint[]>;
}
