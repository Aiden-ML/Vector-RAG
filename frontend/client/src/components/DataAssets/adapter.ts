import { request } from 'librechat-data-provider';
import {
  vectorApi,
  type TraceSummary,
  type VectorAssetPermission,
  type VectorDBConnection,
  type VectorDocument,
  type VectorJob,
  type VectorSource,
} from '~/services/vectorApi';
import type {
  DatabaseSource,
  DataHubState,
  DataTableAsset,
  DbEngine,
  DocParseStatus,
  KnowledgeBaseAsset,
  KnowledgeDocument,
  MaskRule,
  PipelineJobItem,
  TableColumnSpec,
} from './types';

function mapDocStatus(status?: string | null): DocParseStatus {
  switch (status) {
    case 'published':
    case 'ready':
      return 'ready';
    case 'failed':
    case 'rejected':
      return 'failed';
    case 'pending':
    case 'queued':
      return 'queued';
    case 'deleting':
      return 'deleting';
    default:
      return 'parsing';
  }
}

function inferFileType(filePath: string): KnowledgeDocument['fileType'] {
  const lower = filePath.toLowerCase();
  if (lower.endsWith('.pdf')) return 'pdf';
  if (lower.endsWith('.docx') || lower.endsWith('.doc')) return 'docx';
  if (lower.endsWith('.md') || lower.endsWith('.markdown')) return 'md';
  if (lower.startsWith('http://') || lower.startsWith('https://')) return 'web';
  return 'local';
}

function mapDialect(dialect: string): DbEngine {
  return dialect.toLowerCase().includes('mysql') ? 'MySQL' : 'PostgreSQL';
}

function mapMaskRule(raw?: string): MaskRule {
  if (raw === 'phone' || raw === 'id_card' || raw === 'amount' || raw === 'email') {
    return raw;
  }
  return 'none';
}

function mapDocument(doc: VectorDocument): KnowledgeDocument {
  const status = mapDocStatus(doc.status);
  return {
    id: doc.id,
    name: doc.file_path,
    fileType: inferFileType(doc.file_path),
    sizeLabel: `v${doc.active_version || doc.latest_version || 1}`,
    status,
    progress: status === 'ready' ? 100 : status === 'failed' ? 0 : 60,
    chunkCount: doc.chunk_count ?? 0,
    enabled: !doc.deleted_at,
    updatedAt: doc.created_at ? new Date(doc.created_at).toLocaleString() : '刚刚',
    metadata: {
      source_id: doc.source_id,
      published_at: doc.published_at ?? "",
      latest_version: String(doc.latest_version || 1),
      active_version: String(doc.active_version || 0),
    },
    rawText: '',
    chunks: [],
  };
}

function mapSourceToKb(
  src: VectorSource,
  docs: VectorDocument[],
  perm: VectorAssetPermission | undefined,
  embeddingModel: string,
  vectorDim: number,
  calls7d = 0,
): KnowledgeBaseAsset {
  const cfg = (src.config || {}) as Record<string, unknown>;
  const kbDocs = docs.filter((d) => d.source_id === src.id).map(mapDocument);
  const strategy =
    cfg.chunk_strategy === 'heading_paragraph' ||
    cfg.chunk_strategy === 'semantic' ||
    cfg.chunk_strategy === 'fixed_overlap'
      ? cfg.chunk_strategy
      : 'fixed_overlap';
  const retrieval =
    cfg.default_retrieval === 'vector' ||
    cfg.default_retrieval === 'bm25' ||
    cfg.default_retrieval === 'hybrid_rerank'
      ? cfg.default_retrieval
      : 'hybrid_rerank';
  return {
    id: src.id,
    name: src.name,
    domain: typeof cfg.domain === 'string' && cfg.domain ? cfg.domain : src.kind,
    owner: 'Vector',
    description: typeof cfg.description === 'string' ? cfg.description : '',
    embeddingModel,
    vectorDim,
    defaultRetrieval: retrieval,
    chunkStrategy: strategy,
    chunkSize: typeof cfg.chunk_size === 'number' ? Math.max(256, cfg.chunk_size) : 1024,
    chunkOverlap: typeof cfg.chunk_overlap === 'number' ? cfg.chunk_overlap : 128,
    enableOcr: Boolean(cfg.enable_ocr),
    tableToMarkdown: cfg.table_to_markdown !== false,
    enabled: perm ? perm.enabled : true,
    calls7d,
    callsDeltaPct: 0,
    authorizedProjects: perm?.allowed_projects ?? [],
    authorizedSubAgents: perm?.allowed_subagents ?? [],
    upstreamSource: src.kind === 'code' ? '代码仓库' : '文档上传',
    downstreamConsumers: perm?.allowed_projects ?? [],
    documents: kbDocs,
  };
}

