import { memo, useMemo, useState } from 'react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  AlertCircle,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  Database,
  Plug,
  Search,
  Shield,
  Table2,
  Terminal,
  Trash2,
} from 'lucide-react';
import type {
  AssetHubView,
  AssetKind,
  DataHubState,
  TimeRange,
  UnifiedCatalogRow,
} from './types';
import { buildUnifiedCatalog } from './data';
import AccessLogModal from './AccessLogModal';
import { cn } from '~/utils';

export interface AnomalyTarget {
  id: string;
  label: string;
  tag: string;
  severity: 'error' | 'warning';
  view: AssetHubView;
  targetId: string;
  docId?: string;
  mcpId?: string;
}

interface DataCockpitProps {
  state: DataHubState;
  timeRange: TimeRange;
  onNavigateView: (view: AssetHubView, targetId?: string, subTab?: string, docId?: string) => void;
  onSelectAsset: (kind: AssetKind, id: string) => void;
  onDeleteAsset: (kind: AssetKind, id: string) => void;
  onReconnectDb: (sourceId: string) => void;
  onReconnectMcp: (mcpId: string) => void;
}

function formatCompactCount(total: number): string {
  if (total >= 1_000_000_000) return `${(total / 1_000_000_000).toFixed(2)}B`;
  if (total >= 1_000_000) return `${(total / 1_000_000).toFixed(2)}M`;
  if (total >= 1_000) return `${(total / 1_000).toFixed(1)}K`;
  return total.toLocaleString();
}

function parseDocSizeMb(sizeLabel: string): number {
  const m = sizeLabel.match(/([\d.]+)\s*(MB|KB|GB)/i);
  if (!m) return 0;
  const val = Number(m[1]);
  const unit = m[2].toUpperCase();
  if (unit === 'GB') return val * 1024;
  if (unit === 'KB') return val / 1024;
  return val;
}

