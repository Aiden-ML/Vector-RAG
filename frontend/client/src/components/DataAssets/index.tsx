import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  BookOpen,
  CheckCircle2,
  Database,
  FileText,
  Layers,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Shield,
  Sparkles,
  Trash2,
  Upload,
} from 'lucide-react';
import OpenSidebar from '~/components/Chat/Menus/OpenSidebar';
import useDrawerViewport from '~/hooks/Nav/useDrawerViewport';
import {
  getVectorUserId,
  vectorApi,
  type DashboardOverview,
  type DBSchemaResponse,
  type MaskRule,
  type ProbePreviewResponse,
  type RagCapabilities,
  type SourceKind,
  type SQLQueryResponse,
  type TableAccessSpec,
  type TelemetrySummary,
  type VectorAssetPermission,
  type VectorDBConnection,
  type VectorDocLineage,
  type VectorDocument,
  type VectorDocVersion,
  type VectorJob,
  type VectorParentChunk,
  type VectorSearchResponse,
  type VectorSource,
} from '~/services/vectorApi';

type AssetsTab = 'cockpit' | 'kb' | 'db' | 'permissions';

const MASK_RULES: Array<{ value: MaskRule; label: string }> = [
  { value: 'none', label: '不脱敏' },
  { value: 'phone', label: '手机号脱敏' },
  { value: 'email', label: '邮箱脱敏' },
  { value: 'id_card', label: '身份证脱敏' },
  { value: 'name', label: '姓名脱敏' },
  { value: 'bank_card', label: '银行卡脱敏' },
  { value: 'mask_all', label: '全量掩码' },
];

