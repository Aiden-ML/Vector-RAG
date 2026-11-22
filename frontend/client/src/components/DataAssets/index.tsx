import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, BookOpen, Database, Plus } from 'lucide-react';
import type {
  AssetHubView,
  AssetKind,
  DatabaseSource,
  DataHubState,
  DataTableAsset,
  KnowledgeBaseAsset,
  TimeRange,
} from './types';
import { INITIAL_DATA_HUB } from './data';
import { fetchRealDataHubState } from './adapter';
import { vectorApi } from '~/services/vectorApi';
import DataCockpit from './DataCockpit';
import AssetDetailDrawer from './AssetDetailDrawer';
import KnowledgeBaseView, { type KbSubTab } from './KnowledgeBaseView';
import DatabaseManageView, { type DbSubTab } from './DatabaseManageView';
import {
  CreateDbModal,
  CreateKbModal,
  type CreateDbPayload,
  type CreateKbPayload,
} from './CreateAssetModals';
import OpenSidebar from '~/components/Chat/Menus/OpenSidebar';
import useDrawerViewport from '~/hooks/Nav/useDrawerViewport';
import { cn } from '~/utils';

const EMPTY_DATA_HUB: DataHubState = {
  knowledgeBases: [],
  databases: [],
  jobs: [],
  trends: {
    today: [],
    '7d': [],
    '30d': [],
  },
  mcpConnectors: [],
  accessLogs: [],
};

function buildDbGovernancePayload(src: DatabaseSource): Record<string, unknown> {
  const tablesMap: Record<string, unknown> = {};
  for (const t of src.tables) {
    const colsMap: Record<string, unknown> = {};
    for (const c of t.columns) {
      colsMap[c.name] = {
        alias: c.alias,
        comment: c.comment,
        mask: c.maskRule,
        data_type: c.dataType,
      };
    }
    tablesMap[t.name] = {
      alias: t.alias,
      agent_whitelist: t.agentWhitelist,
      columns: colsMap,
      sql_templates: t.sqlTemplates,
    };
  }
  return {
    host: src.host,
    sync_mode: src.syncMode,
    sync_schedule: src.syncSchedule,
    tables: tablesMap,
  };
}

