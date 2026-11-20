import { useCallback, useMemo, useState } from 'react';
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

const STORAGE_KEY = 'vector_data_hub_state_v7';

function loadInitialHubState(): DataHubState {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as DataHubState;
      if (parsed?.knowledgeBases && parsed?.databases) {
        return {
          ...INITIAL_DATA_HUB,
          ...parsed,
          mcpConnectors: parsed.mcpConnectors ?? INITIAL_DATA_HUB.mcpConnectors,
          accessLogs: parsed.accessLogs ?? INITIAL_DATA_HUB.accessLogs,
        };
      }
    }
  } catch {
    // ignore storage errors
  }
  return INITIAL_DATA_HUB;
}

function persistHubState(next: DataHubState) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore quota errors
  }
}

export default function DataAssetsPage() {
  const isSmallScreen = useDrawerViewport();
  const [hub, setHub] = useState<DataHubState>(() => loadInitialHubState());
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

  const updateHub = useCallback((updater: (prev: DataHubState) => DataHubState) => {
    setHub((prev) => {
      const next = updater(prev);
      persistHubState(next);
      return next;
    });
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
    (sourceId: string) => {
      updateHub((prev) => ({
        ...prev,
        databases: prev.databases.map((src) =>
          src.id === sourceId
            ? {
                ...src,
                status: 'online',
                lastError: undefined,
                lastSyncAt: '刚刚',
                lastSyncDurationSec: 0.9,
              }
            : src,
        ),
      }));
    },
    [updateHub],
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
      updateHub((prev) => ({
        ...prev,
        knowledgeBases: prev.knowledgeBases.map((kb) => (kb.id === kbId ? updater(kb) : kb)),
      }));
    },
    [updateHub],
  );

  const handleDeleteKb = useCallback(
    (kbId: string) => {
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
    [updateHub, selectedKbId],
  );

  const handleUpdateSource = useCallback(
    (sourceId: string, updater: (src: DatabaseSource) => DatabaseSource) => {
      updateHub((prev) => ({
        ...prev,
        databases: prev.databases.map((src) => (src.id === sourceId ? updater(src) : src)),
      }));
    },
    [updateHub],
  );

  const handleDeleteSource = useCallback(
    (sourceId: string) => {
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
      updateHub((prev) => ({
        ...prev,
        databases: prev.databases.map((src) => ({
          ...src,
          tables: src.tables.map((t) => (t.id === tableId ? updater(t) : t)),
        })),
      }));
    },
    [updateHub],
  );

  const handleDeleteTable = useCallback(
    (tableId: string) => {
      setDrawerTarget((curr) => (curr?.kind === 'table' && curr.id === tableId ? null : curr));
      updateHub((prev) => {
        const nextDatabases = prev.databases.map((src) => ({
          ...src,
          tables: src.tables.filter((t) => t.id !== tableId),
        }));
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