function mapDbConnection(
  conn: VectorDBConnection,
  perm: VectorAssetPermission | undefined,
  calls7d = 0,
): DatabaseSource {
  const gov = (conn.governance || {}) as {
    host?: string;
    sync_mode?: string;
    sync_schedule?: string;
    tables?: Record<string, Record<string, unknown>>;
  };
  const govTables = gov.tables || {};
  const tables: DataTableAsset[] = (conn.tables || []).map((t, idx) => {
    const key = `${t.schema_name}.${t.table_name}`;
    const tGov = (govTables[key] || {}) as {
      alias?: string;
      agent_whitelist?: boolean;
      columns?: Record<string, { alias?: string; comment?: string; mask?: string; data_type?: string }>;
      sql_templates?: Array<{ id: string; name: string; description: string; sql: string }>;
    };
    const cols: TableColumnSpec[] = Object.entries(tGov.columns || {}).map(([colName, spec]) => ({
      name: colName,
      dataType: spec.data_type || 'text',
      alias: spec.alias || colName,
      comment: spec.comment || '',
      nullRatePct: 0,
      maskRule: mapMaskRule(spec.mask),
    }));
    const savedTemplates = Array.isArray(tGov.sql_templates) && tGov.sql_templates.length > 0
      ? tGov.sql_templates
      : [
          {
            id: `tpl-${conn.id}-${t.table_name}`,
            name: `预览 ${key}`,
            description: '只读预览前 20 行记录',
            sql: `SELECT * FROM ${key} LIMIT 20`,
          },
        ];
    return {
      id: `${conn.id}::${key}`,
      sourceId: conn.id,
      name: key,
      alias: tGov.alias || t.table_name,
      domain: t.schema_name,
      owner: 'Vector',
      rowCount: null,
      updatedAt: conn.checked_at ? new Date(conn.checked_at).toLocaleString() : '刚刚',
      freshnessDelayMin: 0,
      qualityStatus: 'healthy',
      qualityAlerts: [],
      agentWhitelist:
        typeof tGov.agent_whitelist === 'boolean'
          ? tGov.agent_whitelist
          : perm
            ? perm.enabled
            : true,
      calls7d: idx === 0 ? calls7d : 0,
      callsDeltaPct: 0,
      authorizedProjects: perm?.allowed_projects ?? [],
      authorizedSubAgents: perm?.allowed_subagents ?? [],
      upstreamSource: `${mapDialect(conn.dialect)} (${conn.name})`,
      downstreamConsumers: perm?.allowed_projects ?? [],
      columns: cols,
      sampleRows: [],
      sqlTemplates: savedTemplates,
    };
  });

  const syncMode =
    gov.sync_mode === 'realtime_ro' ||
    gov.sync_mode === 'incremental_meta' ||
    gov.sync_mode === 'scheduled_full'
      ? gov.sync_mode
      : 'incremental_meta';

  return {
    id: conn.id,
    name: conn.name,
    engine: mapDialect(conn.dialect),
    host: gov.host || conn.name,
    readOnlyVerified: true,
    status: conn.health === 'online' ? 'online' : 'disconnected',
    syncMode,
    syncSchedule: gov.sync_schedule || '按需增量同步',
    lastSyncAt: conn.checked_at ? new Date(conn.checked_at).toLocaleString() : '未同步',
    lastSyncDurationSec: 0,
    tables,
  };
}

function mapJob(job: VectorJob): PipelineJobItem {
  const status =
    job.status === 'succeeded' ? 'completed' : job.status === 'failed' ? 'failed' : 'running';
  return {
    id: job.id,
    kind: job.kind === 'sync' ? 'sync' : job.kind === 'index' && (job.version ?? 1) > 1 ? 'reindex' : 'parse',
    title: `${job.kind} · ${job.table_name || job.doc_id || job.id.slice(0, 8)}`,
    targetName: job.table_name || job.doc_id || job.source_id || '-',
    assetKind: job.connection_id ? 'table' : 'kb',
    assetId: job.connection_id || job.source_id || job.id,
    status,
    progress: status === 'completed' ? 100 : status === 'failed' ? 0 : 50,
    detail: job.error_code || job.status,
    timestamp: job.created_at ? new Date(job.created_at).toLocaleString() : '刚刚',
  };
}

/** 通过现有只读 SQL 白名单取行数，限制每次刷新成本，失败保留未知状态。 */
async function countRows(connection: VectorDBConnection, source: DatabaseSource) {
  if (source.status !== 'online' || source.tables.length > 8) return;
  const quote = connection.dialect === 'mysql' ? '`' : '"';
  for (const [index, table] of source.tables.entries()) {
    const spec = connection.tables[index];
    const parts = [spec.schema_name, spec.table_name];
    if (!table.agentWhitelist || parts.some((part) => !/^[A-Za-z_][A-Za-z0-9_]*$/.test(part))) continue;
    const name = parts.map((part) => quote + part + quote).join('.');
    try {
      const result = await vectorApi.runDbQuery(source.id, `SELECT COUNT(*) AS row_count FROM ${name}`);
      const value = result.rows[0]?.[0];
      if (/^\d+$/.test(String(value)) && Number.isSafeInteger(Number(value))) table.rowCount = Number(value);
    } catch {
      // 无权读取或查询超时时仍展示其余资产。
      continue;
    }
  }
}

