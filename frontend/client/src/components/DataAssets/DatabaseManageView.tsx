import { memo, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  Code2,
  Database,
  KeyRound,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  Shield,
  ShieldCheck,
  Sparkles,
  Table2,
  Trash2,
  Wifi,
  WifiOff,
} from 'lucide-react';
import type { DatabaseSource, DataTableAsset, MaskRule, SyncMode } from './types';
import { AVAILABLE_PROJECTS, AVAILABLE_SUBAGENTS, applyMask } from './data';
import { DarkCheckbox, DarkSelect, InlineEditableText } from './Controls';
import { vectorApi, type VectorSQLQueryResult } from '~/services/vectorApi';
import { cn } from '~/utils';

export type DbSubTab = 'schema' | 'sync' | 'sql' | 'permissions';
type DbWorkspaceTab = 'tables' | 'sql' | 'settings';

interface DatabaseManageViewProps {
  databases: DatabaseSource[];
  selectedTableId: string;
  initialSubTab?: DbSubTab;
  onSelectTable: (tableId: string) => void;
  onUpdateSource: (sourceId: string, updater: (src: DatabaseSource) => DatabaseSource) => void;
  onDeleteSource: (sourceId: string) => void;
  onUpdateTable: (tableId: string, updater: (tbl: DataTableAsset) => DataTableAsset) => void;
  onDeleteTable: (tableId: string) => void;
  onOpenCreateDb: () => void;
}

const MASK_OPTIONS: Array<{ value: MaskRule; label: string }> = [
  { value: 'none', label: '明文' },
  { value: 'phone', label: '手机掩码' },
  { value: 'id_card', label: '证件掩码' },
  { value: 'amount', label: '金额脱敏' },
  { value: 'email', label: '邮箱脱敏' },
];

const SYNC_MODE_LABELS: Record<SyncMode, string> = {
  realtime_ro: '实时只读直连',
  incremental_meta: '增量元数据同步',
  scheduled_full: '定时全量同步',
};

const ROLE_LEVEL_OPTIONS = [
  { value: '治理 + 明文', label: '治理 + 明文' },
  { value: '脱敏只读', label: '脱敏只读' },
  { value: '禁止访问', label: '禁止访问' },
];

function formatCompactNum(n: number): string {
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(2)}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return n.toLocaleString();
}

const DB_ROLE_PERMISSIONS_DEFAULT = [
  { role: '管理员', level: '治理 + 明文' },
  { role: '研发成员', level: '脱敏只读' },
  { role: '业务分析', level: '脱敏只读' },
  { role: '外部访客', level: '禁止访问' },
];