export default function DataAssetsPage() {
  const isSmallScreen = useDrawerViewport();
  const [hub, setHub] = useState<DataHubState>(EMPTY_DATA_HUB);
  const [view, setView] = useState<AssetHubView>('dashboard');
  const [timeRange, setTimeRange] = useState<TimeRange>('7d');

  const [selectedKbId, setSelectedKbId] = useState<string>('');
  const [kbSubTab, setKbSubTab] = useState<KbSubTab>('docs');
  const [kbInspectDocId, setKbInspectDocId] = useState<string | null>(null);

  const [selectedTableId, setSelectedTableId] = useState<string>('');
  const [dbSubTab, setDbSubTab] = useState<DbSubTab>('schema');

  const [drawerTarget, setDrawerTarget] = useState<{ kind: AssetKind; id: string } | null>(null);

  const [showCreateKb, setShowCreateKb] = useState(false);
  const [showCreateDb, setShowCreateDb] = useState(false);
  const [backendConnected, setBackendConnected] = useState<boolean>(false);
  const [backendError, setBackendError] = useState<string | null>(null);
  const backendConnectedRef = useRef<boolean>(false);

  const refreshFromBackend = useCallback(async () => {
    try {
      const realState = await fetchRealDataHubState();
      backendConnectedRef.current = true;
      setBackendConnected(true);
      setBackendError(null);
      setHub(realState);
    } catch (err) {
      backendConnectedRef.current = false;
      setBackendConnected(false);
      setBackendError(
        err instanceof Error
          ? `数据中台后端暂不可用：${err.message}`
          : '数据中台后端暂不可用，请检查 Vector API 服务状态',
      );
    }
  }, []);

  useEffect(() => {
    void refreshFromBackend();
  }, [refreshFromBackend]);

  const updateHub = useCallback((updater: (prev: DataHubState) => DataHubState) => {
    setHub((prev) => updater(prev));
  }, []);

  const handleNavigateView = useCallback(
    (nextView: AssetHubView, targetId?: string, subTab?: string, docId?: string) => {
      setDrawerTarget(null);
      setView(nextView);
      if (nextView === 'kb') {
        setSelectedKbId(targetId ?? '');
        setKbInspectDocId(docId ?? null);
        if (subTab === 'docs' || subTab === 'chunking' || subTab === 'recall' || subTab === 'permissions') {
          setKbSubTab(subTab);
        } else {
          setKbSubTab('docs');
        }
      } else if (nextView === 'db') {
        setKbInspectDocId(null);
        setSelectedTableId(targetId ?? '');
        if (subTab === 'schema' || subTab === 'sync' || subTab === 'sql' || subTab === 'permissions') {
          setDbSubTab(subTab);
        } else {
          setDbSubTab('schema');
        }
      }
    },
    [],
  );

  const handleReconnectDb = useCallback(
    async (sourceId: string) => {
      try {
        const res = await vectorApi.probeDbConnection(sourceId);
        if (res && res.ok !== false) {
          await refreshFromBackend();
          updateHub((prev) => ({
            ...prev,
            databases: prev.databases.map((src) =>
              src.id === sourceId
                ? {
                    ...src,
                    status: 'online',
                    lastError: undefined,
                    lastSyncAt: '刚刚',
                    lastSyncDurationSec: Number(((res.latency_ms || 0) / 1000).toFixed(2)),
                  }
                : src,
            ),
          }));
        } else {
          updateHub((prev) => ({
            ...prev,
            databases: prev.databases.map((src) =>
              src.id === sourceId
                ? {
                    ...src,
                    status: 'disconnected',
                    lastError: res?.message || '数据库重连失败',
                  }
                : src,
            ),
          }));
        }
      } catch (err) {
        updateHub((prev) => ({
          ...prev,
          databases: prev.databases.map((src) =>
            src.id === sourceId
              ? {
                  ...src,
                  status: 'disconnected',
                  lastError: err instanceof Error ? err.message : '数据库重连失败',
                }
              : src,
          ),
        }));
      }
    },
    [refreshFromBackend, updateHub],
  );

  const handleReconnectMcp = useCallback(
    (mcpId: string) => {
      updateHub((prev) => ({
        ...prev,
        mcpConnectors: (prev.mcpConnectors ?? []).map((mcp) =>
          mcp.id === mcpId ? { ...mcp, status: 'online', latencyMs: 16 } : mcp,
        ),
      }));
    },
    [updateHub],
  );

  const handleUpdateKb = useCallback(
    (kbId: string, updater: (kb: KnowledgeBaseAsset) => KnowledgeBaseAsset) => {
      updateHub((prev) => {
        const before = prev.knowledgeBases.find((kb) => kb.id === kbId);
        const nextList = prev.knowledgeBases.map((kb) => (kb.id === kbId ? updater(kb) : kb));
        const after = nextList.find((kb) => kb.id === kbId);
        if (backendConnectedRef.current && before && after) {
          const permChanged =
            before.enabled !== after.enabled ||
            JSON.stringify(before.authorizedProjects) !== JSON.stringify(after.authorizedProjects) ||
            JSON.stringify(before.authorizedSubAgents) !== JSON.stringify(after.authorizedSubAgents);
          if (permChanged) {
            void vectorApi
              .upsertAssetPermission('source', kbId, {
                enabled: after.enabled,
                allowed_projects: after.authorizedProjects,
                allowed_subagents: after.authorizedSubAgents,
              })
              .catch(() => undefined);
          }
          const cfgChanged =
            before.name !== after.name ||
            before.domain !== after.domain ||
            before.description !== after.description ||
            before.chunkSize !== after.chunkSize ||
            before.chunkOverlap !== after.chunkOverlap ||
            before.chunkStrategy !== after.chunkStrategy ||
            before.enableOcr !== after.enableOcr ||
            before.tableToMarkdown !== after.tableToMarkdown ||
            before.defaultRetrieval !== after.defaultRetrieval;
          if (cfgChanged) {
            void vectorApi
              .updateSource(kbId, {
                name: after.name,
                config: {
                  domain: after.domain,
                  description: after.description,
                  chunk_size: Math.max(256, after.chunkSize),
                  chunk_overlap: Math.max(0, after.chunkOverlap),
                  chunk_strategy: after.chunkStrategy,
                  enable_ocr: after.enableOcr,
                  table_to_markdown: after.tableToMarkdown,
                  default_retrieval: after.defaultRetrieval,
                },
              })
              .catch(() => undefined);
          }
        }
        return {
          ...prev,
          knowledgeBases: nextList,
        };
      });
    },
    [updateHub],
  );

  const handleDeleteKb = useCallback(
    (kbId: string) => {
      if (backendConnectedRef.current) {
        void vectorApi
          .deleteSource(kbId)
          .then(() => refreshFromBackend())
          .catch(() => undefined);
      }
      setDrawerTarget((curr) => (curr?.kind === 'kb' && curr.id === kbId ? null : curr));
      updateHub((prev) => {
        const remaining = prev.knowledgeBases.filter((kb) => kb.id !== kbId);
        if (selectedKbId === kbId && remaining[0]) {
          setSelectedKbId(remaining[0].id);
        }
        return {
          ...prev,
          knowledgeBases: remaining,
          jobs: prev.jobs.filter((j) => !(j.assetKind === 'kb' && j.assetId === kbId)),
        };
      });
    },
    [updateHub, selectedKbId, refreshFromBackend],
  );

  const handleUpdateSource = useCallback(
    (sourceId: string, updater: (src: DatabaseSource) => DatabaseSource) => {
      updateHub((prev) => {
        const before = prev.databases.find((s) => s.id === sourceId);
        const nextDatabases = prev.databases.map((src) =>
          src.id === sourceId ? updater(src) : src,
        );
        const after = nextDatabases.find((s) => s.id === sourceId);
        if (backendConnectedRef.current && before && after) {
          const govChanged =
            before.host !== after.host ||
            before.syncMode !== after.syncMode ||
            before.syncSchedule !== after.syncSchedule ||
            JSON.stringify(before.tables.map((t) => ({ id: t.id, wl: t.agentWhitelist, cols: t.columns, tpl: t.sqlTemplates }))) !==
              JSON.stringify(after.tables.map((t) => ({ id: t.id, wl: t.agentWhitelist, cols: t.columns, tpl: t.sqlTemplates })));
          if (govChanged) {
            void vectorApi
              .updateDbGovernance(sourceId, buildDbGovernancePayload(after))
              .catch(() => undefined);
          }
          const firstBefore = before.tables[0];
          const firstAfter = after.tables[0];
          if (
            firstBefore &&
            firstAfter &&
            (JSON.stringify(firstBefore.authorizedProjects) !==
              JSON.stringify(firstAfter.authorizedProjects) ||
              JSON.stringify(firstBefore.authorizedSubAgents) !==
                JSON.stringify(firstAfter.authorizedSubAgents))
          ) {
            void vectorApi
              .upsertAssetPermission('db_connection', sourceId, {
                enabled: after.tables.some((t) => t.agentWhitelist),
                allowed_projects: firstAfter.authorizedProjects,
                allowed_subagents: firstAfter.authorizedSubAgents,
              })
              .catch(() => undefined);
          }
          if (before.tables.length !== after.tables.length) {
            const specs = after.tables.map((t) => {
              const dot = t.name.indexOf('.');
              return {
                schema_name: dot >= 0 ? t.name.slice(0, dot) : 'public',
                table_name: dot >= 0 ? t.name.slice(dot + 1) : t.name,
                index_mode: 'batch' as const,
              };
            });
            void vectorApi.updateDbTables(sourceId, specs).catch(() => undefined);
          }
        }
        return {
          ...prev,
          databases: nextDatabases,
        };
      });
    },
    [updateHub],
  );

  const handleDeleteSource = useCallback(
    (sourceId: string) => {
      if (backendConnectedRef.current) {
        void vectorApi
          .deleteDbConnection(sourceId)
          .then(() => refreshFromBackend())
          .catch(() => undefined);
      }
      updateHub((prev) => {
        const removedTableIds = new Set(
          prev.databases.find((s) => s.id === sourceId)?.tables.map((t) => t.id) ?? [],
        );
        const remaining = prev.databases.filter((s) => s.id !== sourceId);
        if (removedTableIds.has(selectedTableId)) {
          const nextTbl = remaining.flatMap((s) => s.tables)[0];
          if (nextTbl) setSelectedTableId(nextTbl.id);
        }
        setDrawerTarget((curr) =>
          curr?.kind === 'table' && removedTableIds.has(curr.id) ? null : curr,
        );
        return {
          ...prev,
          databases: remaining,
          jobs: prev.jobs.filter((j) => !(j.assetKind === 'table' && removedTableIds.has(j.assetId))),
        };
      });
    },
    [updateHub, selectedTableId],
  );

  const handleUpdateTable = useCallback(
    (tableId: string, updater: (tbl: DataTableAsset) => DataTableAsset) => {
      updateHub((prev) => {
        let changedSource: DatabaseSource | null = null;
        let changedTableBefore: DataTableAsset | null = null;
        let changedTableAfter: DataTableAsset | null = null;
        const nextDatabases = prev.databases.map((src) => {
          const hit = src.tables.find((t) => t.id === tableId);
          if (!hit) return src;
          changedTableBefore = hit;
          const updatedTable = updater(hit);
          changedTableAfter = updatedTable;
          const nextSrc = {
            ...src,
            tables: src.tables.map((t) => (t.id === tableId ? updatedTable : t)),
          };
          changedSource = nextSrc;
          return nextSrc;
        });
        if (backendConnectedRef.current && changedSource && changedTableBefore && changedTableAfter) {
          const src = changedSource as DatabaseSource;
          const tbBefore = changedTableBefore as DataTableAsset;
          const tbAfter = changedTableAfter as DataTableAsset;
          void vectorApi
            .updateDbGovernance(src.id, buildDbGovernancePayload(src))
            .catch(() => undefined);
          if (
            tbBefore.agentWhitelist !== tbAfter.agentWhitelist ||
            JSON.stringify(tbBefore.authorizedProjects) !==
              JSON.stringify(tbAfter.authorizedProjects) ||
            JSON.stringify(tbBefore.authorizedSubAgents) !==
              JSON.stringify(tbAfter.authorizedSubAgents)
          ) {
            void vectorApi
              .upsertAssetPermission('db_connection', src.id, {
                enabled: src.tables.some((t) => t.agentWhitelist),
                allowed_projects: tbAfter.authorizedProjects,
                allowed_subagents: tbAfter.authorizedSubAgents,
              })
              .catch(() => undefined);
          }
        }
        return {
          ...prev,
          databases: nextDatabases,
        };
      });
    },
    [updateHub],
  );

  const handleDeleteTable = useCallback(
    (tableId: string) => {
      setDrawerTarget((curr) => (curr?.kind === 'table' && curr.id === tableId ? null : curr));
      updateHub((prev) => {
        let ownerId: string | null = null;
        let remainingSpecs: Array<{ schema_name: string; table_name: string; index_mode: 'batch' }> = [];
        const nextDatabases = prev.databases.map((src) => {
          if (!src.tables.some((t) => t.id === tableId)) return src;
          ownerId = src.id;
          const remainingTables = src.tables.filter((t) => t.id !== tableId);
          remainingSpecs = remainingTables.map((t) => {
            const dot = t.name.indexOf('.');
            return {
              schema_name: dot >= 0 ? t.name.slice(0, dot) : 'public',
              table_name: dot >= 0 ? t.name.slice(dot + 1) : t.name,
              index_mode: 'batch' as const,
            };
          });
          return {
            ...src,
            tables: remainingTables,
          };
        });
        if (backendConnectedRef.current && ownerId) {
          void vectorApi.updateDbTables(ownerId, remainingSpecs).catch(() => undefined);
        }
        if (selectedTableId === tableId) {
          const nextTbl = nextDatabases.flatMap((s) => s.tables)[0];
          if (nextTbl) setSelectedTableId(nextTbl.id);
        }
        return {
          ...prev,
          databases: nextDatabases,
          jobs: prev.jobs.filter((j) => !(j.assetKind === 'table' && j.assetId === tableId)),
        };
      });
    },
    [updateHub, selectedTableId],
  );

  const handleDeleteAsset = useCallback(
    (kind: AssetKind, id: string) => {
      if (kind === 'kb') {
        handleDeleteKb(id);
      } else {
        handleDeleteTable(id);
      }
    },
    [handleDeleteKb, handleDeleteTable],
  );

  const handleRetryJob = useCallback(
    (jobId: string) => {
      if (backendConnected) {
        void vectorApi
          .retryJob(jobId)
          .then(() => refreshFromBackend())
          .catch(() => undefined);
      }
      updateHub((prev) => ({
        ...prev,
        jobs: prev.jobs.map((j) =>
          j.id === jobId
            ? { ...j, status: 'completed', progress: 100, detail: '重试完成', timestamp: '刚刚' }
            : j,
        ),
      }));
    },
    [updateHub],
  );

  const handleCreateKb = (payload: CreateKbPayload) => {
    if (backendConnectedRef.current) {
      void vectorApi
        .createSource({
          name: payload.name,
          kind: 'file',
          config: {
            domain: payload.domain,
            description: payload.description,
            chunk_size: payload.chunkSize,
            chunk_overlap: payload.chunkOverlap,
          },
        })
        .then(async (created) => {
          await vectorApi
            .upsertAssetPermission('source', created.id, {
              enabled: true,
              allowed_projects: payload.authorizedProjects,
              allowed_subagents: ['Vector 主智能体'],
            })
            .catch(() => undefined);
          await refreshFromBackend();
          setSelectedKbId(created.id);
          setView('kb');
        })
        .catch(() => undefined);
      return;
    }
    const newKb: KnowledgeBaseAsset = {
      id: `kb-${Date.now()}`,
      name: payload.name,
      domain: payload.domain,
      owner: 'Vector Admin',
      description: payload.description,
      embeddingModel: payload.embeddingModel,
      vectorDim: payload.vectorDim,
      defaultRetrieval: payload.defaultRetrieval,
      chunkStrategy: payload.chunkStrategy,
      chunkSize: payload.chunkSize,
      chunkOverlap: payload.chunkOverlap,
      enableOcr: payload.enableOcr,
      tableToMarkdown: payload.tableToMarkdown,
      enabled: true,
      calls7d: 0,
      callsDeltaPct: 0,
      authorizedProjects: payload.authorizedProjects,
      authorizedSubAgents: ['Vector 主智能体'],
      upstreamSource: '手动上传',
      downstreamConsumers: payload.authorizedProjects,
      documents: [],
    };
    updateHub((prev) => ({ ...prev, knowledgeBases: [newKb, ...prev.knowledgeBases] }));
    setSelectedKbId(newKb.id);
    setView('kb');
  };

  const handleCreateDb = (payload: CreateDbPayload) => {
    if (backendConnectedRef.current && payload.dsn) {
      const tables =
        payload.discoveredTables && payload.discoveredTables.length > 0
          ? payload.discoveredTables
          : [];
      void vectorApi
        .createDbConnection({
          name: payload.name,
          dsn: payload.dsn,
          tables,
        })
        .then(async (created) => {
          await vectorApi
            .upsertAssetPermission('db_connection', created.id, {
              enabled: true,
              allowed_projects: ['数据分析与 SQL 审计'],
              allowed_subagents: ['数据查询 SubAgent'],
            })
            .catch(() => undefined);
          await refreshFromBackend();
          setSelectedTableId('');
          setView('db');
        })
        .catch(() => undefined);
      return;
    }
    const tblId = `tbl-${Date.now()}`;
    const srcId = `src-${Date.now()}`;
    const newSource: DatabaseSource = {
      id: srcId,
      name: payload.name,
      engine: payload.engine,
      host: payload.host,
      readOnlyVerified: payload.readOnlyVerified,
      status: 'online',
      syncMode: payload.syncMode,
      syncSchedule: payload.syncMode === 'realtime_ro' ? '实时只读' : '每 15 分钟',
      lastSyncAt: '刚刚',
      lastSyncDurationSec: 0.8,
      tables: [
        {
          id: tblId,
          sourceId: srcId,
          name: 'analytics_overview',
          alias: '指标总表',
          domain: '业务分析',
          owner: 'Vector Admin',
          rowCount: 12400,
          updatedAt: '刚刚',
          freshnessDelayMin: 1,
          qualityStatus: 'healthy',
          qualityAlerts: [],
          agentWhitelist: true,
          calls7d: 0,
          callsDeltaPct: 0,
          authorizedProjects: ['数据分析与 SQL 审计'],
          authorizedSubAgents: ['数据查询 SubAgent'],
          upstreamSource: `${payload.engine} (${payload.name})`,
          downstreamConsumers: ['数据分析与 SQL 审计'],
          columns: [
            {
              name: 'id',
              dataType: 'bigint',
              isPrimaryKey: true,
              alias: '主键',
              comment: '',
              nullRatePct: 0,
              maskRule: 'none',
            },
            {
              name: 'metric_name',
              dataType: 'varchar(64)',
              alias: '指标名',
              comment: '',
              nullRatePct: 0,
              maskRule: 'none',
            },
            {
              name: 'metric_value',
              dataType: 'decimal(12,2)',
              alias: '指标值',
              comment: '',
              nullRatePct: 0,
              maskRule: 'none',
            },
          ],
          sampleRows: [
            { id: 1, metric_name: 'dau', metric_value: 18420 },
            { id: 2, metric_name: 'rag_hit_rate', metric_value: 96.4 },
          ],
          sqlTemplates: [],
        },
      ],
    };
    updateHub((prev) => ({ ...prev, databases: [newSource, ...prev.databases] }));
    setSelectedTableId('');
    setView('db');
  };

  const drawerEntity = useMemo(() => {
    if (!drawerTarget) return {};
    if (drawerTarget.kind === 'kb') {
      return { kb: hub.knowledgeBases.find((k) => k.id === drawerTarget.id) };
    }
    for (const src of hub.databases) {
      const table = src.tables.find((t) => t.id === drawerTarget.id);
      if (table) return { table, sourceName: src.name };
    }
    return {};
  }, [drawerTarget, hub]);

  return (
    <div
      data-testid="data-assets-page"
      className="bg-surface-canvas text-text-primary flex h-full w-full flex-col overflow-hidden"
    >
      {/* Ultra-minimal Top Header — NO top tab switcher; jump directly from Dashboard cards */}
      <header className="border-border-light/70 flex h-12 shrink-0 items-center justify-between gap-3 border-b px-5">
        <div className="flex min-w-0 items-center gap-3">
          {isSmallScreen && <OpenSidebar testId="assets-open-sidebar" />}
          {view === 'dashboard' ? (
            <div className="flex items-center gap-2">
              <Database className="h-4 w-4 text-[#6EEDDE]" />
              <h1 className="text-text-primary text-sm font-semibold">资产管理</h1>
            </div>
          ) : (
            <div className="flex items-center gap-2.5">
              <button
                type="button"
                data-testid="assets-back-dashboard"
                onClick={() => setView('dashboard')}
                className="text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex h-7 items-center gap-1.5 rounded-lg px-2 text-xs font-medium transition-colors"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                <span>返回资产总览</span>
              </button>
              <span className="bg-border-light h-4 w-px" />
              <span className="text-text-primary inline-flex items-center gap-1.5 text-sm font-semibold">
                {view === 'kb' ? (
                  <>
                    <BookOpen className="h-4 w-4 text-[#6EEDDE]" />
                    <span>知识库管理</span>
                  </>
                ) : (
                  <>
                    <Database className="h-4 w-4 text-[#60A5FA]" />
                    <span>数据库管理</span>
                  </>
                )}
              </span>
            </div>
          )}
        </div>

        {view === 'dashboard' && (
          <div className="flex items-center gap-2">
            <div className="border-border-light bg-surface-secondary/70 inline-flex items-center rounded-lg border p-0.5">
              {(
                [
                  { id: 'today', label: '今日' },
                  { id: '7d', label: '7天' },
                  { id: '30d', label: '30天' },
                ] as const
              ).map((r) => (
                <button
                  key={r.id}
                  type="button"
                  data-testid={`timerange-${r.id}`}
                  onClick={() => setTimeRange(r.id)}
                  className={cn(
                    'rounded-md px-2.5 py-1 text-xs font-medium transition-colors',
                    timeRange === r.id
                      ? 'bg-[#6EEDDE]/18 text-[#6EEDDE]'
                      : 'text-text-secondary hover:text-text-primary',
                  )}
                >
                  {r.label}
                </button>
              ))}
            </div>

            <button
              type="button"
              data-testid="header-create-kb"
              onClick={() => setShowCreateKb(true)}
              className="border-border-light bg-surface-secondary/70 hover:bg-surface-hover text-text-primary inline-flex h-8 items-center gap-1 rounded-lg border px-2.5 text-xs font-medium transition-colors"
            >
              <Plus className="h-3.5 w-3.5 text-[#6EEDDE]" />
              <span>新建知识库</span>
            </button>
            <button
              type="button"
              data-testid="header-create-db"
              onClick={() => setShowCreateDb(true)}
              className="border-border-light bg-surface-secondary/70 hover:bg-surface-hover text-text-primary inline-flex h-8 items-center gap-1 rounded-lg border px-2.5 text-xs font-medium transition-colors"
            >
              <Plus className="h-3.5 w-3.5 text-[#60A5FA]" />
              <span>接入数据源</span>
            </button>
          </div>
        )}
      </header>

      {backendError && (
        <div
          role="alert"
          data-testid="assets-backend-error"
          className="border-b border-red-500/30 bg-red-500/10 px-5 py-2.5 text-xs text-red-300 flex items-center justify-between gap-3"
        >
          <span>{backendError}</span>
          <button
            type="button"
            onClick={() => void refreshFromBackend()}
            className="shrink-0 rounded-md border border-red-400/40 bg-red-500/20 px-2.5 py-1 text-xs font-medium text-red-100 hover:bg-red-500/30"
          >
            重试连接
          </button>
        </div>
      )}

      {/* Main Content Canvas — Breathable page scroll + generous internal list caps */}
      <main className="flex-1 overflow-y-auto px-5 py-4">
        <div className="mx-auto w-full max-w-[1600px]">
          {view === 'dashboard' && (
            <DataCockpit
              state={hub}
              timeRange={timeRange}
              onNavigateView={handleNavigateView}
              onSelectAsset={(kind, id) => setDrawerTarget({ kind, id })}
              onDeleteAsset={handleDeleteAsset}
              onReconnectDb={handleReconnectDb}
              onReconnectMcp={handleReconnectMcp}
            />
          )}

          {view === 'kb' && (
            <KnowledgeBaseView
              knowledgeBases={hub.knowledgeBases}
              selectedKbId={selectedKbId}
              initialSubTab={kbSubTab}
              initialInspectDocId={kbInspectDocId}
              onSelectKb={setSelectedKbId}
              onUpdateKb={handleUpdateKb}
              onDeleteKb={handleDeleteKb}
              onOpenCreateKb={() => setShowCreateKb(true)}
              onRefreshBackend={refreshFromBackend}
            />
          )}

          {view === 'db' && (
            <DatabaseManageView
              databases={hub.databases}
              selectedTableId={selectedTableId}
              initialSubTab={dbSubTab}
              onSelectTable={setSelectedTableId}
              onUpdateSource={handleUpdateSource}
              onDeleteSource={handleDeleteSource}
              onUpdateTable={handleUpdateTable}
              onDeleteTable={handleDeleteTable}
              onOpenCreateDb={() => setShowCreateDb(true)}
            />
          )}
        </div>
      </main>

      {/* Slide-Over Asset Quick-Manage & Lineage Drawer */}
      <AssetDetailDrawer
        open={drawerTarget !== null}
        kind={drawerTarget?.kind ?? null}
        kb={drawerEntity.kb}
        table={drawerEntity.table}
        sourceName={drawerEntity.sourceName}
        onClose={() => setDrawerTarget(null)}
        onToggleEnabled={() => {
          if (!drawerTarget) return;
          if (drawerTarget.kind === 'kb') {
            handleUpdateKb(drawerTarget.id, (k) => ({ ...k, enabled: !k.enabled }));
          } else {
            handleUpdateTable(drawerTarget.id, (t) => ({
              ...t,
              agentWhitelist: !t.agentWhitelist,
            }));
          }
        }}
        onToggleProjectAuth={(proj) => {
          if (!drawerTarget) return;
          const toggle = (list: string[]) =>
            list.includes(proj) ? list.filter((p) => p !== proj) : [...list, proj];
          if (drawerTarget.kind === 'kb') {
            handleUpdateKb(drawerTarget.id, (k) => ({
              ...k,
              authorizedProjects: toggle(k.authorizedProjects),
            }));
          } else {
            handleUpdateTable(drawerTarget.id, (t) => ({
              ...t,
              authorizedProjects: toggle(t.authorizedProjects),
            }));
          }
        }}
        onToggleSubAgentAuth={(ag) => {
          if (!drawerTarget) return;
          const toggle = (list: string[]) =>
            list.includes(ag) ? list.filter((a) => a !== ag) : [...list, ag];
          if (drawerTarget.kind === 'kb') {
            handleUpdateKb(drawerTarget.id, (k) => ({
              ...k,
              authorizedSubAgents: toggle(k.authorizedSubAgents),
            }));
          } else {
            handleUpdateTable(drawerTarget.id, (t) => ({
              ...t,
              authorizedSubAgents: toggle(t.authorizedSubAgents),
            }));
          }
        }}
        onDeleteAsset={() => {
          if (!drawerTarget) return;
          handleDeleteAsset(drawerTarget.kind, drawerTarget.id);
        }}
        onJumpToWorkspace={handleNavigateView}
      />

      {/* Guided Foolproof Create Knowledge Base Modal */}
      <CreateKbModal
        open={showCreateKb}
        onClose={() => setShowCreateKb(false)}
        onCreate={handleCreateKb}
      />

      {/* Guided Foolproof Connect Database Source Modal */}
      <CreateDbModal
        open={showCreateDb}
        onClose={() => setShowCreateDb(false)}
        onCreate={handleCreateDb}
      />
    </div>
  );
}