export async function fetchRealDataHubState(): Promise<DataHubState> {
  const [sources, docs, dbConns, jobsRes, perms, caps, tracesRes, mcpServers] = await Promise.all([
    vectorApi.listSources(),
    vectorApi.listDocuments({ limit: 200 }),
    vectorApi.listDbConnections(),
    vectorApi.listDashboardJobs({ limit: 50 }),
    vectorApi.listAssetPermissions(),
    vectorApi.getRagCapabilities().catch(() => null),
    vectorApi.listTelemetryTraces({ limit: 100 }).catch((): TraceSummary[] => []),
    request.get('/api/mcp/servers').catch(() => null),
  ]);

  const permMap = new Map<string, VectorAssetPermission>();
  for (const p of perms) {
    permMap.set(`${p.asset_type}:${p.asset_id}`, p);
  }

  const embeddingModel = caps?.embedding_model || 'BAAI/bge-m3';
  const vectorDim = caps?.dense_dimensions || 1024;

  let ragCalls = 0;
  let sqlCalls = 0;
  let mcpCalls = 0;
  const accessLogs = tracesRes.flatMap<NonNullable<DataHubState['accessLogs']>[number]>((t) => {
    const kind = String(t.kind || '');
    if (!/^(rag_|sql_query$|mcp)/.test(kind)) return [];
    const channel: 'RAG' | 'SQL' | 'MCP' =
      kind.includes('sql') || kind.includes('db')
        ? 'SQL'
        : kind.includes('mcp')
          ? 'MCP'
          : 'RAG';
    if (channel === 'SQL') sqlCalls += 1;
    else if (channel === 'MCP') mcpCalls += 1;
    else ragCalls += 1;
    return [
      {
        id: t.trace_id ?? t.id ?? t.otel_trace_id,
        timestamp: t.created_at ? new Date(t.created_at).toLocaleString() : '刚刚',
        category: channel === 'SQL' ? 'db' : channel === 'MCP' ? 'mcp' : 'kb',
        caller: 'Vector',
        targetName: kind,
        targetKind: channel === 'SQL' ? 'table' : channel === 'MCP' ? 'mcp' : 'kb',
        targetId: '',
        summary: `${t.status || 'ok'} · ${Math.round(t.latency_ms || 0)}ms`,
        count: 1,
        status: ['error', 'failed', 'blocked'].includes(t.status) ? 'error' : 'ok',
      },
    ];
  });

  const nonDbSources = sources.filter((s) => s.kind !== 'database');
  const knowledgeBases = nonDbSources.map((s, idx) =>
    mapSourceToKb(
      s,
      docs,
      permMap.get(`source:${s.id}`),
      embeddingModel,
      vectorDim,
      idx === 0 ? ragCalls : 0,
    ),
  );

  const databases = dbConns.map((c, idx) =>
    mapDbConnection(c, permMap.get(`db_connection:${c.id}`), idx === 0 ? sqlCalls : 0),
  );

  await Promise.all(databases.slice(0, 3).map((source, index) => countRows(dbConns[index], source)));

  const jobs = (jobsRes.items || []).map(mapJob);

  const rawMcpList = Array.isArray(mcpServers)
    ? mcpServers
    : mcpServers && typeof mcpServers === 'object'
      ? Object.entries(mcpServers as Record<string, Record<string, unknown>>).map(([k, v]) => ({
          id: k,
          name: (v?.title as string) || (v?.name as string) || k,
          endpoint: (v?.url as string) || (v?.command as string) || 'stdio',
          toolCount: Array.isArray(v?.tools) ? v.tools.length : 0,
          status: v?.connected === false ? 'disconnected' : 'online',
        }))
      : [];

  const mcpConnectors: DataHubState['mcpConnectors'] = rawMcpList.map((m, idx) => ({
    id: String(m.id || m.name || `mcp-${idx}`),
    name: String(m.name || m.id || 'MCP'),
    endpoint: String(m.endpoint || 'local'),
    toolCount: Number(m.toolCount || 0),
    status: m.status === 'disconnected' ? 'disconnected' : 'online',
    latencyMs: 0,
    calls7d: idx === 0 ? mcpCalls : 0,
  }));

  return {
    knowledgeBases,
    databases,
    jobs,
    trends: {
      today: [],
      '7d': [],
      '30d': [],
    },
    mcpConnectors,
    accessLogs,
  };
}