export default function DataAssetsPage() {
  const isSmallScreen = useDrawerViewport();
  const [activeTab, setActiveTab] = useState<AssetsTab>('cockpit');
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  // Cockpit state
  const [overview, setOverview] = useState<DashboardOverview | null>(null);
  const [telemetry, setTelemetry] = useState<TelemetrySummary | null>(null);
  const [jobs, setJobs] = useState<VectorJob[]>([]);
  const [ragCaps, setRagCaps] = useState<RagCapabilities | null>(null);

  // KB / Sources & Documents state
  const [sources, setSources] = useState<VectorSource[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState<string>('');
  const [documents, setDocuments] = useState<VectorDocument[]>([]);
  const [docKeyword, setDocKeyword] = useState('');
  const [newSourceName, setNewSourceName] = useState('');
  const [newSourceKind, setNewSourceKind] = useState<SourceKind>('file');
  const [newSourceDomain, setNewSourceDomain] = useState('');
  const [newSourceDesc, setNewSourceDesc] = useState('');
  const [newChunkSize, setNewChunkSize] = useState(1400);
  const [newChunkOverlap, setNewChunkOverlap] = useState(100);
  const [deduplicateUpload, setDeduplicateUpload] = useState(true);

  // Document Versions / Cleaning Report / Lineage / Parent Chunk
  const [inspectDoc, setInspectDoc] = useState<VectorDocument | null>(null);
  const [docVersions, setDocVersions] = useState<VectorDocVersion[]>([]);
  const [selectedVersion, setSelectedVersion] = useState<number>(1);
  const [cleaningReport, setCleaningReport] = useState<Record<string, unknown> | null>(null);
  const [lineage, setLineage] = useState<VectorDocLineage | null>(null);
  const [parentChunk, setParentChunk] = useState<VectorParentChunk | null>(null);

  // Real RAG Recall Sandbox
  const [recallQuery, setRecallQuery] = useState('');
  const [recallMode, setRecallMode] = useState<'hybrid' | 'dense' | 'sparse'>('hybrid');
  const [recallRerank, setRecallRerank] = useState(false);
  const [recallRewrite, setRecallRewrite] = useState(false);
  const [recallTopK, setRecallTopK] = useState(5);
  const [recallResult, setRecallResult] = useState<VectorSearchResponse | null>(null);

  // DB Connections state (D4)
  const [connections, setConnections] = useState<VectorDBConnection[]>([]);
  const [selectedConnId, setSelectedConnId] = useState<string>('');
  const [dbSchema, setDbSchema] = useState<DBSchemaResponse | null>(null);
  const [dbEngine, setDbEngine] = useState<'postgresql' | 'mysql'>('postgresql');
  const [dbName, setDbName] = useState('');
  const [dbHost, setDbHost] = useState('127.0.0.1');
  const [dbPort, setDbPort] = useState('5432');
  const [dbDatabase, setDbDatabase] = useState('');
  const [dbUser, setDbUser] = useState('');
  const [dbPassword, setDbPassword] = useState('');
  const [probePreview, setProbePreview] = useState<ProbePreviewResponse | null>(null);
  const [selectedTables, setSelectedTables] = useState<TableAccessSpec[]>([]);
  const [sqlText, setSqlText] = useState('SELECT 1');
  const [sqlResult, setSqlResult] = useState<SQLQueryResponse | null>(null);
  const [syncSourceId, setSyncSourceId] = useState('');
  const [syncTableKey, setSyncTableKey] = useState('');
  const [syncWatermark, setSyncWatermark] = useState('');
  const [reconcileDeleted, setReconcileDeleted] = useState(false);

  // Permissions state (D5)
  const [permissions, setPermissions] = useState<VectorAssetPermission[]>([]);
  const [permErrors, setPermErrors] = useState<Record<string, string>>({});

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, jobResp, srcList, connList, permList] = await Promise.all([
        vectorApi.getDashboardOverview(),
        vectorApi.listDashboardJobs({ limit: 50 }),
        vectorApi.listSources({ limit: 100 }),
        vectorApi.listDbConnections({ limit: 100 }),
        vectorApi.listAssetPermissions(),
      ]);
      setOverview(ov);
      setJobs(jobResp.items || []);
      setSources(srcList);
      setConnections(connList);
      setPermissions(permList);
      if (!selectedSourceId && srcList.length > 0) {
        setSelectedSourceId(srcList[0].id);
      }
      if (!selectedConnId && connList.length > 0) {
        setSelectedConnId(connList[0].id);
      }
      const dbSources = srcList.filter((s) => s.kind === 'database');
      if (!syncSourceId && dbSources.length > 0) {
        setSyncSourceId(dbSources[0].id);
      }
      vectorApi.getTelemetrySummary(24).then(setTelemetry).catch(() => {});
      vectorApi.getRagCapabilities().then(setRagCaps).catch(() => {});
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载资产数据失败');
    } finally {
      setLoading(false);
    }
  }, [selectedSourceId, selectedConnId, syncSourceId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const loadDocuments = useCallback(async () => {
    if (!selectedSourceId) {
      setDocuments([]);
      return;
    }
    try {
      const docs = await vectorApi.listDocuments({
        source_id: selectedSourceId,
        keyword: docKeyword.trim() || undefined,
        limit: 100,
      });
      setDocuments(docs);
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载文档列表失败');
    }
  }, [selectedSourceId, docKeyword]);

  useEffect(() => {
    void loadDocuments();
  }, [loadDocuments]);

  const loadSelectedDbSchema = useCallback(
    async (refresh = false) => {
      if (!selectedConnId) {
        setDbSchema(null);
        return;
      }
      try {
        const schema = await vectorApi.getDbSchema(selectedConnId, refresh);
        setDbSchema(schema);
        if (!syncTableKey && schema.tables.length > 0) {
          setSyncTableKey(`${schema.tables[0].schema_name}.${schema.tables[0].table_name}`);
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : '加载数据库 Schema 失败');
      }
    },
    [selectedConnId, syncTableKey],
  );

  useEffect(() => {
    if (activeTab === 'db' && selectedConnId) {
      void loadSelectedDbSchema(false);
    }
  }, [activeTab, selectedConnId, loadSelectedDbSchema]);

  // Keep syncTableKey and syncWatermark strictly scoped to the active connection & table
  useEffect(() => {
    const conn = connections.find((c) => c.id === selectedConnId);
    if (!conn) {
      setSyncTableKey('');
      setSyncWatermark('');
      return;
    }
    const keys = conn.tables.map((t) => `${t.schema_name}.${t.table_name}`);
    const resolvedKey = keys.includes(syncTableKey) ? syncTableKey : keys[0] || '';
    if (resolvedKey !== syncTableKey) {
      setSyncTableKey(resolvedKey);
    }
    const spec = conn.tables.find((t) => `${t.schema_name}.${t.table_name}` === resolvedKey);
    setSyncWatermark(spec?.watermark || '');
  }, [selectedConnId, syncTableKey, connections]);

  const openDocumentInspector = async (doc: VectorDocument) => {
    setInspectDoc(doc);
    setParentChunk(null);
    setError(null);
    try {
      const vs = await vectorApi.listDocVersions(doc.id);
      setDocVersions(vs);
      const targetVer = doc.active_version || doc.latest_version || vs[0]?.version || 1;
      setSelectedVersion(targetVer);
      const [lin, clean] = await Promise.all([
        vectorApi.getDocLineage(doc.id, targetVer, { limit: 100 }).catch(() => null),
        vectorApi.getCleaningReport(doc.id, targetVer).catch(() => null),
      ]);
      setLineage(lin);
      setCleaningReport(clean);
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取文档版本与血缘失败');
    }
  };

  const switchVersion = async (ver: number) => {
    if (!inspectDoc) return;
    setSelectedVersion(ver);
    setParentChunk(null);
    const [lin, clean] = await Promise.all([
      vectorApi.getDocLineage(inspectDoc.id, ver, { limit: 100 }).catch(() => null),
      vectorApi.getCleaningReport(inspectDoc.id, ver).catch(() => null),
    ]);
    setLineage(lin);
    setCleaningReport(clean);
  };

  const handleCreateSource = async () => {
    if (!newSourceName.trim()) return;
    setError(null);
    try {
      const created = await vectorApi.createSource({
        name: newSourceName.trim(),
        kind: newSourceKind,
        config: {
          description: newSourceDesc.trim() || undefined,
          domain: newSourceDomain.trim() || undefined,
          chunk_size: newChunkSize,
          chunk_overlap: newChunkOverlap,
        },
      });
      setNewSourceName('');
      setNewSourceDesc('');
      setNewSourceDomain('');
      setSelectedSourceId(created.id);
      setNotice(`已创建数据源「${created.name}」`);
      await loadAll();
    } catch (e) {
      setError(e instanceof Error ? e.message : '创建数据源失败');
    }
  };

  const handleUploadFile = async (file: File) => {
    if (!selectedSourceId) return;
    setError(null);
    try {
      const res = await vectorApi.uploadDocument(selectedSourceId, file, {
        deduplicate: deduplicateUpload,
      });
      setNotice(
        res.deduplicated
          ? `文件 ${file.name} 命中去重（v${res.version}）`
          : `已上传 ${file.name}，入库任务已排队（v${res.version}）`,
      );
      await Promise.all([loadDocuments(), loadAll()]);
    } catch (e) {
      setError(e instanceof Error ? e.message : '上传文档失败');
    }
  };

  const handleRecallSearch = async () => {
    if (!recallQuery.trim()) return;
    setError(null);
    try {
      const res = await vectorApi.ragSearch({
        query: recallQuery.trim(),
        mode: recallMode,
        top_k: recallTopK,
        use_rerank: recallRerank,
        rewrite_query: recallRewrite,
        include_parent: true,
        filters: selectedSourceId ? { source_ids: [selectedSourceId] } : undefined,
      });
      setRecallResult(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'RAG 召回检索失败');
    }
  };

  const buildDsn = () => {
    const pwd = dbPassword ? `:${encodeURIComponent(dbPassword)}` : '';
    const auth = dbUser ? `${encodeURIComponent(dbUser)}${pwd}@` : '';
    return `${dbEngine}://${auth}${dbHost}:${dbPort}/${dbDatabase}`;
  };

  const handleProbePreview = async () => {
    setError(null);
    try {
      const res = await vectorApi.probePreviewDbConnection({ dsn: buildDsn() });
      setProbePreview(res);
      if (res.ok && res.tables.length > 0) {
        setSelectedTables(
          res.tables.slice(0, 5).map((t) => ({
            schema_name: t.schema_name,
            table_name: t.table_name,
            index_mode: 'batch',
          })),
        );
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '连接探测失败');
    }
  };

  const handleCreateDbConnection = async () => {
    if (!dbName.trim() || selectedTables.length === 0) {
      setError('请填写连接名称并至少选择 1 张白名单表');
      return;
    }
    setError(null);
    try {
      const created = await vectorApi.createDbConnection({
        name: dbName.trim(),
        dsn: buildDsn(),
        tables: selectedTables,
      });
      setDbName('');
      setDbPassword('');
      setProbePreview(null);
      setSelectedConnId(created.id);
      setNotice(`已接入外部数据库「${created.name}」`);
      await loadAll();
    } catch (e) {
      setError(e instanceof Error ? e.message : '创建数据库连接失败');
    }
  };

  const handleUpdateColumnMask = async (
    conn: VectorDBConnection,
    tableKey: string,
    colName: string,
    mask: MaskRule,
  ) => {
    const currentTables = { ...(conn.governance?.tables || {}) };
    const currentTable = { ...(currentTables[tableKey] || {}) };
    const currentCols = { ...(currentTable.columns || {}) };
    currentCols[colName] = { ...(currentCols[colName] || {}), mask };
    currentTable.columns = currentCols;
    currentTables[tableKey] = currentTable;
    try {
      const updated = await vectorApi.updateDbGovernance(conn.id, { tables: currentTables });
      setConnections((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
      setNotice(`已保存列 ${tableKey}.${colName} 脱敏规则：${mask}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存列治理规则失败');
    }
  };

  const handleRunSql = async () => {
    if (!selectedConnId || !sqlText.trim()) return;
    setError(null);
    try {
      setSqlResult(await vectorApi.runDbQuery(selectedConnId, sqlText.trim()));
    } catch (e) {
      setError(e instanceof Error ? e.message : '只读 SQL 执行失败');
    }
  };

  const handleSaveWatermark = async (conn: VectorDBConnection, tableKey: string, wm: string) => {
    const [schema_name, table_name] = tableKey.split('.', 2);
    const nextTables = conn.tables.map((t) =>
      t.schema_name === schema_name && t.table_name === table_name
        ? { ...t, watermark: wm.trim() || null }
        : t,
    );
    const updated = await vectorApi.updateDbTables(conn.id, nextTables);
    setConnections((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
    return updated;
  };

  const handleSyncTable = async () => {
    if (!selectedConnId || !syncSourceId || !syncTableKey.includes('.')) {
      setError('请选择目标 database 类型数据源和白名单表');
      return;
    }
    const [schema_name, table_name] = syncTableKey.split('.', 2);
    setError(null);
    try {
      const conn = connections.find((c) => c.id === selectedConnId);
      const existingSpec = conn?.tables.find(
        (t) => t.schema_name === schema_name && t.table_name === table_name,
      );
      const effectiveWm = syncWatermark.trim() || existingSpec?.watermark || '';
      if (conn && effectiveWm && existingSpec?.watermark !== effectiveWm) {
        await handleSaveWatermark(conn, syncTableKey, effectiveWm);
      }
      const res = await vectorApi.syncDbTable(selectedConnId, {
        source_id: syncSourceId,
        schema_name,
        table_name,
        reconcile_deleted: reconcileDeleted,
      });
      setNotice(`已提交 dlt 增量同步任务 (${res.job_id})`);
      await loadAll();
    } catch (e) {
      setError(e instanceof Error ? e.message : '触发同步任务失败');
    }
  };

  const handleTogglePermission = async (
    assetType: 'source' | 'db_connection',
    assetId: string,
    current?: VectorAssetPermission,
  ) => {
    const key = `${assetType}:${assetId}`;
    setPermErrors((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
    try {
      const updated = await vectorApi.upsertAssetPermission(assetType, assetId, {
        enabled: current ? !current.enabled : false,
        allowed_projects: current?.allowed_projects || ['default'],
        allowed_subagents: current?.allowed_subagents || ['research', 'sql'],
        allowed_roles: current?.allowed_roles || ['owner'],
      });
      setPermissions((prev) => [
        updated,
        ...prev.filter((p) => !(p.asset_type === assetType && p.asset_id === assetId)),
      ]);
      setNotice(`已更新资产权限 (${assetType})`);
    } catch (e) {
      const msg = e instanceof Error ? e.message : '更新权限失败';
      setPermErrors((prev) => ({ ...prev, [key]: msg }));
      setError(msg);
    }
  };

  const activeConn = connections.find((c) => c.id === selectedConnId) || null;
  const activeSource = sources.find((s) => s.id === selectedSourceId) || null;

  return (
    <div
      data-testid="data-assets-page"
      className="flex h-full w-full flex-col overflow-hidden bg-surface-primary text-text-primary"
    >
      {/* Header */}
      <header className="flex h-12 shrink-0 items-center justify-between border-b border-border-light bg-surface-secondary px-4">
        <div className="flex items-center gap-3">
          {isSmallScreen && <OpenSidebar />}
          <span className="text-sm font-semibold">数据资产中心</span>
          <div className="inline-flex rounded-lg border border-border-light bg-surface-primary p-0.5 text-xs">
            {(
              [
                { id: 'cockpit', label: '驾驶舱', icon: Activity },
                { id: 'kb', label: '知识库与检索', icon: BookOpen },
                { id: 'db', label: '外部数据库', icon: Database },
                { id: 'permissions', label: '资产权限', icon: Shield },
              ] as const
            ).map((tab) => {
              const Icon = tab.icon;
              return (
                <button
                  key={tab.id}
                  type="button"
                  data-testid={`assets-tab-${tab.id}`}
                  onClick={() => setActiveTab(tab.id)}
                  className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors ${
                    activeTab === tab.id
                      ? 'bg-surface-hover text-[#6EEDDE]'
                      : 'text-text-secondary hover:text-text-primary'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  {tab.label}
                </button>
              );
            })}
          </div>
        </div>
        <div className="flex items-center gap-2 text-xs">
          <span className="rounded bg-surface-tertiary px-2 py-1 font-mono text-[11px] text-text-secondary">
            租户: {getVectorUserId()}
          </span>
          <button
            type="button"
            onClick={() => void loadAll()}
            className="inline-flex items-center gap-1 rounded-lg border border-border-medium px-2.5 py-1 hover:bg-surface-hover"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} /> 刷新
          </button>
        </div>
      </header>

      {(error || notice) && (
        <div className="flex items-center justify-between border-b border-border-light px-4 py-2 text-xs">
          {error ? (
            <span className="text-red-400">{error}</span>
          ) : (
            <span className="text-emerald-400">{notice}</span>
          )}
          <button
            type="button"
            onClick={() => {
              setError(null);
              setNotice(null);
            }}
            className="text-text-secondary hover:text-text-primary"
          >
            关闭
          </button>
        </div>
      )}

      {/* TAB 1: COCKPIT (D6 - 100% Real Overview + Jobs + Telemetry) */}
      {activeTab === 'cockpit' && (
        <div className="flex-1 space-y-5 overflow-auto p-5">
          {overview && (
            <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
              <div className="rounded-xl border border-border-light bg-surface-secondary p-4">
                <div className="text-xs text-text-secondary">数据源 / 外部库</div>
                <div className="mt-1 text-xl font-semibold">
                  {overview.assets.sources} / {overview.assets.connections}
                </div>
              </div>
              <div className="rounded-xl border border-border-light bg-surface-secondary p-4">
                <div className="text-xs text-text-secondary">文档 / 版本数</div>
                <div className="mt-1 text-xl font-semibold">
                  {overview.assets.documents} / {overview.assets.versions}
                </div>
              </div>
              <div className="rounded-xl border border-border-light bg-surface-secondary p-4">
                <div className="text-xs text-text-secondary">已索引切片</div>
                <div className="mt-1 text-xl font-semibold">
                  {overview.assets.indexed_chunks.toLocaleString()}
                </div>
              </div>
              <div className="rounded-xl border border-border-light bg-surface-secondary p-4">
                <div className="text-xs text-text-secondary">增量复算节省</div>
                <div className="mt-1 text-xl font-semibold text-emerald-400">
                  {(overview.incremental.saved_embedding_ratio * 100).toFixed(1)}%
                </div>
              </div>
              <div className="rounded-xl border border-border-light bg-surface-secondary p-4">
                <div className="text-xs text-text-secondary">24h SQL 查询 / 拦截</div>
                <div className="mt-1 text-xl font-semibold">
                  {overview.database.queries_24h} / {overview.database.blocked_queries_24h}
                </div>
              </div>
            </div>
          )}

          {telemetry && (
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <div className="rounded-xl border border-border-light bg-surface-secondary p-3.5 text-xs">
                <div className="text-text-secondary">24h 全链路 Trace</div>
                <div className="mt-1 text-lg font-semibold">{telemetry.total_traces}</div>
              </div>
              <div className="rounded-xl border border-border-light bg-surface-secondary p-3.5 text-xs">
                <div className="text-text-secondary">链路成功率</div>
                <div className="mt-1 text-lg font-semibold text-emerald-400">
                  {(telemetry.success_rate * 100).toFixed(1)}%
                </div>
              </div>
              <div className="rounded-xl border border-border-light bg-surface-secondary p-3.5 text-xs">
                <div className="text-text-secondary">P95 延迟</div>
                <div className="mt-1 text-lg font-semibold">
                  {Math.round(telemetry.p95_latency_ms)} ms
                </div>
              </div>
              <div className="rounded-xl border border-border-light bg-surface-secondary p-3.5 text-xs">
                <div className="text-text-secondary">质量门禁拒绝数</div>
                <div className="mt-1 text-lg font-semibold">
                  {overview?.quality.gate_rejections ?? 0}
                </div>
              </div>
            </div>
          )}

          <div className="overflow-auto rounded-xl border border-border-light bg-surface-secondary">
            <div className="border-b border-border-light px-4 py-2.5 text-sm font-medium">
              后台处理任务队列 ({jobs.length})
            </div>
            <table className="w-full text-left text-xs">
              <thead className="bg-surface-tertiary text-text-secondary">
                <tr>
                  <th className="px-3 py-2">类型</th>
                  <th className="px-3 py-2">状态</th>
                  <th className="px-3 py-2">重试次数</th>
                  <th className="px-3 py-2">错误码</th>
                  <th className="px-3 py-2">创建时间</th>
                  <th className="px-3 py-2">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-light">
                {jobs.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-4 py-6 text-center text-text-secondary">
                      暂无后台任务
                    </td>
                  </tr>
                ) : (
                  jobs.map((job) => (
                    <tr key={job.id}>
                      <td className="px-3 py-2 font-mono">{job.kind}</td>
                      <td className="px-3 py-2">{job.status}</td>
                      <td className="px-3 py-2">{job.attempts}</td>
                      <td className="px-3 py-2 font-mono text-red-400">{job.error_code || '-'}</td>
                      <td className="px-3 py-2">{new Date(job.created_at).toLocaleString()}</td>
                      <td className="px-3 py-2">
                        {job.status === 'failed' && (
                          <button
                            type="button"
                            onClick={async () => {
                              await vectorApi.retryJob(job.id);
                              setNotice(`已重新排队任务 ${job.id}`);
                              await loadAll();
                            }}
                            className="inline-flex items-center gap-1 rounded border border-border-medium px-2 py-0.5 hover:bg-surface-hover"
                          >
                            <RotateCcw className="h-3 w-3" /> 重试
                          </button>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* TAB 2: KNOWLEDGE BASES, DOCUMENTS, VERSIONS, LINEAGE & REAL RAG RECALL */}
      {activeTab === 'kb' && (
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 overflow-auto p-5 lg:grid-cols-12">
          {/* Left: Sources list + Create */}
          <div className="space-y-4 lg:col-span-3">
            <div className="space-y-2 rounded-xl border border-border-light bg-surface-secondary p-3.5 text-xs">
              <div className="font-semibold">新建数据源</div>
              <input
                value={newSourceName}
                onChange={(e) => setNewSourceName(e.target.value)}
                placeholder="名称（如 产品技术文档库）"
                className="w-full rounded-lg border border-border-medium bg-surface-primary px-2.5 py-1.5"
              />
              <div className="grid grid-cols-2 gap-2">
                <select
                  value={newSourceKind}
                  onChange={(e) => setNewSourceKind(e.target.value as SourceKind)}
                  className="rounded-lg border border-border-medium bg-surface-primary px-2 py-1.5"
                >
                  <option value="file">文档 (file)</option>
                  <option value="code">代码仓 (code)</option>
                  <option value="database">数据库同步 (database)</option>
                </select>
                <input
                  value={newSourceDomain}
                  onChange={(e) => setNewSourceDomain(e.target.value)}
                  placeholder="分类域（可选）"
                  className="rounded-lg border border-border-medium bg-surface-primary px-2 py-1.5"
                />
              </div>
              <input
                value={newSourceDesc}
                onChange={(e) => setNewSourceDesc(e.target.value)}
                placeholder="描述（可选）"
                className="w-full rounded-lg border border-border-medium bg-surface-primary px-2.5 py-1.5"
              />
              <div className="grid grid-cols-2 gap-2">
                <label className="text-[11px] text-text-secondary">
                  切分块大小
                  <input
                    type="number"
                    min={256}
                    max={4096}
                    value={newChunkSize}
                    onChange={(e) => setNewChunkSize(Number(e.target.value))}
                    className="mt-0.5 w-full rounded border border-border-medium bg-surface-primary px-2 py-1 text-text-primary"
                  />
                </label>
                <label className="text-[11px] text-text-secondary">
                  块重叠大小
                  <input
                    type="number"
                    min={0}
                    max={512}
                    value={newChunkOverlap}
                    onChange={(e) => setNewChunkOverlap(Number(e.target.value))}
                    className="mt-0.5 w-full rounded border border-border-medium bg-surface-primary px-2 py-1 text-text-primary"
                  />
                </label>
              </div>
              <button
                type="button"
                onClick={handleCreateSource}
                className="inline-flex w-full items-center justify-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 font-medium text-white hover:bg-emerald-500"
              >
                <Plus className="h-3.5 w-3.5" /> 创建数据源
              </button>
            </div>

            <div className="space-y-1.5 rounded-xl border border-border-light bg-surface-secondary p-3 text-xs">
              <div className="mb-2 font-semibold">数据源列表 ({sources.length})</div>
              {sources.map((s) => (
                <div
                  key={s.id}
                  onClick={() => setSelectedSourceId(s.id)}
                  className={`flex cursor-pointer items-center justify-between rounded-lg px-2.5 py-2 hover:bg-surface-hover ${
                    selectedSourceId === s.id ? 'bg-surface-hover text-[#6EEDDE]' : ''
                  }`}
                >
                  <div className="min-w-0">
                    <div className="truncate font-medium">{s.name}</div>
                    <div className="text-[10px] text-text-secondary">
                      {s.kind} · chunk={s.config?.chunk_size ?? 1400}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={async (e) => {
                      e.stopPropagation();
                      await vectorApi.deleteSource(s.id);
                      setNotice(`已提交删除数据源「${s.name}」`);
                      await loadAll();
                    }}
                    className="text-text-secondary hover:text-red-400"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </div>
          </div>

          {/* Center: Documents + Version/Lineage Inspector */}
          <div className="space-y-4 lg:col-span-5">
            <div className="rounded-xl border border-border-light bg-surface-secondary p-4 text-xs">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div className="font-semibold">
                  文档列表 {activeSource ? `· ${activeSource.name}` : ''}
                </div>
                <div className="flex items-center gap-2">
                  <label className="flex items-center gap-1 text-[11px]">
                    <input
                      type="checkbox"
                      checked={deduplicateUpload}
                      onChange={(e) => setDeduplicateUpload(e.target.checked)}
                    />
                    去重
                  </label>
                  <label className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 font-medium text-white hover:bg-emerald-500">
                    <Upload className="h-3.5 w-3.5" /> 上传文档
                    <input
                      type="file"
                      className="hidden"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) void handleUploadFile(f);
                        e.target.value = '';
                      }}
                    />
                  </label>
                </div>
              </div>

              <div className="mb-3 flex items-center gap-2">
                <Search className="h-3.5 w-3.5 text-text-secondary" />
                <input
                  value={docKeyword}
                  onChange={(e) => setDocKeyword(e.target.value)}
                  placeholder="按路径搜索文档..."
                  className="flex-1 rounded-lg border border-border-medium bg-surface-primary px-2.5 py-1"
                />
              </div>

              <div className="max-h-72 space-y-1.5 overflow-auto">
                {documents.length === 0 ? (
                  <div className="py-6 text-center text-text-secondary">当前数据源暂无文档</div>
                ) : (
                  documents.map((d) => (
                    <div
                      key={d.id}
                      className="flex items-center justify-between rounded-lg border border-border-light bg-surface-primary px-3 py-2"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5 truncate font-medium">
                          <FileText className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                          <span className="truncate">{d.file_path}</span>
                        </div>
                        <div className="text-[10px] text-text-secondary">
                          v{d.latest_version} (active: {d.active_version ?? '-'}) · {d.status}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => void openDocumentInspector(d)}
                          className="rounded border border-border-medium px-2 py-0.5 hover:bg-surface-hover"
                        >
                          溯源
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            await vectorApi.rebuildDocument(d.id);
                            setNotice(`已触发文档 ${d.file_path} 重建`);
                            await loadDocuments();
                          }}
                          className="rounded border border-border-medium px-2 py-0.5 hover:bg-surface-hover"
                        >
                          重建
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            await vectorApi.deleteDocument(d.id);
                            setNotice(`已提交删除 ${d.file_path}`);
                            await loadDocuments();
                          }}
                          className="text-text-secondary hover:text-red-400"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>

            {/* Read-Only Version, Cleaning Report & Parent-Child Lineage Inspector (D3) */}
            {inspectDoc && (
              <div className="space-y-3 rounded-xl border border-border-light bg-surface-secondary p-4 text-xs">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 font-semibold">
                    <Layers className="h-4 w-4 text-emerald-400" />
                    只读父子切片溯源 · {inspectDoc.file_path}
                  </span>
                  <select
                    value={selectedVersion}
                    onChange={(e) => void switchVersion(Number(e.target.value))}
                    className="rounded border border-border-medium bg-surface-primary px-2 py-1"
                  >
                    {docVersions.map((v) => (
                      <option key={v.version} value={v.version}>
                        v{v.version} ({v.status}, {v.chunk_count} chunks)
                      </option>
                    ))}
                  </select>
                </div>

                {cleaningReport && (
                  <div className="rounded bg-surface-tertiary p-2 text-[11px]">
                    <div className="mb-1 font-medium">清洗与 PII 脱敏报告</div>
                    <pre className="overflow-auto">{JSON.stringify(cleaningReport, null, 2)}</pre>
                  </div>
                )}

                <div className="max-h-56 space-y-1.5 overflow-auto">
                  {(lineage?.chunks || []).map((ch) => (
                    <div
                      key={ch.id}
                      onClick={async () => {
                        const parent = await vectorApi.getParentChunk(
                          inspectDoc.id,
                          selectedVersion,
                          ch.parent_id,
                        );
                        setParentChunk(parent);
                      }}
                      className="cursor-pointer rounded border border-border-light bg-surface-primary p-2 hover:bg-surface-hover"
                    >
                      <div className="flex justify-between font-mono text-[11px]">
                        <span>Chunk #{ch.position}</span>
                        <span className="text-text-secondary">{ch.content_hash.slice(0, 12)}</span>
                      </div>
                      <div className="mt-0.5 text-[10px] text-text-secondary">
                        Locator: {JSON.stringify(ch.locator)}
                      </div>
                    </div>
                  ))}
                </div>

                {parentChunk && (
                  <div className="rounded-lg border border-emerald-500/30 bg-surface-primary p-2.5">
                    <div className="mb-1 font-medium text-emerald-400">Parent Chunk 原文</div>
                    <pre className="max-h-40 overflow-auto whitespace-pre-wrap text-[11px]">
                      {parentChunk.content}
                    </pre>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Right: Real RAG Recall Testbed */}
          <div className="space-y-3 rounded-xl border border-border-light bg-surface-secondary p-4 text-xs lg:col-span-4">
            <div className="flex items-center gap-1.5 font-semibold">
              <Sparkles className="h-4 w-4 text-emerald-400" />
              真实 RAG 召回测试台 (/v1/rag/search)
            </div>
            {ragCaps && (
              <div className="rounded bg-surface-tertiary p-2 text-[11px] text-text-secondary">
                Embedding: <span className="font-mono text-text-primary">{ragCaps.embedding_model}</span> ·
                Rerank: <span className="font-mono text-text-primary">{ragCaps.rerank_enabled ? ragCaps.rerank_model : '关闭'}</span>
              </div>
            )}
            <textarea
              rows={2}
              value={recallQuery}
              onChange={(e) => setRecallQuery(e.target.value)}
              placeholder="输入测试查询语句..."
              className="w-full rounded-lg border border-border-medium bg-surface-primary p-2"
            />
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={recallMode}
                onChange={(e) => setRecallMode(e.target.value as 'hybrid' | 'dense' | 'sparse')}
                className="rounded border border-border-medium bg-surface-primary px-2 py-1"
              >
                <option value="hybrid">Hybrid 混合</option>
                <option value="dense">Dense 向量</option>
                <option value="sparse">Sparse 关键词</option>
              </select>
              <input
                type="number"
                min={1}
                max={20}
                value={recallTopK}
                onChange={(e) => setRecallTopK(Number(e.target.value))}
                className="w-16 rounded border border-border-medium bg-surface-primary px-2 py-1"
              />
              <label className="flex items-center gap-1">
                <input
                  type="checkbox"
                  checked={recallRerank}
                  onChange={(e) => setRecallRerank(e.target.checked)}
                />
                Rerank
              </label>
              <label className="flex items-center gap-1">
                <input
                  type="checkbox"
                  checked={recallRewrite}
                  onChange={(e) => setRecallRewrite(e.target.checked)}
                />
                改写
              </label>
              <button
                type="button"
                onClick={handleRecallSearch}
                className="ml-auto rounded-lg bg-emerald-600 px-3 py-1 font-medium text-white hover:bg-emerald-500"
              >
                检索
              </button>
            </div>

            {recallResult && (
              <div className="space-y-2 pt-2">
                <div className="text-[11px] text-text-secondary">
                  命中 {recallResult.evidences.length} 条 · 耗时 {recallResult.trace.retrieval_ms} ms
                </div>
                <div className="max-h-96 space-y-2 overflow-auto">
                  {recallResult.evidences.map((ev) => (
                    <div
                      key={ev.chunk_id}
                      className="rounded-lg border border-border-light bg-surface-primary p-2.5"
                    >
                      <div className="flex justify-between font-mono text-[11px]">
                        <span className="text-emerald-400">
                          [{ev.ref_id}] {ev.file_path}
                        </span>
                        <span>{ev.score.toFixed(4)}</span>
                      </div>
                      <p className="mt-1 line-clamp-4 whitespace-pre-wrap text-[11px]">
                        {ev.content}
                      </p>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 3: EXTERNAL DATABASES (D4 - PG/MySQL Only, Probe-Preview, Governance Masking, dlt Sync, SQLGlot Query) */}
      {activeTab === 'db' && (
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 overflow-auto p-5 lg:grid-cols-12">
          <div className="space-y-4 lg:col-span-4">
            <div className="space-y-2 rounded-xl border border-border-light bg-surface-secondary p-4 text-xs">
              <div className="font-semibold">接入外部数据库（PostgreSQL / MySQL）</div>
              <input
                value={dbName}
                onChange={(e) => setDbName(e.target.value)}
                placeholder="连接名称"
                className="w-full rounded border border-border-medium bg-surface-primary px-2.5 py-1.5"
              />
              <div className="grid grid-cols-3 gap-2">
                <select
                  value={dbEngine}
                  onChange={(e) => {
                    const next = e.target.value as 'postgresql' | 'mysql';
                    setDbEngine(next);
                    setDbPort(next === 'postgresql' ? '5432' : '3306');
                  }}
                  className="rounded border border-border-medium bg-surface-primary px-2 py-1.5"
                >
                  <option value="postgresql">PostgreSQL</option>
                  <option value="mysql">MySQL</option>
                </select>
                <input
                  value={dbHost}
                  onChange={(e) => setDbHost(e.target.value)}
                  placeholder="Host"
                  className="rounded border border-border-medium bg-surface-primary px-2 py-1.5"
                />
                <input
                  value={dbPort}
                  onChange={(e) => setDbPort(e.target.value)}
                  placeholder="Port"
                  className="rounded border border-border-medium bg-surface-primary px-2 py-1.5"
                />
              </div>
              <div className="grid grid-cols-3 gap-2">
                <input
                  value={dbDatabase}
                  onChange={(e) => setDbDatabase(e.target.value)}
                  placeholder="数据库名"
                  className="rounded border border-border-medium bg-surface-primary px-2 py-1.5"
                />
                <input
                  value={dbUser}
                  onChange={(e) => setDbUser(e.target.value)}
                  placeholder="用户名"
                  className="rounded border border-border-medium bg-surface-primary px-2 py-1.5"
                />
                <input
                  type="password"
                  value={dbPassword}
                  onChange={(e) => setDbPassword(e.target.value)}
                  placeholder="密码"
                  className="rounded border border-border-medium bg-surface-primary px-2 py-1.5"
                />
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={handleProbePreview}
                  className="flex-1 rounded-lg border border-border-medium py-1.5 hover:bg-surface-hover"
                >
                  测试连接并探测表
                </button>
                <button
                  type="button"
                  onClick={handleCreateDbConnection}
                  className="flex-1 rounded-lg bg-emerald-600 py-1.5 font-medium text-white hover:bg-emerald-500"
                >
                  保存连接
                </button>
              </div>
              {probePreview && (
                <div
                  className={`rounded p-2 text-[11px] ${
                    probePreview.ok
                      ? 'bg-emerald-500/10 text-emerald-400'
                      : 'bg-red-500/10 text-red-400'
                  }`}
                >
                  {probePreview.message} ({probePreview.latency_ms}ms)
                  {probePreview.ok && probePreview.tables.length > 0 && (
                    <div className="mt-1.5 max-h-28 space-y-1 overflow-auto text-text-primary">
                      {probePreview.tables.map((t) => {
                        const checked = selectedTables.some(
                          (s) => s.schema_name === t.schema_name && s.table_name === t.table_name,
                        );
                        return (
                          <label
                            key={`${t.schema_name}.${t.table_name}`}
                            className="flex items-center gap-1.5"
                          >
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() =>
                                setSelectedTables((prev) =>
                                  checked
                                    ? prev.filter(
                                        (x) =>
                                          !(
                                            x.schema_name === t.schema_name &&
                                            x.table_name === t.table_name
                                          ),
                                      )
                                    : [...prev, { ...t, index_mode: 'batch' }],
                                )
                              }
                            />
                            <span className="font-mono">
                              {t.schema_name}.{t.table_name}
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="space-y-1.5 rounded-xl border border-border-light bg-surface-secondary p-3 text-xs">
              <div className="mb-2 font-semibold">已接入连接 ({connections.length})</div>
              {connections.map((c) => (
                <div
                  key={c.id}
                  onClick={() => setSelectedConnId(c.id)}
                  className={`flex cursor-pointer items-center justify-between rounded-lg px-2.5 py-2 hover:bg-surface-hover ${
                    selectedConnId === c.id ? 'bg-surface-hover text-[#6EEDDE]' : ''
                  }`}
                >
                  <div>
                    <div className="font-medium">{c.name}</div>
                    <div className="text-[10px] text-text-secondary">
                      {c.dialect} · {c.health} · {c.tables.length} 张表
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={async (e) => {
                        e.stopPropagation();
                        await vectorApi.probeDbConnection(c.id);
                        setNotice(`已完成探测：${c.name}`);
                        await loadAll();
                      }}
                      className="rounded border border-border-medium px-1.5 py-0.5 text-[10px]"
                    >
                      探测
                    </button>
                    <button
                      type="button"
                      onClick={async (e) => {
                        e.stopPropagation();
                        await vectorApi.deleteDbConnection(c.id);
                        await loadAll();
                      }}
                      className="text-text-secondary hover:text-red-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Right: Schema + Column Governance + dlt Sync + SQLGlot Read-Only Gateway */}
          <div className="space-y-4 lg:col-span-8">
            {activeConn && (
              <>
                <div className="rounded-xl border border-border-light bg-surface-secondary p-4 text-xs">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold">
                      Schema 与列级脱敏治理 · {activeConn.name}
                    </span>
                    <button
                      type="button"
                      onClick={() => void loadSelectedDbSchema(true)}
                      className="inline-flex items-center gap-1 rounded border border-border-medium px-2.5 py-1 hover:bg-surface-hover"
                    >
                      <RefreshCw className="h-3 w-3" /> 实时刷新 Schema
                    </button>
                  </div>

                  {/* dlt Table Sync Controls */}
                  <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg bg-surface-tertiary p-2.5">
                    <span className="font-medium">dlt 增量同步:</span>
                    <select
                      value={syncSourceId}
                      onChange={(e) => setSyncSourceId(e.target.value)}
                      className="rounded border border-border-medium bg-surface-primary px-2 py-1"
                    >
                      <option value="">选择 database 数据源</option>
                      {sources
                        .filter((s) => s.kind === 'database')
                        .map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.name}
                          </option>
                        ))}
                    </select>
                    <select
                      value={syncTableKey}
                      onChange={(e) => {
                        const nextKey = e.target.value;
                        setSyncTableKey(nextKey);
                        const spec = activeConn.tables.find(
                          (t) => `${t.schema_name}.${t.table_name}` === nextKey,
                        );
                        setSyncWatermark(spec?.watermark || '');
                      }}
                      className="rounded border border-border-medium bg-surface-primary px-2 py-1 font-mono"
                    >
                      {activeConn.tables.map((t) => {
                        const k = `${t.schema_name}.${t.table_name}`;
                        return (
                          <option key={k} value={k}>
                            {k}
                          </option>
                        );
                      })}
                    </select>
                    <select
                      aria-label="水位列"
                      data-testid="db-sync-watermark-select"
                      value={syncWatermark}
                      onChange={(e) => setSyncWatermark(e.target.value)}
                      className="rounded border border-border-medium bg-surface-primary px-2 py-1 font-mono"
                    >
                      <option value="">选择水位列 (watermark)</option>
                      {(
                        dbSchema?.tables.find(
                          (tb) => `${tb.schema_name}.${tb.table_name}` === syncTableKey,
                        )?.columns || []
                      ).map((col) => (
                        <option key={col.name} value={col.name}>
                          {col.name}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      onClick={async () => {
                        if (!syncTableKey || !syncWatermark.trim()) {
                          setError('请先选择有效的水位列');
                          return;
                        }
                        try {
                          await handleSaveWatermark(activeConn, syncTableKey, syncWatermark);
                          setNotice(`已保存 ${syncTableKey} 水位列：${syncWatermark}`);
                        } catch (e) {
                          setError(e instanceof Error ? e.message : '保存水位列失败');
                        }
                      }}
                      className="rounded border border-border-medium px-2 py-1 hover:bg-surface-hover"
                    >
                      保存水位列
                    </button>
                    <label className="flex items-center gap-1">
                      <input
                        type="checkbox"
                        checked={reconcileDeleted}
                        onChange={(e) => setReconcileDeleted(e.target.checked)}
                      />
                      删除对账
                    </label>
                    <button
                      type="button"
                      onClick={handleSyncTable}
                      className="rounded bg-emerald-600 px-2.5 py-1 text-white hover:bg-emerald-500"
                    >
                      触发同步
                    </button>
                  </div>

                  <div className="max-h-60 space-y-3 overflow-auto">
                    {(dbSchema?.tables || []).map((tb) => {
                      const tKey = `${tb.schema_name}.${tb.table_name}`;
                      const govCols = activeConn.governance?.tables?.[tKey]?.columns || {};
                      return (
                        <div key={tKey} className="rounded-lg border border-border-light p-2.5">
                          <div className="mb-1.5 font-mono font-semibold">{tKey}</div>
                          <table className="w-full text-left text-[11px]">
                            <thead className="text-text-secondary">
                              <tr>
                                <th className="py-1">列名</th>
                                <th className="py-1">类型</th>
                                <th className="py-1">查询输出脱敏规则</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-border-light">
                              {tb.columns.map((col) => {
                                const currentMask = (govCols[col.name]?.mask || 'none') as MaskRule;
                                return (
                                  <tr key={col.name}>
                                    <td className="py-1 font-mono">{col.name}</td>
                                    <td className="py-1 text-text-secondary">{col.data_type}</td>
                                    <td className="py-1">
                                      <select
                                        value={currentMask}
                                        onChange={(e) =>
                                          void handleUpdateColumnMask(
                                            activeConn,
                                            tKey,
                                            col.name,
                                            e.target.value as MaskRule,
                                          )
                                        }
                                        className="rounded border border-border-medium bg-surface-primary px-2 py-0.5"
                                      >
                                        {MASK_RULES.map((r) => (
                                          <option key={r.value} value={r.value}>
                                            {r.label}
                                          </option>
                                        ))}
                                      </select>
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                      );
                    })}
                  </div>
                </div>

                {/* Real Read-Only SQLGlot Gateway */}
                <div className="space-y-2 rounded-xl border border-border-light bg-surface-secondary p-4 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold">只读 SQL 网关（SQLGlot 审计 + 列级脱敏）</span>
                    <button
                      type="button"
                      onClick={handleRunSql}
                      className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1 font-medium text-white hover:bg-emerald-500"
                    >
                      <Play className="h-3.5 w-3.5" /> 执行 SELECT
                    </button>
                  </div>
                  <textarea
                    rows={3}
                    value={sqlText}
                    onChange={(e) => setSqlText(e.target.value)}
                    className="w-full rounded-lg border border-border-medium bg-surface-primary p-2 font-mono text-xs"
                  />
                  {sqlResult && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] text-text-secondary">
                        返回 {sqlResult.row_count} 行 · 耗时 {sqlResult.duration_ms} ms
                      </div>
                      <div className="max-h-56 overflow-auto rounded border border-border-light">
                        <table className="w-full text-left text-[11px]">
                          <thead className="bg-surface-tertiary">
                            <tr>
                              {sqlResult.columns.map((c) => (
                                <th key={c} className="px-2.5 py-1.5 font-mono">
                                  {c}
                                </th>
                              ))}
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border-light">
                            {sqlResult.rows.map((row, idx) => (
                              <tr key={idx}>
                                {row.map((cell, ci) => (
                                  <td key={ci} className="px-2.5 py-1 font-mono">
                                    {cell === null ? 'NULL' : String(cell)}
                                  </td>
                                ))}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* TAB 4: ASSET PERMISSIONS MATRIX (D5 - Real /v1/data/permissions) */}
      {activeTab === 'permissions' && (
        <div className="flex-1 space-y-4 overflow-auto p-5 text-xs">
          <div className="rounded-xl border border-border-light bg-surface-secondary p-4">
            <div className="mb-3 flex items-center gap-1.5 text-sm font-semibold">
              <Shield className="h-4 w-4 text-emerald-400" />
              租户资产级权限矩阵 (/v1/data/permissions)
            </div>
            <table className="w-full text-left">
              <thead className="border-b border-border-light bg-surface-tertiary text-text-secondary">
                <tr>
                  <th className="px-3 py-2">资产名称</th>
                  <th className="px-3 py-2">类型</th>
                  <th className="px-3 py-2">启用状态</th>
                  <th className="px-3 py-2">授权操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-light">
                {sources.map((s) => {
                  const perm = permissions.find(
                    (p) => p.asset_type === 'source' && p.asset_id === s.id,
                  );
                  const enabled = perm ? perm.enabled : true;
                  return (
                    <tr key={`source-${s.id}`}>
                      <td className="px-3 py-2 font-medium">{s.name}</td>
                      <td className="px-3 py-2 font-mono">source ({s.kind})</td>
                      <td className="px-3 py-2">
                        <span
                          className={`inline-flex items-center gap-1 ${
                            enabled ? 'text-emerald-400' : 'text-amber-400'
                          }`}
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          {enabled ? '已授权' : '已禁用'}
                        </span>
                      </td>
                      <td className="px-3 py-2">
                        <button
                          type="button"
                          onClick={() => void handleTogglePermission('source', s.id, perm)}
                          className="inline-flex items-center gap-1 rounded border border-border-medium px-2.5 py-1 hover:bg-surface-hover"
                        >
                          <Save className="h-3 w-3" /> {enabled ? '停用授权' : '开启授权'}
                        </button>
                      </td>
                    </tr>
                  );
                })}
                {connections.map((c) => {
                  const perm = permissions.find(
                    (p) => p.asset_type === 'db_connection' && p.asset_id === c.id,
                  );
                  const enabled = perm ? perm.enabled : true;
                  return (
                    <tr key={`db-${c.id}`}>
                      <td className="px-3 py-2 font-medium">{c.name}</td>
                      <td className="px-3 py-2 font-mono">db_connection ({c.dialect})</td>
                      <td className="px-3 py-2">
                        <span
                          className={`inline-flex items-center gap-1 ${
                            enabled ? 'text-emerald-400' : 'text-amber-400'
                          }`}
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          {enabled ? '已授权' : '已禁用'}
                        </span>
                      </td>
                      <td className="px-3 py-2">
                        <button
                          type="button"
                          onClick={() => void handleTogglePermission('db_connection', c.id, perm)}
                          className="inline-flex items-center gap-1 rounded border border-border-medium px-2.5 py-1 hover:bg-surface-hover"
                        >
                          <Save className="h-3 w-3" /> {enabled ? '停用授权' : '开启授权'}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