const DatabaseManageView = memo(function DatabaseManageView({
  databases,
  selectedTableId,
  initialSubTab = 'schema',
  onSelectTable,
  onUpdateSource,
  onDeleteSource,
  onUpdateTable,
  onDeleteTable,
  onOpenCreateDb,
}: DatabaseManageViewProps) {
  // Clean 3-level drill-down (zero lopsided empty left sidebar, zero invented KPI charts):
  // Level 1: Database Connections List (`activeSourceId === ''`)
  // Level 2: Database Workspace (`tables` | `sql` [DB-wide SQL console!] | `settings` [auth/mask/sync])
  // Level 3: Table Detail (`← 返回表列表` -> read-first Schema + dark MaskSelect + Live Masked Data)
  const [activeSourceId, setActiveSourceId] = useState<string>(() => {
    if (selectedTableId) {
      const owner = databases.find((s) => s.tables.some((t) => t.id === selectedTableId));
      if (owner) return owner.id;
    }
    return '';
  });

  const [wsTab, setWsTab] = useState<DbWorkspaceTab>(() =>
    initialSubTab === 'sql' ? 'sql' : initialSubTab === 'sync' || initialSubTab === 'permissions' ? 'settings' : 'tables',
  );
  const [sourceSearch, setSourceSearch] = useState('');
  const [tableSearch, setTableSearch] = useState('');
  const [tableFilter, setTableFilter] = useState<'all' | 'whitelist' | 'masked' | 'alert'>('all');
  const [selectedTableIds, setSelectedTableIds] = useState<string[]>([]);

  // Connection, sync & SQL console state
  const [hostDraft, setHostDraft] = useState('');
  const [syncingSourceId, setSyncingSourceId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [sqlText, setSqlText] = useState('');
  const [sqlStatus, setSqlStatus] = useState<'idle' | 'running' | 'ok' | 'blocked' | 'error'>('idle');
  const [sqlResult, setSqlResult] = useState<VectorSQLQueryResult | null>(null);
  const [sqlError, setSqlError] = useState<string | null>(null);
  const [newTplName, setNewTplName] = useState('');
  const [newTplSql, setNewTplSql] = useState('');
  const [dbRoleMatrix, setDbRoleMatrix] = useState(DB_ROLE_PERMISSIONS_DEFAULT);
  const [autoMaskPhone, setAutoMaskPhone] = useState(true);
  const [autoMaskEmail, setAutoMaskEmail] = useState(true);
  const [autoMaskIdCard, setAutoMaskIdCard] = useState(true);
  const timersRef = useRef<number[]>([]);

  useEffect(() => {
    return () => {
      timersRef.current.forEach((id) => window.clearTimeout(id));
      timersRef.current = [];
    };
  }, []);

  useEffect(() => {
    if (!selectedTableId) return;
    const owner = databases.find((s) => s.tables.some((t) => t.id === selectedTableId));
    if (owner) {
      setActiveSourceId(owner.id);
      if (initialSubTab === 'sql') setWsTab('sql');
      else if (initialSubTab === 'permissions' || initialSubTab === 'sync') setWsTab('settings');
      else setWsTab('tables');
    }
  }, [selectedTableId, initialSubTab, databases]);

  const activeSource = useMemo(
    () => (activeSourceId ? databases.find((s) => s.id === activeSourceId) ?? null : null),
    [databases, activeSourceId],
  );

  const activeTable = useMemo(() => {
    if (!selectedTableId || !activeSource) return null;
    return activeSource.tables.find((t) => t.id === selectedTableId) ?? null;
  }, [activeSource, selectedTableId]);

  useEffect(() => {
    if (activeSource) {
      setHostDraft(activeSource.host);
      setSelectedTableIds([]);
      setFeedback(null);
    }
  }, [activeSource?.id, activeSource?.host]);

  const filteredSources = useMemo(() => {
    const q = sourceSearch.trim().toLowerCase();
    if (!q) return databases;
    return databases.filter(
      (s) =>
        s.name.toLowerCase().includes(q) ||
        s.engine.toLowerCase().includes(q) ||
        s.host.toLowerCase().includes(q),
    );
  }, [databases, sourceSearch]);

  const filteredTables = useMemo(() => {
    if (!activeSource) return [];
    const q = tableSearch.trim().toLowerCase();
    return activeSource.tables.filter((t) => {
      if (tableFilter === 'whitelist' && !t.agentWhitelist) return false;
      if (tableFilter === 'masked' && !t.columns.some((c) => c.maskRule !== 'none')) return false;
      if (tableFilter === 'alert' && t.qualityStatus === 'healthy') return false;
      if (!q) return true;
      return (
        t.name.toLowerCase().includes(q) ||
        t.alias.toLowerCase().includes(q) ||
        t.domain.toLowerCase().includes(q)
      );
    });
  }, [activeSource, tableSearch, tableFilter]);

  // Hydrate real table columns from backend schema when opening a table with empty columns (DATA-03)
  useEffect(() => {
    if (!activeSource || !activeTable || activeTable.columns.length > 0) return;
    let cancelled = false;
    void vectorApi
      .getDbSchema(activeSource.id)
      .then((schema) => {
        if (cancelled || !schema?.tables) return;
        const matched = schema.tables.find(
          (t) => `${t.schema_name}.${t.table_name}` === activeTable.name || t.table_name === activeTable.name,
        );
        if (!matched || !Array.isArray(matched.columns) || matched.columns.length === 0) return;
        onUpdateTable(activeTable.id, (tbl) => ({
          ...tbl,
          columns: matched.columns.map((c) => ({
            name: c.name,
            dataType: c.data_type || 'text',
            alias: c.name,
            comment: '',
            nullRatePct: 0,
            maskRule: 'none',
          })),
        }));
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [activeSource?.id, activeTable?.id, activeTable?.columns.length, activeTable?.name, onUpdateTable]);

  const handleSyncOrReconnect = async (src: DatabaseSource, customHost?: string) => {
    setSyncingSourceId(src.id);
    setFeedback(null);
    try {
      const probe = await vectorApi.probeDbConnection(src.id);
      if (probe && probe.ok === false) {
        onUpdateSource(src.id, (s) => ({
          ...s,
          status: 'disconnected',
          lastError: probe.message || '数据库连通性探测失败',
        }));
        setFeedback(`连接失败：${probe.message || '数据库不可达'}`);
        return;
      }
      const schema = await vectorApi.getDbSchema(src.id, true).catch(() => null);
      onUpdateSource(src.id, (s) => {
        const schemaTables = schema?.tables || [];
        const updatedTables = s.tables.map((t) => {
          const hit = schemaTables.find(
            (st) => `${st.schema_name}.${st.table_name}` === t.name || st.table_name === t.name,
          );
          if (!hit || !Array.isArray(hit.columns) || hit.columns.length === 0) return t;
          const existingMap = new Map(t.columns.map((c) => [c.name, c]));
          return {
            ...t,
            columns: hit.columns.map((c) => {
              const prev = existingMap.get(c.name);
              return (
                prev || {
                  name: c.name,
                  dataType: c.data_type || 'text',
                  alias: c.name,
                  comment: '',
                  nullRatePct: 0,
                  maskRule: 'none' as MaskRule,
                }
              );
            }),
          };
        });
        return {
          ...s,
          host: customHost?.trim() || s.host,
          status: 'online',
          lastError: undefined,
          lastSyncAt: '刚刚',
          lastSyncDurationSec: Number(((probe?.latency_ms || 0) / 1000).toFixed(2)),
          tables: updatedTables,
        };
      });
      setFeedback(`${src.name} 已连通并完成表结构同步`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : '数据库连通性探测失败';
      onUpdateSource(src.id, (s) => ({
        ...s,
        status: 'disconnected',
        lastError: msg,
      }));
      setFeedback(`同步失败：${msg}`);
    } finally {
      setSyncingSourceId(null);
    }
  };

  const applyBatchAutoMask = (tableIds: string[]) => {
    if (!activeSource) return;
    onUpdateSource(activeSource.id, (src) => ({
      ...src,
      tables: src.tables.map((t) => {
        if (!tableIds.includes(t.id)) return t;
        return {
          ...t,
          columns: t.columns.map((c) => {
            const n = c.name.toLowerCase();
            if (autoMaskPhone && (n.includes('phone') || n.includes('mobile'))) {
              return { ...c, maskRule: 'phone' };
            }
            if (autoMaskEmail && n.includes('email')) {
              return { ...c, maskRule: 'email' };
            }
            if (autoMaskIdCard && (n.includes('id_card') || n.includes('identity'))) {
              return { ...c, maskRule: 'id_card' };
            }
            return c;
          }),
        };
      }),
    }));
    setFeedback(`已对 ${tableIds.length} 张表应用敏感字段掩码`);
    setSelectedTableIds([]);
  };

  const applyBatchWhitelist = (tableIds: string[], allow: boolean) => {
    if (!activeSource) return;
    onUpdateSource(activeSource.id, (src) => ({
      ...src,
      tables: src.tables.map((t) =>
        tableIds.includes(t.id) ? { ...t, agentWhitelist: allow } : t,
      ),
    }));
    setFeedback(allow ? `已授权 ${tableIds.length} 张表` : `已屏蔽 ${tableIds.length} 张表`);
    setSelectedTableIds([]);
  };

  // =========================================================================
  // LEVEL 1: CLEAN DATABASE CONNECTIONS LIST (Bytebase / Metabase pattern)
  // =========================================================================
  if (!activeSource) {
    const onlineCount = databases.filter((s) => s.status === 'online').length;
    const totalTables = databases.reduce((s, d) => s + d.tables.length, 0);

    return (
      <div data-testid="db-connections-wall" className="space-y-5">
        {/* Top Action & Real Connection Summary Bar */}
        <div className="border-border-light bg-surface-secondary/55 flex flex-wrap items-center justify-between gap-4 rounded-2xl border px-5 py-4">
          <div className="flex flex-wrap items-center gap-8">
            <div>
              <div className="text-text-tertiary text-xs">数据源</div>
              <div className="text-text-primary mt-0.5 font-mono text-2xl font-semibold tabular-nums">
                {databases.length}
              </div>
            </div>
            <div>
              <div className="text-text-tertiary text-xs">在线连接</div>
              <div className="mt-0.5 font-mono text-2xl font-semibold text-emerald-400 tabular-nums">
                {onlineCount}/{databases.length}
              </div>
            </div>
            <div>
              <div className="text-text-tertiary text-xs">纳管业务表</div>
              <div className="text-text-primary mt-0.5 font-mono text-2xl font-semibold tabular-nums">
                {totalTables}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div className="border-border-light bg-surface-primary/60 flex h-9 items-center gap-1.5 rounded-xl border px-3">
              <Search className="text-text-tertiary h-3.5 w-3.5" />
              <input
                type="text"
                data-testid="db-source-search"
                value={sourceSearch}
                onChange={(e) => setSourceSearch(e.target.value)}
                placeholder="搜索数据源 / 引擎"
                className="text-text-primary placeholder:text-text-tertiary w-44 bg-transparent text-xs focus:outline-none"
              />
            </div>
            <button
              type="button"
              data-testid="db-create-btn"
              onClick={onOpenCreateDb}
              className="bg-text-primary text-surface-canvas inline-flex h-9 items-center gap-1.5 rounded-xl px-4 text-xs font-medium transition-opacity hover:opacity-90"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>接入数据源</span>
            </button>
          </div>
        </div>

        {/* Clean Database Connection Table (Distinct from KB card grid — native to DB tools!) */}
        <div className="border-border-light bg-surface-secondary/55 rounded-2xl border p-5">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-border-light text-text-tertiary border-b">
                  <th className="py-2.5 pr-4 font-medium">数据源名称</th>
                  <th className="px-3 py-2.5 font-medium whitespace-nowrap">引擎</th>
                  <th className="px-3 py-2.5 font-medium">连接地址</th>
                  <th className="px-3 py-2.5 font-medium whitespace-nowrap">业务表</th>
                  <th className="px-3 py-2.5 font-medium whitespace-nowrap">状态</th>
                  <th className="py-2.5 pl-3 text-right font-medium whitespace-nowrap">操作</th>
                </tr>
              </thead>
              <tbody className="divide-border-light/40 divide-y">
                {filteredSources.map((src) => (
                  <tr
                    key={src.id}
                    data-testid={`db-source-item-${src.id}`}
                    onClick={() => {
                      setActiveSourceId(src.id);
                      onSelectTable('');
                      setWsTab('tables');
                    }}
                    className="hover:bg-surface-hover/40 cursor-pointer transition-colors"
                  >
                    <td className="py-4 pr-4">
                      <div className="flex items-center gap-2.5">
                        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[#60A5FA]/12 text-[#60A5FA]">
                          <Database className="h-4 w-4" />
                        </span>
                        <span className="text-text-primary font-semibold">{src.name}</span>
                      </div>
                    </td>
                    <td className="px-3 py-4 whitespace-nowrap">
                      <span className="bg-surface-tertiary text-text-secondary rounded px-2 py-0.5 font-mono text-[11px]">
                        {src.engine}
                      </span>
                    </td>
                    <td className="text-text-secondary px-3 py-4 font-mono">{src.host}</td>
                    <td className="text-text-primary px-3 py-4 font-mono whitespace-nowrap tabular-nums">
                      {src.tables.length} 张
                    </td>
                    <td className="px-3 py-4 whitespace-nowrap">
                      {syncingSourceId === src.id ? (
                        <span className="inline-flex items-center gap-1.5 text-sky-400">
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          连接中
                        </span>
                      ) : src.status === 'online' ? (
                        <span className="inline-flex items-center gap-1.5 text-emerald-400">
                          <Wifi className="h-3.5 w-3.5" />
                          在线
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1.5 text-rose-400">
                          <WifiOff className="h-3.5 w-3.5" />
                          断开
                        </span>
                      )}
                    </td>
                    <td
                      className="py-4 pl-3 text-right whitespace-nowrap"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="inline-flex items-center gap-2">
                        {src.status === 'disconnected' ? (
                          <button
                            type="button"
                            onClick={() => handleSyncOrReconnect(src)}
                            className="rounded-md bg-rose-500/15 px-2.5 py-1 text-xs font-medium text-rose-300 hover:bg-rose-500/25"
                          >
                            重连
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => {
                              setActiveSourceId(src.id);
                              onSelectTable('');
                              setWsTab('sql');
                            }}
                            className="text-text-secondary hover:text-text-primary px-2 py-1 text-xs font-medium"
                          >
                            SQL 查询
                          </button>
                        )}
                        <button
                          type="button"
                          data-testid={`open-db-${src.id}`}
                          onClick={() => {
                            setActiveSourceId(src.id);
                            onSelectTable('');
                            setWsTab('tables');
                          }}
                          className="inline-flex items-center gap-1 rounded-md bg-[#60A5FA]/15 px-2.5 py-1 text-xs font-medium text-[#60A5FA] hover:bg-[#60A5FA]/25"
                        >
                          <span>管理表</span>
                          <ArrowRight className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          title="删除数据源"
                          data-testid={`delete-source-${src.id}`}
                          onClick={() => onDeleteSource(src.id)}
                          className="text-text-tertiary hover:text-rose-400 rounded p-1"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    );
  }

  // SQL Console defaults for activeSource
  const allSourceTemplates = activeSource.tables.flatMap((t) =>
    t.sqlTemplates.map((tpl) => ({ ...tpl, tableId: t.id, tableName: t.name })),
  );
  const previewTargetTable = activeTable ?? activeSource.tables[0];
  const effectiveSql =
    sqlText.trim() ||
    allSourceTemplates[0]?.sql ||
    `SELECT * FROM ${previewTargetTable?.name ?? 'table'} LIMIT 20;`;

  const handleRunSql = async () => {
    const upper = effectiveSql.trim().toUpperCase();
    if (/\b(DROP|DELETE|UPDATE|INSERT|ALTER|TRUNCATE)\b/.test(upper)) {
      setSqlStatus('blocked');
      setSqlError('已拦截非只读写操作');
      setSqlResult(null);
      return;
    }
    setSqlStatus('running');
    setSqlError(null);
    try {
      const res = await vectorApi.runDbQuery(activeSource.id, effectiveSql.trim());
      setSqlResult(res);
      setSqlStatus('ok');
    } catch (err) {
      setSqlResult(null);
      setSqlError(err instanceof Error ? err.message : '只读 SQL 执行失败');
      setSqlStatus('error');
    }
  };

  // =========================================================================
  // LEVEL 2 & 3: FULL-WIDTH DATABASE WORKSPACE (Tables / DB-Wide SQL / Auth)
  // =========================================================================
  return (
    <div data-testid="db-management-view" className="space-y-4">
      {/* Unified Database Header + Clean 3 Tabs */}
      <div className="border-border-light bg-surface-secondary/55 rounded-2xl border">
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              data-testid="db-back-list"
              onClick={() => {
                setActiveSourceId('');
                onSelectTable('');
              }}
              className="text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex h-7 items-center gap-1 rounded-lg px-2 text-xs font-medium"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              <span>数据源列表</span>
            </button>
            <span className="bg-border-light h-4 w-px" />
            <h2 className="text-text-primary text-sm font-semibold">{activeSource.name}</h2>
            <span className="bg-surface-tertiary text-text-secondary rounded px-2 py-0.5 font-mono text-xs">
              {activeSource.engine}
            </span>
            {activeSource.readOnlyVerified && (
              <span className="inline-flex items-center gap-1 text-xs text-emerald-400">
                <ShieldCheck className="h-3.5 w-3.5" />
                只读安全
              </span>
            )}
          </div>

          <button
            type="button"
            data-testid="db-sync-schema-btn"
            onClick={() => handleSyncOrReconnect(activeSource)}
            className="border-border-light bg-surface-primary/60 text-text-primary hover:bg-surface-hover inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium"
          >
            <RefreshCw
              className={cn('h-3.5 w-3.5', syncingSourceId === activeSource.id && 'animate-spin')}
            />
            <span>同步表结构</span>
          </button>
        </div>

        <div className="border-border-light/60 flex flex-wrap items-center gap-1 border-t px-4 py-1.5">
          {(
            [
              { id: 'tables', label: `数据表 (${activeSource.tables.length})`, icon: Table2 },
              { id: 'sql', label: 'SQL 查询台', icon: Code2 },
              { id: 'settings', label: '授权与连接设置', icon: Settings2 },
            ] as const
          ).map((t) => {
            const Icon = t.icon;
            return (
              <button
                key={t.id}
                type="button"
                data-testid={`db-ws-tab-${t.id}`}
                onClick={() => {
                  setWsTab(t.id);
                  if (t.id !== 'tables') onSelectTable('');
                }}
                className={cn(
                  'inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-medium transition-colors',
                  wsTab === t.id
                    ? 'bg-[#60A5FA]/15 text-[#60A5FA]'
                    : 'text-text-secondary hover:bg-surface-hover',
                )}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{t.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Inline Feedback or Disconnect Recovery */}
      {feedback && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-2 text-xs text-emerald-300">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}

      {activeSource.status === 'disconnected' && (
        <div
          data-testid="db-disconnect-recovery"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-500/35 bg-rose-500/[0.06] px-4 py-3 text-xs"
        >
          <div className="flex items-center gap-2 text-rose-300">
            <WifiOff className="h-4 w-4 shrink-0" />
            <span className="font-medium">连接断开</span>
            <span className="font-mono text-rose-200/80">
              {activeSource.lastError ?? activeSource.host}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <input
              type="text"
              value={hostDraft}
              onChange={(e) => setHostDraft(e.target.value)}
              className="border-border-light bg-surface-primary text-text-primary h-7 w-56 rounded-lg border px-2 font-mono text-xs focus:outline-none"
            />
            <button
              type="button"
              data-testid="db-reconnect-active-btn"
              onClick={() => handleSyncOrReconnect(activeSource, hostDraft)}
              className="inline-flex h-7 items-center gap-1 rounded-lg bg-[#60A5FA] px-3 text-xs font-semibold text-zinc-950"
            >
              <RefreshCw className="h-3 w-3" />
              <span>重新连接</span>
            </button>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 1: TABLES MANAGER OR SINGLE-TABLE SCHEMA & MASKED PREVIEW     */}
      {/* ================================================================= */}
      {wsTab === 'tables' &&
        (activeTable ? (
          <div data-testid="db-table-detail" className="space-y-4">
            {/* Table Detail Breadcrumb + Read-First Schema Table */}
            <div className="border-border-light bg-surface-secondary/55 rounded-2xl border p-5">
              <div className="border-border-light mb-4 flex flex-wrap items-center justify-between gap-3 border-b pb-3.5">
                <div className="flex flex-wrap items-center gap-2.5">
                  <button
                    type="button"
                    data-testid="back-to-table-list"
                    onClick={() => onSelectTable('')}
                    className="text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex h-7 items-center gap-1 rounded-lg px-2 text-xs font-medium"
                  >
                    <ArrowLeft className="h-3.5 w-3.5" />
                    <span>返回表列表</span>
                  </button>
                  <span className="bg-border-light h-4 w-px" />
                  <span className="text-text-primary font-mono text-sm font-semibold">
                    {activeTable.name}
                  </span>
                  <span className="text-text-secondary text-xs">{activeTable.alias}</span>
                  <span className="text-text-tertiary font-mono text-xs tabular-nums">
                    {formatCompactNum(activeTable.rowCount)}
                  </span>
                </div>

                <div className="flex items-center gap-3 text-xs">
                  <label className="inline-flex cursor-pointer items-center gap-2">
                    <DarkCheckbox
                      accent="blue"
                      testId="table-whitelist-toggle"
                      checked={activeTable.agentWhitelist}
                      onChange={(checked) =>
                        onUpdateTable(activeTable.id, (t) => ({ ...t, agentWhitelist: checked }))
                      }
                    />
                    <span className="text-text-primary">允许 Agent 查询</span>
                  </label>
                  <button
                    type="button"
                    onClick={() => {
                      setSqlText(
                        activeTable.sqlTemplates[0]?.sql ??
                          `SELECT * FROM ${activeTable.name} LIMIT 20;`,
                      );
                      setWsTab('sql');
                    }}
                    className="border-border-light bg-surface-primary/60 text-text-primary hover:bg-surface-hover inline-flex h-7 items-center gap-1 rounded-lg border px-2.5 text-xs font-medium"
                  >
                    <Code2 className="h-3.5 w-3.5 text-[#60A5FA]" />
                    <span>查此表</span>
                  </button>
                </div>
              </div>

              {activeTable.qualityAlerts.length > 0 && (
                <div className="mb-4 flex items-center gap-2 rounded-xl border border-amber-500/35 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-200">
                  <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
                  <span>{activeTable.qualityAlerts.join(' · ')}</span>
                </div>
              )}

              {/* Read-First Enterprise Schema Grid (Clean plain text; click to edit; dark-native MaskSelect!) */}
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-border-light text-text-tertiary border-b">
                      <th className="py-2.5 pr-4 font-medium whitespace-nowrap">字段 / 类型</th>
                      <th className="px-3 py-2.5 font-medium whitespace-nowrap">业务别名</th>
                      <th className="px-3 py-2.5 font-medium whitespace-nowrap">枚举说明</th>
                      <th className="px-3 py-2.5 font-medium whitespace-nowrap">空值率</th>
                      <th className="py-2.5 pl-3 text-right font-medium whitespace-nowrap">
                        脱敏规则
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-border-light/40 divide-y">
                    {activeTable.columns.map((col) => (
                      <tr key={col.name} className="hover:bg-surface-hover/35 transition-colors">
                        <td className="py-3 pr-4 whitespace-nowrap">
                          <div className="flex items-center gap-1.5">
                            <span className="text-text-primary font-mono font-medium">
                              {col.name}
                            </span>
                            {col.isPrimaryKey && (
                              <span className="inline-flex items-center gap-0.5 rounded bg-amber-500/15 px-1 text-[10px] text-amber-400">
                                <KeyRound className="h-2.5 w-2.5" />
                                PK
                              </span>
                            )}
                            <span className="text-text-tertiary font-mono text-[11px]">
                              {col.dataType}
                            </span>
                          </div>
                        </td>
                        <td className="px-3 py-2.5">
                          <InlineEditableText
                            value={col.alias}
                            placeholder="补充别名"
                            onSave={(val) =>
                              onUpdateTable(activeTable.id, (t) => ({
                                ...t,
                                columns: t.columns.map((c) =>
                                  c.name === col.name ? { ...c, alias: val } : c,
                                ),
                              }))
                            }
                          />
                        </td>
                        <td className="px-3 py-2.5">
                          <InlineEditableText
                            value={col.enumDict ?? ''}
                            placeholder="—"
                            mono
                            onSave={(val) =>
                              onUpdateTable(activeTable.id, (t) => ({
                                ...t,
                                columns: t.columns.map((c) =>
                                  c.name === col.name ? { ...c, enumDict: val } : c,
                                ),
                              }))
                            }
                          />
                        </td>
                        <td className="px-3 py-3 whitespace-nowrap">
                          <span
                            className={cn(
                              'font-mono font-medium tabular-nums',
                              col.nullRatePct >= 10 ? 'text-rose-400' : 'text-emerald-400',
                            )}
                          >
                            {col.nullRatePct}%
                          </span>
                        </td>
                        <td className="py-2.5 pl-3 text-right whitespace-nowrap">
                          <DarkSelect
                            value={col.maskRule}
                            testId={`mask-select-${col.name}`}
                            options={MASK_OPTIONS}
                            onChange={(val) =>
                              onUpdateTable(activeTable.id, (t) => ({
                                ...t,
                                columns: t.columns.map((c) =>
                                  c.name === col.name ? { ...c, maskRule: val as MaskRule } : c,
                                ),
                              }))
                            }
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Live Masked Business Data Preview */}
            <div className="border-border-light bg-surface-secondary/55 rounded-2xl border p-5">
              <div className="mb-3 flex items-center justify-between">
                <span className="text-text-primary text-xs font-semibold">业务数据预览（脱敏生效）</span>
                <span className="text-text-tertiary font-mono text-[11px]">
                  前 {activeTable.sampleRows.length} 行
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left font-mono text-xs">
                  <thead>
                    <tr className="border-border-light text-text-tertiary border-b">
                      {activeTable.columns.map((c) => (
                        <th key={c.name} className="px-3 py-2 font-medium whitespace-nowrap">
                          {c.name}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-border-light/40 divide-y">
                    {activeTable.sampleRows.map((row, rIdx) => (
                      <tr key={rIdx} className="hover:bg-surface-hover/30">
                        {activeTable.columns.map((c) => (
                          <td
                            key={c.name}
                            className="text-text-secondary px-3 py-2.5 whitespace-nowrap"
                          >
                            {applyMask(row[c.name] ?? '-', c.maskRule)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        ) : (
          <div
            data-testid="db-table-manager"
            className="border-border-light bg-surface-secondary/55 rounded-2xl border p-5"
          >
            {/* Filter + Batch Governance Bar + Search */}
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                {(
                  [
                    { id: 'all', label: `全部 (${activeSource.tables.length})` },
                    {
                      id: 'whitelist',
                      label: `已授权 (${activeSource.tables.filter((t) => t.agentWhitelist).length})`,
                    },
                    {
                      id: 'masked',
                      label: `已脱敏 (${activeSource.tables.filter((t) => t.columns.some((c) => c.maskRule !== 'none')).length})`,
                    },
                    {
                      id: 'alert',
                      label: `告警 (${activeSource.tables.filter((t) => t.qualityStatus !== 'healthy').length})`,
                    },
                  ] as const
                ).map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    onClick={() => setTableFilter(f.id)}
                    className={cn(
                      'rounded-lg px-2.5 py-1 text-xs font-medium transition-colors',
                      tableFilter === f.id
                        ? 'bg-[#60A5FA]/15 text-[#60A5FA]'
                        : 'text-text-secondary hover:bg-surface-hover',
                    )}
                  >
                    {f.label}
                  </button>
                ))}

                {selectedTableIds.length > 0 && (
                  <div
                    data-testid="db-batch-bar"
                    className="border-border-light bg-surface-primary/80 ml-2 inline-flex items-center gap-3 rounded-lg border px-3 py-1 text-xs"
                  >
                    <span className="text-text-primary font-medium">
                      已选 {selectedTableIds.length} 张
                    </span>
                    <button
                      type="button"
                      onClick={() => applyBatchWhitelist(selectedTableIds, true)}
                      className="text-emerald-400 hover:underline"
                    >
                      批量授权
                    </button>
                    <button
                      type="button"
                      onClick={() => applyBatchAutoMask(selectedTableIds)}
                      className="text-[#60A5FA] hover:underline"
                    >
                      一键脱敏
                    </button>
                    <button
                      type="button"
                      onClick={() => applyBatchWhitelist(selectedTableIds, false)}
                      className="text-text-secondary hover:text-text-primary"
                    >
                      屏蔽
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const ids = [...selectedTableIds];
                        setSelectedTableIds([]);
                        ids.forEach((id) => onDeleteTable(id));
                      }}
                      className="text-rose-400 hover:underline"
                    >
                      移除
                    </button>
                  </div>
                )}
              </div>

              <div className="border-border-light bg-surface-primary/50 flex h-8 items-center gap-1.5 rounded-lg border px-2.5">
                <Search className="text-text-tertiary h-3.5 w-3.5" />
                <input
                  type="text"
                  data-testid="db-table-search"
                  value={tableSearch}
                  onChange={(e) => setTableSearch(e.target.value)}
                  placeholder="搜索表名 / 别名 / 业务域"
                  className="text-text-primary placeholder:text-text-tertiary w-48 bg-transparent text-xs focus:outline-none"
                />
              </div>
            </div>

            {/* Full-Width Scalable Business Tables Grid */}
            <div className="max-h-[540px] overflow-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-surface-secondary/95 sticky top-0 z-10 backdrop-blur-sm">
                  <tr className="border-border-light text-text-tertiary border-b">
                    <th className="w-10 py-2.5 pr-2">
                      <DarkCheckbox
                        accent="blue"
                        checked={
                          filteredTables.length > 0 &&
                          selectedTableIds.length === filteredTables.length
                        }
                        onChange={(checked) =>
                          setSelectedTableIds(checked ? filteredTables.map((t) => t.id) : [])
                        }
                        ariaLabel="全选表"
                      />
                    </th>
                    <th className="py-2.5 pr-4 font-medium whitespace-nowrap">表名 / 业务名</th>
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">业务域</th>
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">数据量</th>
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">脱敏</th>
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">Agent 查询</th>
                    <th className="py-2.5 pl-3 text-right font-medium whitespace-nowrap">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-border-light/40 divide-y">
                  {filteredTables.map((tbl) => {
                    const maskedCount = tbl.columns.filter((c) => c.maskRule !== 'none').length;
                    const checked = selectedTableIds.includes(tbl.id);
                    return (
                      <tr
                        key={tbl.id}
                        data-testid={`db-table-row-${tbl.id}`}
                        onClick={() => onSelectTable(tbl.id)}
                        className="hover:bg-surface-hover/40 cursor-pointer transition-colors"
                      >
                        <td className="py-3.5 pr-2" onClick={(e) => e.stopPropagation()}>
                          <DarkCheckbox
                            accent="blue"
                            checked={checked}
                            onChange={(next) =>
                              setSelectedTableIds((prev) =>
                                next ? [...prev, tbl.id] : prev.filter((id) => id !== tbl.id),
                              )
                            }
                            ariaLabel={`选择 ${tbl.name}`}
                          />
                        </td>
                        <td className="py-3.5 pr-4 whitespace-nowrap">
                          <div className="flex items-center gap-2">
                            <Table2 className="h-3.5 w-3.5 shrink-0 text-[#60A5FA]" />
                            <span className="text-text-primary font-mono font-medium">
                              {tbl.name}
                            </span>
                            <span className="text-text-secondary">{tbl.alias}</span>
                          </div>
                        </td>
                        <td className="text-text-secondary px-3 py-3.5 whitespace-nowrap">
                          {tbl.domain}
                        </td>
                        <td className="text-text-secondary px-3 py-3.5 font-mono whitespace-nowrap tabular-nums">
                          {formatCompactNum(tbl.rowCount)}
                        </td>
                        <td className="px-3 py-3.5 whitespace-nowrap">
                          {maskedCount > 0 ? (
                            <span className="rounded bg-[#60A5FA]/15 px-2 py-0.5 font-mono text-[11px] text-[#60A5FA]">
                              {maskedCount} 字段
                            </span>
                          ) : (
                            <span className="text-text-tertiary text-[11px]">明文</span>
                          )}
                        </td>
                        <td
                          className="px-3 py-3.5 whitespace-nowrap"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <button
                            type="button"
                            role="switch"
                            aria-checked={tbl.agentWhitelist}
                            onClick={() =>
                              onUpdateTable(tbl.id, (t) => ({
                                ...t,
                                agentWhitelist: !t.agentWhitelist,
                              }))
                            }
                            className={cn(
                              'relative inline-flex h-5 w-9 cursor-pointer items-center rounded-full transition-colors',
                              tbl.agentWhitelist ? 'bg-emerald-500' : 'bg-surface-tertiary',
                            )}
                          >
                            <span
                              className={cn(
                                'inline-block h-3.5 w-3.5 transform rounded-full bg-white transition-transform',
                                tbl.agentWhitelist ? 'translate-x-4.5' : 'translate-x-0.5',
                              )}
                            />
                          </button>
                        </td>
                        <td
                          className="py-3.5 pl-3 text-right whitespace-nowrap"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <div className="inline-flex items-center gap-2">
                            <button
                              type="button"
                              data-testid={`open-table-detail-${tbl.id}`}
                              onClick={() => onSelectTable(tbl.id)}
                              className="inline-flex items-center gap-1 rounded-md bg-[#60A5FA]/12 px-2.5 py-1 text-xs font-medium text-[#60A5FA] hover:bg-[#60A5FA]/20"
                            >
                              <span>字段与脱敏</span>
                              <ArrowRight className="h-3 w-3" />
                            </button>
                            <button
                              type="button"
                              title="移除表"
                              onClick={() => onDeleteTable(tbl.id)}
                              className="text-text-tertiary hover:text-rose-400 rounded p-1"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        ))}

      {/* ================================================================= */}
      {/* TAB 2: DATABASE-WIDE READ-ONLY SQL CONSOLE (Snowsight pattern)    */}
      {/* ================================================================= */}
      {wsTab === 'sql' && (
        <div
          data-testid="db-sql-sandbox"
          className="grid grid-cols-1 gap-4 xl:grid-cols-[300px_minmax(0,1fr)]"
        >
          <section className="border-border-light bg-surface-secondary/55 flex flex-col justify-between rounded-2xl border p-4">
            <div className="space-y-3">
              <h3 className="text-text-primary text-xs font-semibold">本库表与常用 SQL 模板</h3>
              <div className="flex flex-wrap gap-1.5">
                {activeSource.tables.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setSqlText(`SELECT * FROM ${t.name} LIMIT 20;`)}
                    className="border-border-light bg-surface-primary/60 text-text-secondary hover:text-text-primary rounded-lg border px-2 py-1 font-mono text-[11px]"
                  >
                    {t.name}
                  </button>
                ))}
              </div>

              <div className="divide-border-light/40 divide-y pt-1">
                {allSourceTemplates.map((tpl) => (
                  <div
                    key={tpl.id}
                    onClick={() => {
                      setSqlText(tpl.sql);
                      setSqlStatus('idle');
                    }}
                    className="hover:bg-surface-hover/40 cursor-pointer rounded-lg px-2 py-2.5 transition-colors"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-text-primary truncate text-xs font-medium">
                        {tpl.name}
                      </span>
                      <button
                        type="button"
                        title="删除模板"
                        onClick={(e) => {
                          e.stopPropagation();
                          onUpdateTable(tpl.tableId, (t) => ({
                            ...t,
                            sqlTemplates: t.sqlTemplates.filter((item) => item.id !== tpl.id),
                          }));
                        }}
                        className="text-text-tertiary hover:text-rose-400 shrink-0"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>

            <div className="border-border-light/50 mt-4 space-y-2 border-t pt-3">
              <input
                type="text"
                value={newTplName}
                onChange={(e) => setNewTplName(e.target.value)}
                placeholder="新模板名称"
                className="border-border-light bg-surface-primary text-text-primary h-8 w-full rounded-lg border px-2.5 text-xs focus:outline-none"
              />
              <textarea
                rows={2}
                value={newTplSql}
                onChange={(e) => setNewTplSql(e.target.value)}
                placeholder="SELECT ..."
                className="border-border-light bg-surface-primary text-text-primary w-full rounded-lg border p-2 font-mono text-xs focus:outline-none"
              />
              <button
                type="button"
                onClick={() => {
                  if (!newTplName.trim() || !newTplSql.trim() || !previewTargetTable) return;
                  onUpdateTable(previewTargetTable.id, (t) => ({
                    ...t,
                    sqlTemplates: [
                      ...t.sqlTemplates,
                      {
                        id: `tpl-${Date.now()}`,
                        name: newTplName.trim(),
                        description: '',
                        sql: newTplSql.trim(),
                      },
                    ],
                  }));
                  setNewTplName('');
                  setNewTplSql('');
                }}
                className="bg-text-primary text-surface-canvas h-8 w-full rounded-lg text-xs font-medium"
              >
                保存模板
              </button>
            </div>
          </section>

          <section className="border-border-light bg-surface-secondary/55 space-y-3 rounded-2xl border p-5">
            <div className="flex items-center justify-between">
              <h3 className="text-text-primary text-xs font-semibold">只读 SQL 控制台</h3>
              <button
                type="button"
                onClick={handleRunSql}
                data-testid="sql-sandbox-run-btn"
                className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#60A5FA] px-3.5 text-xs font-semibold text-zinc-950"
              >
                <Play className="h-3.5 w-3.5" />
                <span>执行查询</span>
              </button>
            </div>

            <textarea
              rows={6}
              value={effectiveSql}
              onChange={(e) => setSqlText(e.target.value)}
              className="border-border-light bg-surface-primary/70 text-text-primary w-full rounded-xl border p-3 font-mono text-xs leading-relaxed focus:outline-none"
            />

            {(sqlStatus === 'blocked' || sqlStatus === 'error') && (
              <div className="rounded-xl border border-rose-500/35 bg-rose-500/10 px-3.5 py-2 text-xs text-rose-300">
                {sqlError || '已拦截非只读写操作'}
              </div>
            )}

            {sqlStatus === 'ok' && sqlResult && (
              <div className="border-border-light bg-surface-primary/40 rounded-xl border p-3">
                <div className="mb-2 flex items-center justify-between text-xs text-emerald-400">
                  <span>✓ {sqlResult.row_count} 行（后端真实只读查询）</span>
                  <span className="font-mono">{sqlResult.duration_ms}ms</span>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-left font-mono text-xs">
                    <thead>
                      <tr className="border-border-light text-text-tertiary border-b">
                        {sqlResult.columns.map((col) => (
                          <th key={col} className="px-2.5 py-1.5 whitespace-nowrap">
                            {col}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-border-light/40 divide-y">
                      {sqlResult.rows.map((row, idx) => (
                        <tr key={idx}>
                          {sqlResult.columns.map((col, colIdx) => {
                            const val = Array.isArray(row)
                              ? row[colIdx]
                              : (row as Record<string, unknown>)[col];
                            return (
                              <td
                                key={col}
                                className="text-text-secondary px-2.5 py-2 whitespace-nowrap"
                              >
                                {val === null || val === undefined ? '-' : String(val)}
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </section>
        </div>
      )}

      {/* ================================================================= */}
      {/* TAB 3: DATABASE AUTHORIZATION, AUTO-MASKING & CONNECTION SETTINGS */}
      {/* ================================================================= */}
      {wsTab === 'settings' && (
        <div
          data-testid="db-settings-panel"
          className="grid grid-cols-1 gap-4 xl:grid-cols-2"
        >
          <section className="border-border-light bg-surface-secondary/55 space-y-5 rounded-2xl border p-5">
            <h3 className="text-text-primary text-sm font-semibold">整库授权与角色权限</h3>

            <div>
              <div className="text-text-secondary mb-2 text-xs font-medium">授权项目</div>
              <div className="flex flex-wrap gap-1.5">
                {AVAILABLE_PROJECTS.map((proj) => {
                  const allActive =
                    activeSource.tables.length > 0 &&
                    activeSource.tables.every((t) => t.authorizedProjects.includes(proj));
                  return (
                    <button
                      key={proj}
                      type="button"
                      onClick={() =>
                        onUpdateSource(activeSource.id, (src) => ({
                          ...src,
                          tables: src.tables.map((t) => ({
                            ...t,
                            authorizedProjects: allActive
                              ? t.authorizedProjects.filter((p) => p !== proj)
                              : Array.from(new Set([...t.authorizedProjects, proj])),
                          })),
                        }))
                      }
                      className={cn(
                        'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs',
                        allActive
                          ? 'border-sky-500/40 bg-sky-500/12 text-sky-300'
                          : 'border-border-light text-text-secondary hover:bg-surface-hover',
                      )}
                    >
                      {allActive && <Check className="h-3 w-3" />}
                      <span>{proj}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div>
              <div className="text-text-secondary mb-2 text-xs font-medium">授权 SubAgent</div>
              <div className="flex flex-wrap gap-1.5">
                {AVAILABLE_SUBAGENTS.map((ag) => {
                  const allActive =
                    activeSource.tables.length > 0 &&
                    activeSource.tables.every((t) => t.authorizedSubAgents.includes(ag));
                  return (
                    <button
                      key={ag}
                      type="button"
                      onClick={() =>
                        onUpdateSource(activeSource.id, (src) => ({
                          ...src,
                          tables: src.tables.map((t) => ({
                            ...t,
                            authorizedSubAgents: allActive
                              ? t.authorizedSubAgents.filter((a) => a !== ag)
                              : Array.from(new Set([...t.authorizedSubAgents, ag])),
                          })),
                        }))
                      }
                      className={cn(
                        'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs',
                        allActive
                          ? 'border-emerald-500/40 bg-emerald-500/12 text-emerald-300'
                          : 'border-border-light text-text-secondary hover:bg-surface-hover',
                      )}
                    >
                      {allActive && <Check className="h-3 w-3" />}
                      <span>{ag}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="border-border-light/50 border-t pt-4">
              <div className="text-text-secondary mb-2 text-xs font-medium">角色访问级别</div>
              <div className="divide-border-light/40 divide-y">
                {dbRoleMatrix.map((row, idx) => (
                  <div
                    key={row.role}
                    className="flex items-center justify-between py-2.5 text-xs"
                  >
                    <span className="text-text-primary font-medium">{row.role}</span>
                    <DarkSelect
                      value={row.level}
                      options={ROLE_LEVEL_OPTIONS}
                      onChange={(val) =>
                        setDbRoleMatrix((prev) =>
                          prev.map((r, i) => (i === idx ? { ...r, level: val } : r)),
                        )
                      }
                    />
                  </div>
                ))}
              </div>
            </div>
          </section>

          <section className="border-border-light bg-surface-secondary/55 space-y-5 rounded-2xl border p-5">
            <div className="space-y-3">
              <h3 className="text-text-primary text-sm font-semibold">整库敏感字段自动掩码</h3>
              <div className="space-y-2.5 text-xs">
                <label className="flex cursor-pointer items-center justify-between">
                  <span className="text-text-primary">手机号 (`phone / mobile`)</span>
                  <DarkCheckbox
                    accent="blue"
                    checked={autoMaskPhone}
                    onChange={setAutoMaskPhone}
                  />
                </label>
                <label className="flex cursor-pointer items-center justify-between">
                  <span className="text-text-primary">邮箱 (`email`)</span>
                  <DarkCheckbox
                    accent="blue"
                    checked={autoMaskEmail}
                    onChange={setAutoMaskEmail}
                  />
                </label>
                <label className="flex cursor-pointer items-center justify-between">
                  <span className="text-text-primary">证件号 (`id_card`)</span>
                  <DarkCheckbox
                    accent="blue"
                    checked={autoMaskIdCard}
                    onChange={setAutoMaskIdCard}
                  />
                </label>
              </div>
              <button
                type="button"
                onClick={() => applyBatchAutoMask(activeSource.tables.map((t) => t.id))}
                className="border-border-light bg-surface-primary/60 text-text-primary hover:bg-surface-hover inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium"
              >
                <Sparkles className="h-3.5 w-3.5 text-[#60A5FA]" />
                <span>应用到整库 ({activeSource.tables.length} 表)</span>
              </button>
            </div>

            <div className="border-border-light/50 space-y-3 border-t pt-4">
              <h3 className="text-text-primary text-sm font-semibold">连接与同步配置</h3>
              <div className="grid grid-cols-3 gap-2">
                {(Object.keys(SYNC_MODE_LABELS) as SyncMode[]).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    onClick={() =>
                      onUpdateSource(activeSource.id, (s) => ({ ...s, syncMode: mode }))
                    }
                    className={cn(
                      'rounded-xl border px-2.5 py-2 text-xs font-medium transition-colors',
                      activeSource.syncMode === mode
                        ? 'border-[#60A5FA]/50 bg-[#60A5FA]/12 text-[#60A5FA]'
                        : 'border-border-light text-text-secondary hover:bg-surface-hover',
                    )}
                  >
                    {SYNC_MODE_LABELS[mode]}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  value={hostDraft}
                  onChange={(e) => setHostDraft(e.target.value)}
                  className="border-border-light bg-surface-primary text-text-primary h-8 flex-1 rounded-lg border px-2.5 font-mono text-xs focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => handleSyncOrReconnect(activeSource, hostDraft)}
                  className="bg-text-primary text-surface-canvas h-8 rounded-lg px-3.5 text-xs font-medium"
                >
                  保存并测连
                </button>
              </div>
            </div>

            <div className="border-border-light/50 flex justify-end border-t pt-4">
              <button
                type="button"
                onClick={() => {
                  onDeleteSource(activeSource.id);
                  setActiveSourceId('');
                }}
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 text-xs font-medium text-rose-300 hover:bg-rose-500/20"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>删除数据源</span>
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
});

DatabaseManageView.displayName = 'DatabaseManageView';

export default DatabaseManageView;