const DataCockpit = memo(function DataCockpit({
  state,
  timeRange,
  onNavigateView,
  onSelectAsset,
  onDeleteAsset,
  onReconnectDb,
  onReconnectMcp,
}: DataCockpitProps) {
  const [catalogFilter, setCatalogFilter] = useState<'all' | 'kb' | 'table' | 'alert'>('all');
  const [catalogSearch, setCatalogSearch] = useState('');
  const [chartMode, setChartMode] = useState<'growth' | 'quality'>('growth');
  const [connectorTab, setConnectorTab] = useState<'all' | 'db' | 'mcp'>('all');
  const [showLogModal, setShowLogModal] = useState(false);

  const catalog = useMemo(() => buildUnifiedCatalog(state), [state]);

  const metrics = useMemo(() => {
    const allDocs = state.knowledgeBases.flatMap((kb) => kb.documents);
    const docCount = allDocs.length;
    const failedDocs = allDocs.filter((d) => d.status === 'failed').length;
    const kbStorageMb = allDocs.reduce((sum, d) => sum + parseDocSizeMb(d.sizeLabel), 0);
    const kbCalls7d = state.knowledgeBases.reduce((sum, kb) => sum + kb.calls7d, 0);

    const allTables = state.databases.flatMap((s) => s.tables);
    const totalRows = allTables.some((table) => table.rowCount == null)
      ? null
      : allTables.reduce((sum, table) => sum + (table.rowCount ?? 0), 0);
    const maskedFieldCount = allTables.reduce(
      (sum, t) => sum + t.columns.filter((c) => c.maskRule !== 'none').length,
      0,
    );
    const dbCalls7d = allTables.reduce((sum, t) => sum + t.calls7d, 0);
    const dbOnline = state.databases.filter((s) => s.status === 'online').length;

    const mcpList = state.mcpConnectors ?? [];
    const mcpCalls7d = mcpList.reduce((sum, m) => sum + (m.calls7d ?? 0), 0);
    const mcpOnline = mcpList.filter((m) => m.status === 'online').length;

    const totalCalls7d = kbCalls7d + dbCalls7d + mcpCalls7d;
    const ragSharePct = totalCalls7d > 0 ? Math.round((kbCalls7d / totalCalls7d) * 100) : 0;
    const sqlSharePct = totalCalls7d > 0 ? Math.round((dbCalls7d / totalCalls7d) * 100) : 0;
    const mcpSharePct = totalCalls7d > 0 ? Math.max(0, 100 - ragSharePct - sqlSharePct) : 0;

    const currentTrend = state.trends[timeRange];
    const latestPoint = currentTrend[currentTrend.length - 1];
    const hasAssets = docCount > 0 || allTables.length > 0;
    const qualityPassPct = latestPoint?.qualityPassPct ?? (hasAssets ? 100 : 0);
    const freshnessPct = latestPoint?.freshnessPct ?? (hasAssets ? 100 : 0);
    const latestIngested = (latestPoint?.newChunks ?? 0) + (latestPoint?.syncedRowsK ?? 0);

    return {
      kbCount: state.knowledgeBases.length,
      docCount,
      failedDocs,
      kbStorageLabel: `${kbStorageMb.toFixed(1)} MB`,
      kbCalls7d,
      sourceCount: state.databases.length,
      dbOnline,
      tableCount: allTables.length,
      maskedFieldCount,
      totalRows,
      dbCalls7d,
      mcpCount: mcpList.length,
      mcpCalls7d,
      totalCalls7d,
      ragSharePct,
      sqlSharePct,
      mcpSharePct,
      onlineConnectors: dbOnline + mcpOnline,
      totalConnectors: state.databases.length + mcpList.length,
      qualityPassPct,
      freshnessPct,
      latestIngested,
    };
  }, [state, timeRange]);

  // Unified connector rows: disconnected pinned to TOP; fixed-height card scrolls smoothly
  const connectorRows = useMemo(() => {
    const dbItems = state.databases.map((src) => ({
      id: src.id,
      kind: 'db' as const,
      name: src.name,
      tag: src.engine,
      status: src.status,
      targetTableId: src.tables[0]?.id,
    }));
    const mcpItems = (state.mcpConnectors ?? []).map((mcp) => ({
      id: mcp.id,
      kind: 'mcp' as const,
      name: mcp.name,
      tag: 'MCP',
      status: mcp.status,
      targetTableId: undefined,
    }));
    const merged =
      connectorTab === 'db' ? dbItems : connectorTab === 'mcp' ? mcpItems : [...dbItems, ...mcpItems];
    return merged.sort((a, b) =>
      a.status === 'disconnected' ? -1 : b.status === 'disconnected' ? 1 : 0,
    );
  }, [state.databases, state.mcpConnectors, connectorTab]);

  const anomalies = useMemo<AnomalyTarget[]>(() => {
    const items: AnomalyTarget[] = [];
    for (const kb of state.knowledgeBases) {
      for (const doc of kb.documents) {
        if (doc.status === 'failed') {
          items.push({
            id: `anom-doc-${doc.id}`,
            label: doc.name,
            tag: '解析失败',
            severity: 'error',
            view: 'kb',
            targetId: kb.id,
            docId: doc.id,
          });
        }
      }
    }
    for (const src of state.databases) {
      if (src.status === 'disconnected') {
        items.push({
          id: `anom-src-${src.id}`,
          label: src.name,
          tag: '连接断开',
          severity: 'error',
          view: 'db',
          targetId: src.tables[0]?.id ?? '',
        });
      }
      for (const tbl of src.tables) {
        if (src.status !== 'disconnected' && tbl.qualityStatus !== 'healthy') {
          items.push({
            id: `anom-tbl-${tbl.id}`,
            label: tbl.name,
            tag: tbl.qualityStatus === 'error' ? '质量异常' : '空值告警',
            severity: tbl.qualityStatus === 'error' ? 'error' : 'warning',
            view: 'db',
            targetId: tbl.id,
          });
        }
      }
    }
    for (const mcp of state.mcpConnectors ?? []) {
      if (mcp.status === 'disconnected') {
        items.push({
          id: `anom-mcp-${mcp.id}`,
          label: mcp.name,
          tag: 'MCP 断连',
          severity: 'error',
          view: 'dashboard',
          targetId: mcp.id,
          mcpId: mcp.id,
        });
      }
    }
    return items;
  }, [state]);

  const usageMixData = useMemo(
    () => [
      { name: '知识库', value: metrics.kbCalls7d, color: '#6EEDDE' },
      { name: '数据库', value: metrics.dbCalls7d, color: '#60A5FA' },
      { name: 'MCP', value: metrics.mcpCalls7d, color: '#A78BFA' },
    ],
    [metrics.kbCalls7d, metrics.dbCalls7d, metrics.mcpCalls7d],
  );

  const filteredCatalog = useMemo(() => {
    const q = catalogSearch.trim().toLowerCase();
    return catalog.filter((row) => {
      if (catalogFilter === 'kb' && row.kind !== 'kb') return false;
      if (catalogFilter === 'table' && row.kind !== 'table') return false;
      if (catalogFilter === 'alert' && row.health === 'healthy') return false;
      if (!q) return true;
      return (
        row.name.toLowerCase().includes(q) ||
        row.domain.toLowerCase().includes(q) ||
        row.owner.toLowerCase().includes(q)
      );
    });
  }, [catalog, catalogFilter, catalogSearch]);

  const trendData = state.trends[timeRange];
  const alertCount = catalog.filter((r) => r.health !== 'healthy').length;
  const accessLogs = state.accessLogs ?? [];

  return (
    <>
      <div
        data-testid="data-cockpit-grid"
        className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[minmax(0,1fr)_316px] xl:grid-cols-[minmax(0,1fr)_344px]"
      >
        {/* ================================================================= */}
        {/* LEFT MAIN STAGE                                                   */}
        {/* ================================================================= */}
        <div className="flex min-w-0 flex-col gap-4">
          {/* TOP BAND: Compact Fixed-Height KB/DB Cards (33%) | Asset Volume & Quality Core (67%) */}
          <div className="grid grid-cols-1 gap-4 md:grid-cols-[minmax(220px,33%)_minmax(0,1fr)]">
            {/* Compact Overview Cards — Fixed h-[146px] each, 4 crisp metrics */}
            <div className="flex flex-col gap-3">
              {/* Compact Knowledge Base Card */}
              <section
                data-testid="portal-kb-card"
                onClick={() => onNavigateView('kb')}
                className="border-border-light bg-surface-secondary/55 group flex h-[146px] cursor-pointer flex-col justify-between rounded-2xl border px-4 py-3.5 transition-colors hover:border-border-medium"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <BookOpen className="text-text-secondary h-4 w-4" />
                    <h2 className="text-text-primary text-sm font-semibold">知识库</h2>
                  </div>
                  <button
                    type="button"
                    data-testid="enter-kb-btn"
                    onClick={(e) => {
                      e.stopPropagation();
                      onNavigateView('kb');
                    }}
                    className="text-text-secondary group-hover:text-text-primary inline-flex items-center gap-1 text-xs font-medium transition-colors"
                  >
                    <span>进入</span>
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-x-4 gap-y-2">
                  <div className="flex items-baseline justify-between">
                    <span className="text-text-tertiary text-xs">知识库</span>
                    <span
                      data-testid="kpi-kb-count"
                      className="text-text-primary font-mono text-base font-semibold tabular-nums"
                    >
                      {metrics.kbCount}
                    </span>
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-text-tertiary text-xs">文档</span>
                    <span className="text-text-primary font-mono text-base font-semibold tabular-nums">
                      {metrics.docCount}
                    </span>
                  </div>
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-text-tertiary shrink-0 text-xs whitespace-nowrap">占用空间</span>
                    <span className="text-text-secondary font-mono text-xs whitespace-nowrap tabular-nums">
                      {metrics.kbStorageLabel}
                    </span>
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-text-tertiary text-xs">异常文档</span>
                    <span
                      className={cn(
                        'font-mono text-xs font-medium tabular-nums',
                        metrics.failedDocs > 0 ? 'text-rose-400' : 'text-emerald-400',
                      )}
                    >
                      {metrics.failedDocs}
                    </span>
                  </div>
                </div>
              </section>

              {/* Compact Database Card */}
              <section
                data-testid="portal-db-card"
                onClick={() => onNavigateView('db')}
                className="border-border-light bg-surface-secondary/55 group flex h-[146px] cursor-pointer flex-col justify-between rounded-2xl border px-4 py-3.5 transition-colors hover:border-border-medium"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Database className="text-text-secondary h-4 w-4" />
                    <h2 className="text-text-primary text-sm font-semibold">数据库</h2>
                  </div>
                  <button
                    type="button"
                    data-testid="enter-db-btn"
                    onClick={(e) => {
                      e.stopPropagation();
                      onNavigateView('db');
                    }}
                    className="text-text-secondary group-hover:text-text-primary inline-flex items-center gap-1 text-xs font-medium transition-colors"
                  >
                    <span>进入</span>
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-x-4 gap-y-2">
                  <div className="flex items-baseline justify-between">
                    <span className="text-text-tertiary text-xs">数据源</span>
                    <span
                      data-testid="kpi-db-count"
                      className="text-text-primary font-mono text-base font-semibold tabular-nums"
                    >
                      {metrics.sourceCount}
                    </span>
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-text-tertiary text-xs">业务表</span>
                    <span className="text-text-primary font-mono text-base font-semibold tabular-nums">
                      {metrics.tableCount}
                    </span>
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-text-tertiary text-xs">脱敏字段</span>
                    <span className="text-text-secondary font-mono text-xs tabular-nums">
                      {metrics.maskedFieldCount}
                    </span>
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-text-tertiary text-xs">在线连接</span>
                    <span
                      className={cn(
                        'font-mono text-xs font-medium tabular-nums',
                        metrics.dbOnline === metrics.sourceCount
                          ? 'text-emerald-400'
                          : 'text-amber-400',
                      )}
                    >
                      {metrics.dbOnline}/{metrics.sourceCount}
                    </span>
                  </div>
                </div>
              </section>
            </div>

            {/* Center Core: Pure Data Volume + Quality/Freshness (ZERO overlap with bottom-right Usage Mix!) */}
            <div className="flex h-[304px] min-w-0 flex-col justify-between gap-3">
              {/* Unboxed Focal Strip (Clean, unified K/M notation) */}
              <div className="flex h-[96px] flex-col items-center justify-center px-2 text-center">
                <div className="text-text-tertiary mb-1 text-xs">数据总规模</div>
                <div
                  data-testid="cockpit-asset-scale"
                  className="text-text-primary font-mono text-4xl font-bold tracking-tight tabular-nums"
                >
                  {metrics.totalRows == null ? '未统计' : formatCompactCount(metrics.totalRows)}
                </div>
                <div className="text-text-secondary mt-2 flex flex-wrap items-center justify-center gap-x-5 gap-y-1 text-xs">
                  <span>
                    清洗通过{' '}
                    <strong className="text-text-primary font-mono tabular-nums">
                      {metrics.qualityPassPct}%
                    </strong>
                  </span>
                  <span>
                    更新达标{' '}
                    <strong className="text-text-primary font-mono tabular-nums">
                      {metrics.freshnessPct}%
                    </strong>
                  </span>
                  <span>
                    近期入库{' '}
                    <strong className="text-text-primary font-mono tabular-nums">
                      +{formatCompactCount(metrics.latestIngested)}
                    </strong>
                  </span>
                </div>
              </div>

              {/* Fixed-Height Chart Panel: Growth vs Cleaning & Quality */}
              <section className="border-border-light bg-surface-secondary/55 flex h-[196px] flex-col rounded-2xl border p-3.5">
                <div className="mb-1.5 flex shrink-0 items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-3.5">
                    {chartMode === 'growth' ? (
                      <>
                        <span className="text-text-secondary inline-flex items-center gap-1.5">
                          <span className="h-2 w-2 rounded-full bg-[#6EEDDE]" />
                          新增切片
                        </span>
                        <span className="text-text-secondary inline-flex items-center gap-1.5">
                          <span className="h-2 w-2 rounded-full bg-[#60A5FA]" />
                          新增记录 (K)
                        </span>
                      </>
                    ) : (
                      <>
                        <span className="text-text-secondary inline-flex items-center gap-1.5">
                          <span className="h-2 w-2 rounded-full bg-emerald-400" />
                          清洗通过 (%)
                        </span>
                        <span className="text-text-secondary inline-flex items-center gap-1.5">
                          <span className="h-2 w-2 rounded-full bg-[#60A5FA]" />
                          更新达标 (%)
                        </span>
                      </>
                    )}
                  </div>

                  <div className="border-border-light bg-surface-primary/60 inline-flex rounded-lg border p-0.5 text-[11px]">
                    <button
                      type="button"
                      data-testid="chart-mode-growth"
                      onClick={() => setChartMode('growth')}
                      className={cn(
                        'rounded-md px-2 py-0.5 font-medium transition-colors',
                        chartMode === 'growth'
                          ? 'bg-surface-hover text-text-primary'
                          : 'text-text-tertiary hover:text-text-secondary',
                      )}
                    >
                      入库增长
                    </button>
                    <button
                      type="button"
                      data-testid="chart-mode-quality"
                      onClick={() => setChartMode('quality')}
                      className={cn(
                        'rounded-md px-2 py-0.5 font-medium transition-colors',
                        chartMode === 'quality'
                          ? 'bg-surface-hover text-text-primary'
                          : 'text-text-tertiary hover:text-text-secondary',
                      )}
                    >
                      清洗与质量
                    </button>
                  </div>
                </div>

                <div className="min-h-0 flex-1 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={trendData} margin={{ top: 6, right: 8, left: -20, bottom: 4 }}>
                      <defs>
                        <linearGradient id="cockpitCyanGrad" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="5%" stopColor="#6EEDDE" stopOpacity={0.26} />
                          <stop offset="95%" stopColor="#6EEDDE" stopOpacity={0.0} />
                        </linearGradient>
                        <linearGradient id="cockpitBlueGrad" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="5%" stopColor="#60A5FA" stopOpacity={0.22} />
                          <stop offset="95%" stopColor="#60A5FA" stopOpacity={0.0} />
                        </linearGradient>
                        <linearGradient id="cockpitEmeraldGrad" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="5%" stopColor="#34D399" stopOpacity={0.26} />
                          <stop offset="95%" stopColor="#34D399" stopOpacity={0.0} />
                        </linearGradient>
                      </defs>
                      <CartesianGrid
                        strokeDasharray="3 3"
                        stroke="rgba(148,163,184,0.10)"
                        vertical={false}
                      />
                      <XAxis
                        dataKey="label"
                        tick={{ fill: '#94A3B8', fontSize: 11 }}
                        axisLine={false}
                        tickLine={false}
                      />
                      <YAxis
                        domain={chartMode === 'quality' ? [75, 100] : ['auto', 'auto']}
                        tick={{ fill: '#94A3B8', fontSize: 11 }}
                        axisLine={false}
                        tickLine={false}
                      />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: 'rgb(var(--surface-popover))',
                          borderColor: 'rgba(148,163,184,0.2)',
                          borderRadius: '0.75rem',
                          fontSize: '12px',
                          color: 'rgb(var(--text-primary))',
                        }}
                      />
                      {chartMode === 'growth' ? (
                        <>
                          <Area
                            type="monotone"
                            dataKey="newChunks"
                            name="新增切片"
                            stroke="#6EEDDE"
                            strokeWidth={2}
                            fill="url(#cockpitCyanGrad)"
                          />
                          <Area
                            type="monotone"
                            dataKey="syncedRowsK"
                            name="新增记录 (K)"
                            stroke="#60A5FA"
                            strokeWidth={2}
                            fill="url(#cockpitBlueGrad)"
                          />
                        </>
                      ) : (
                        <>
                          <Area
                            type="monotone"
                            dataKey="qualityPassPct"
                            name="清洗通过 (%)"
                            stroke="#34D399"
                            strokeWidth={2}
                            fill="url(#cockpitEmeraldGrad)"
                          />
                          <Area
                            type="monotone"
                            dataKey="freshnessPct"
                            name="更新达标 (%)"
                            stroke="#60A5FA"
                            strokeWidth={2}
                            fill="url(#cockpitBlueGrad)"
                          />
                        </>
                      )}
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              </section>
            </div>
          </div>

          {/* BOTTOM BAND: Fixed-Height Asset Governance Catalog (Never resizes on filter!) */}
          <section
            data-testid="asset-catalog-card"
            className="border-border-light bg-surface-secondary/55 flex h-[364px] min-w-0 flex-col overflow-hidden rounded-2xl border p-4"
          >
            <div className="mb-3 flex shrink-0 flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1">
                {(
                  [
                    { id: 'all', label: `全部 (${catalog.length})` },
                    { id: 'kb', label: '知识库' },
                    { id: 'table', label: '数据表' },
                    { id: 'alert', label: `异常 (${alertCount})` },
                  ] as const
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    data-testid={`catalog-filter-${tab.id}`}
                    onClick={() => setCatalogFilter(tab.id)}
                    className={cn(
                      'rounded-lg px-2.5 py-1 text-xs font-medium transition-colors',
                      catalogFilter === tab.id
                        ? 'bg-surface-hover text-text-primary'
                        : 'text-text-secondary hover:bg-surface-hover/50',
                    )}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              <div className="border-border-light bg-surface-primary/50 flex h-8 items-center gap-1.5 rounded-lg border px-2.5">
                <Search className="text-text-tertiary h-3.5 w-3.5" />
                <input
                  type="text"
                  value={catalogSearch}
                  onChange={(e) => setCatalogSearch(e.target.value)}
                  data-testid="catalog-search-input"
                  placeholder="搜索资产"
                  className="text-text-primary placeholder:text-text-tertiary w-44 bg-transparent text-xs focus:outline-none"
                />
              </div>
            </div>

            <div className="min-h-0 flex-1 overflow-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-surface-secondary/95 sticky top-0 z-10 backdrop-blur-sm">
                  <tr className="border-border-light/70 text-text-tertiary border-b">
                    <th className="py-2 pr-3 font-medium whitespace-nowrap">类型</th>
                    <th className="px-3 py-2 font-medium whitespace-nowrap">资产名称</th>
                    <th className="px-3 py-2 font-medium whitespace-nowrap">业务域</th>
                    <th className="px-3 py-2 font-medium whitespace-nowrap">规模</th>
                    <th className="px-3 py-2 font-medium whitespace-nowrap">更新</th>
                    <th className="px-3 py-2 font-medium whitespace-nowrap">状态</th>
                    <th className="py-2 pl-3 text-right font-medium whitespace-nowrap">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-border-light/40 divide-y">
                  {filteredCatalog.map((row: UnifiedCatalogRow) => (
                    <tr
                      key={`${row.kind}-${row.id}`}
                      data-testid={`catalog-row-${row.id}`}
                      onClick={() => onSelectAsset(row.kind, row.id)}
                      className="hover:bg-surface-hover/50 cursor-pointer transition-colors"
                    >
                      <td className="text-text-secondary py-2.5 pr-3 whitespace-nowrap">
                        <span className="inline-flex items-center gap-1.5">
                          {row.kind === 'kb' ? (
                            <BookOpen className="text-text-tertiary h-3.5 w-3.5" />
                          ) : (
                            <Table2 className="text-text-tertiary h-3.5 w-3.5" />
                          )}
                          <span>{row.kind === 'kb' ? '知识库' : '数据表'}</span>
                        </span>
                      </td>
                      <td className="px-3 py-2.5">
                        <span className="text-text-primary block max-w-[18rem] truncate font-medium">
                          {row.name}
                        </span>
                      </td>
                      <td className="text-text-secondary px-3 py-2.5 whitespace-nowrap">
                        {row.domain}
                      </td>
                      <td className="text-text-secondary px-3 py-2.5 font-mono whitespace-nowrap tabular-nums">
                        {row.scaleLabel}
                      </td>
                      <td className="text-text-tertiary px-3 py-2.5 font-mono whitespace-nowrap tabular-nums">
                        {row.updatedAt}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <span
                          className={cn(
                            'inline-flex items-center gap-1.5 text-xs',
                            row.health === 'healthy' && 'text-emerald-400',
                            row.health === 'warning' && 'text-amber-400',
                            row.health === 'error' && 'text-rose-400',
                          )}
                        >
                          <span
                            className={cn(
                              'h-1.5 w-1.5 rounded-full',
                              row.health === 'healthy' && 'bg-emerald-400',
                              row.health === 'warning' && 'bg-amber-400',
                              row.health === 'error' && 'bg-rose-400',
                            )}
                          />
                          {row.health === 'healthy'
                            ? '正常'
                            : row.health === 'warning'
                              ? '告警'
                              : '异常'}
                        </span>
                      </td>
                      <td className="py-2.5 pl-3 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            title="进入管理"
                            onClick={(e) => {
                              e.stopPropagation();
                              onNavigateView(row.kind === 'kb' ? 'kb' : 'db', row.id);
                            }}
                            className="text-text-secondary hover:bg-surface-hover hover:text-text-primary rounded p-1 transition-colors"
                          >
                            <ArrowRight className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            title="权限与详情"
                            onClick={(e) => {
                              e.stopPropagation();
                              onSelectAsset(row.kind, row.id);
                            }}
                            className="text-text-secondary hover:bg-surface-hover hover:text-text-primary rounded p-1 transition-colors"
                          >
                            <Shield className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            title="删除资产"
                            data-testid={`catalog-delete-${row.id}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              onDeleteAsset(row.kind, row.id);
                            }}
                            className="text-text-tertiary hover:bg-rose-500/15 hover:text-rose-400 rounded p-1 transition-colors"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                  {filteredCatalog.length === 0 && (
                    <tr>
                      <td colSpan={7} className="text-text-tertiary py-12 text-center text-xs">
                        暂无资产
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </div>

        {/* ================================================================= */}
        {/* RIGHT OPS RAIL — All 3 Cards Strictly Fixed Height!               */}
        {/* ================================================================= */}
        <aside className="flex min-w-0 flex-col gap-4">
          {/* 1. Fixed-Height Resource Connectors (h-[264px] — NEVER shrinks/expands on tab switch!) */}
          <section
            data-testid="resource-connectors-card"
            className="border-border-light bg-surface-secondary/55 flex h-[264px] flex-col overflow-hidden rounded-2xl border p-4"
          >
            <div className="mb-2 flex shrink-0 items-center justify-between">
              <div className="flex items-center gap-2">
                <Plug className="text-text-secondary h-4 w-4" />
                <h2 className="text-text-primary text-sm font-semibold">资源连接器</h2>
              </div>
              <span className="font-mono text-xs text-emerald-400 tabular-nums">
                {metrics.onlineConnectors}/{metrics.totalConnectors} 在线
              </span>
            </div>

            <div className="mb-2 flex shrink-0 items-center gap-1 text-[11px]">
              {(
                [
                  { id: 'all', label: `全部 (${metrics.totalConnectors})` },
                  { id: 'db', label: `数据库 (${metrics.sourceCount})` },
                  { id: 'mcp', label: `MCP (${metrics.mcpCount})` },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  data-testid={`connector-tab-${tab.id}`}
                  onClick={() => setConnectorTab(tab.id)}
                  className={cn(
                    'rounded-md px-2 py-0.5 font-medium transition-colors',
                    connectorTab === tab.id
                      ? 'bg-surface-hover text-text-primary'
                      : 'text-text-tertiary hover:text-text-secondary',
                  )}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div className="divide-border-light/35 min-h-0 flex-1 divide-y overflow-y-auto pr-0.5">
              {connectorRows.map((row) => (
                <div
                  key={`${row.kind}-${row.id}`}
                  onClick={() => {
                    if (row.kind === 'db') onNavigateView('db', row.targetTableId);
                  }}
                  className={cn(
                    'hover:bg-surface-hover/40 flex items-center justify-between gap-2 rounded-lg px-1.5 py-2 transition-colors',
                    row.kind === 'db' && 'cursor-pointer',
                  )}
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      className={cn(
                        'h-1.5 w-1.5 shrink-0 rounded-full',
                        row.status === 'online' ? 'bg-emerald-400' : 'bg-rose-400',
                      )}
                    />
                    <span
                      className={cn(
                        'text-text-primary truncate text-xs font-medium',
                        row.kind === 'mcp' && 'font-mono',
                      )}
                    >
                      {row.name}
                    </span>
                  </div>
                  {row.status === 'online' ? (
                    <span className="text-text-tertiary shrink-0 font-mono text-[11px] tabular-nums">
                      {row.tag}
                    </span>
                  ) : (
                    <button
                      type="button"
                      data-testid={`reconnect-${row.kind}-${row.id}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        if (row.kind === 'db') onReconnectDb(row.id);
                        else onReconnectMcp(row.id);
                      }}
                      className="shrink-0 rounded bg-rose-500/15 px-2 py-0.5 text-[11px] font-medium text-rose-300 hover:bg-rose-500/25"
                    >
                      重连
                    </button>
                  )}
                </div>
              ))}
            </div>
          </section>

          {/* 2. Fixed-Height Anomaly List (h-[190px] — NEVER changes size!) */}
          <section
            data-testid="anomaly-list-card"
            className="border-border-light bg-surface-secondary/55 flex h-[190px] flex-col overflow-hidden rounded-2xl border p-4"
          >
            <div className="mb-2 flex shrink-0 items-center justify-between">
              <div className="flex items-center gap-2">
                <AlertCircle
                  className={cn(
                    'h-4 w-4',
                    anomalies.length > 0 ? 'text-rose-400' : 'text-emerald-400',
                  )}
                />
                <h2 className="text-text-primary text-sm font-semibold">异常列表</h2>
              </div>
              <span
                className={cn(
                  'font-mono text-xs font-semibold tabular-nums',
                  anomalies.length > 0 ? 'text-rose-400' : 'text-emerald-400',
                )}
              >
                {anomalies.length}
              </span>
            </div>

            {anomalies.length > 0 ? (
              <div className="divide-border-light/35 min-h-0 flex-1 divide-y overflow-y-auto pr-0.5">
                {anomalies.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    data-testid={`anomaly-item-${item.id}`}
                    onClick={() => {
                      if (item.mcpId) {
                        onReconnectMcp(item.mcpId);
                      } else {
                        onNavigateView(item.view, item.targetId, undefined, item.docId);
                      }
                    }}
                    className="hover:bg-surface-hover/50 group flex w-full items-center justify-between gap-2 rounded-lg px-1.5 py-2 text-left text-xs transition-colors"
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <span
                        className={cn(
                          'h-1.5 w-1.5 shrink-0 rounded-full',
                          item.severity === 'error' ? 'bg-rose-400' : 'bg-amber-400',
                        )}
                      />
                      <span className="text-text-primary truncate">{item.label}</span>
                    </span>
                    <span className="inline-flex shrink-0 items-center gap-1">
                      <span
                        className={cn(
                          'text-[11px]',
                          item.severity === 'error' ? 'text-rose-400' : 'text-amber-400',
                        )}
                      >
                        {item.tag}
                      </span>
                      <ArrowRight className="text-text-tertiary h-3 w-3 transition-transform group-hover:translate-x-0.5" />
                    </span>
                  </button>
                ))}
              </div>
            ) : (
              <div className="flex flex-1 items-center justify-center gap-1.5 text-xs text-emerald-400">
                <CheckCircle2 className="h-4 w-4" />
                <span>运行正常</span>
              </div>
            )}
          </section>

          {/* 3. Fixed-Height Usage Mix + Floating Log Trigger (h-[198px]) */}
          <section
            data-testid="usage-and-logs-card"
            className="border-border-light bg-surface-secondary/55 flex h-[198px] flex-col justify-between overflow-hidden rounded-2xl border p-4"
          >
            <div data-testid="usage-mix-donut">
              <div className="mb-2 flex items-center justify-between">
                <h2 className="text-text-primary text-sm font-semibold">调用构成</h2>
                <span className="text-text-primary font-mono text-xs font-semibold tabular-nums">
                  {formatCompactCount(metrics.totalCalls7d)}
                </span>
              </div>

              <div className="flex items-center gap-4">
                <div className="h-20 w-20 shrink-0">
                  <ResponsiveContainer width="100%" height="100%">
                    <PieChart>
                      <Pie
                        data={usageMixData}
                        dataKey="value"
                        nameKey="name"
                        innerRadius={24}
                        outerRadius={36}
                        paddingAngle={3}
                        stroke="none"
                      >
                        {usageMixData.map((entry) => (
                          <Cell key={entry.name} fill={entry.color} />
                        ))}
                      </Pie>
                      <Tooltip
                        contentStyle={{
                          backgroundColor: 'rgb(var(--surface-popover))',
                          borderColor: 'rgba(148,163,184,0.2)',
                          borderRadius: '0.6rem',
                          fontSize: '11px',
                        }}
                      />
                    </PieChart>
                  </ResponsiveContainer>
                </div>

                <div className="min-w-0 flex-1 space-y-1.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-text-secondary inline-flex items-center gap-1.5">
                      <span className="h-2 w-2 shrink-0 rounded-full bg-[#6EEDDE]" />
                      知识库
                    </span>
                    <span className="text-text-primary font-mono font-medium tabular-nums">
                      {metrics.ragSharePct}%
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-text-secondary inline-flex items-center gap-1.5">
                      <span className="h-2 w-2 shrink-0 rounded-full bg-[#60A5FA]" />
                      数据库
                    </span>
                    <span className="text-text-primary font-mono font-medium tabular-nums">
                      {metrics.sqlSharePct}%
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-text-secondary inline-flex items-center gap-1.5">
                      <span className="h-2 w-2 shrink-0 rounded-full bg-[#A78BFA]" />
                      MCP
                    </span>
                    <span className="text-text-primary font-mono font-medium tabular-nums">
                      {metrics.mcpSharePct}%
                    </span>
                  </div>
                </div>
              </div>
            </div>

            <div className="border-border-light/45 border-t pt-2.5">
              <button
                type="button"
                data-testid="open-access-logs-btn"
                onClick={() => setShowLogModal(true)}
                className="border-border-light bg-surface-primary/60 hover:bg-surface-hover text-text-primary flex h-8 w-full items-center justify-between rounded-xl border px-3 text-xs font-medium transition-colors"
              >
                <span className="inline-flex items-center gap-2">
                  <Terminal className="text-text-secondary h-3.5 w-3.5" />
                  <span>调用与连接日志</span>
                </span>
                <span className="text-text-tertiary inline-flex items-center gap-1 font-mono text-[11px]">
                  <span>{accessLogs.length}</span>
                  <ArrowRight className="h-3 w-3" />
                </span>
              </button>
            </div>
          </section>
        </aside>
      </div>

      {/* Strictly Fixed-Size Access Log Console Modal */}
      <AccessLogModal
        open={showLogModal}
        logs={accessLogs}
        onClose={() => setShowLogModal(false)}
        onNavigateView={onNavigateView}
      />
    </>
  );
});

DataCockpit.displayName = 'DataCockpit';

export default DataCockpit;
