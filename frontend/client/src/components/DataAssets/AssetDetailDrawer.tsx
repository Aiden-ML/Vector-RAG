import { memo, useCallback, useEffect, useState } from 'react';
import {
  ArrowRight,
  BookOpen,
  CheckCircle2,
  Database,
  ExternalLink,
  GitBranch,
  Shield,
  Sparkles,
  Table2,
  Trash2,
  X,
} from 'lucide-react';
import type {
  AssetHubView,
  AssetKind,
  DataTableAsset,
  KnowledgeBaseAsset,
} from './types';
import { AVAILABLE_PROJECTS, AVAILABLE_SUBAGENTS } from './data';
import { cn } from '~/utils';

interface AssetDetailDrawerProps {
  open: boolean;
  kind: AssetKind | null;
  kb?: KnowledgeBaseAsset;
  table?: DataTableAsset;
  sourceName?: string;
  onClose: () => void;
  onToggleEnabled: () => void;
  onToggleProjectAuth: (projectName: string) => void;
  onToggleSubAgentAuth: (agentName: string) => void;
  onDeleteAsset: () => void;
  onJumpToWorkspace: (view: AssetHubView, targetId: string, subTab?: string) => void;
}

const AssetDetailDrawer = memo(function AssetDetailDrawer({
  open,
  kind,
  kb,
  table,
  sourceName,
  onClose,
  onToggleEnabled,
  onToggleProjectAuth,
  onToggleSubAgentAuth,
  onDeleteAsset,
  onJumpToWorkspace,
}: AssetDetailDrawerProps) {
  const [drawerWidth, setDrawerWidth] = useState<number>(() => {
    try {
      const saved = Number(localStorage.getItem('vector_asset_drawer_width'));
      if (Number.isFinite(saved) && saved >= 360 && saved <= 760) return saved;
    } catch {
      // ignore
    }
    return 448;
  });

  const handleStartResize = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    document.body.style.userSelect = 'none';
    const onMove = (mv: MouseEvent) => {
      const next = Math.max(360, Math.min(760, Math.round(window.innerWidth - mv.clientX)));
      setDrawerWidth(next);
    };
    const onUp = () => {
      document.body.style.userSelect = '';
      setDrawerWidth((w) => {
        try {
          localStorage.setItem('vector_asset_drawer_width', String(w));
        } catch {
          // ignore
        }
        return w;
      });
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open || !kind || (kind === 'kb' && !kb) || (kind === 'table' && !table)) {
    return null;
  }

  const isKb = kind === 'kb' && kb != null;
  const title = isKb ? kb.name : `${table!.name} · ${table!.alias}`;
  const domain = isKb ? kb.domain : table!.domain;
  const owner = isKb ? kb.owner : table!.owner;
  const enabled = isKb ? kb.enabled : table!.agentWhitelist;
  const upstream = isKb ? kb.upstreamSource : table!.upstreamSource;
  const downstreams = isKb ? kb.downstreamConsumers : table!.downstreamConsumers;
  const authProjects = isKb ? kb.authorizedProjects : table!.authorizedProjects;
  const authAgents = isKb ? kb.authorizedSubAgents : table!.authorizedSubAgents;
  const calls7d = isKb ? kb.calls7d : table!.calls7d;

  return (
    <div className="fixed inset-0 z-[100000] flex justify-end">
      <div
        className="absolute inset-0 bg-black/45 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        data-testid="asset-detail-drawer"
        role="dialog"
        aria-label="资产治理抽屉"
        style={{ width: `${drawerWidth}px`, maxWidth: '92vw' }}
        className="border-border-light bg-[rgb(var(--surface-popover))] relative z-10 flex h-full flex-col border-l shadow-2xl"
      >
        {/* Bounded left-edge drag-to-resize handle (360px - 760px) */}
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="调整抽屉宽度"
          onMouseDown={handleStartResize}
          className="group absolute top-0 bottom-0 -left-1.5 z-20 w-3 cursor-col-resize"
        >
          <div className="mx-auto h-full w-0.5 bg-transparent transition-colors group-hover:bg-[#6EEDDE]/70" />
        </div>
        {/* Header */}
        <div className="border-border-light flex items-center justify-between gap-3 border-b px-5 py-4">
          <div className="flex min-w-0 items-center gap-2.5">
            {isKb ? (
              <BookOpen className="h-4.5 w-4.5 shrink-0 text-[#6EEDDE]" />
            ) : (
              <Table2 className="h-4.5 w-4.5 shrink-0 text-amber-400" />
            )}
            <div className="min-w-0">
              <h3 className="text-text-primary truncate text-sm font-semibold">{title}</h3>
              <div className="text-text-secondary mt-0.5 flex items-center gap-2 text-xs">
                <span>{domain}</span>
                <span>·</span>
                <span>{sourceName ?? owner}</span>
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            data-testid="drawer-close-button"
            aria-label="关闭"
            className="text-text-secondary hover:bg-surface-hover hover:text-text-primary flex h-8 w-8 shrink-0 items-center justify-center rounded-lg"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
          {/* Metrics Row (borderless typographic) */}
          <div className="border-border-light/60 grid grid-cols-3 gap-3 border-b pb-4">
            <div>
              <div className="text-text-tertiary text-xs">7日调用</div>
              <div className="text-text-primary mt-1 font-mono text-lg font-semibold tabular-nums">
                {calls7d.toLocaleString()}
              </div>
            </div>
            <div>
              <div className="text-text-tertiary text-xs">{isKb ? '向量维度' : '记录行数'}</div>
              <div className="text-text-primary mt-1 font-mono text-lg font-semibold tabular-nums">
                {isKb
                  ? `${kb.vectorDim}d`
                  : table!.rowCount == null
                    ? '未统计'
                    : table!.rowCount >= 10000
                    ? `${(table!.rowCount / 10000).toFixed(1)}万`
                    : table!.rowCount.toLocaleString()}
              </div>
            </div>
            <div>
              <div className="text-text-tertiary text-xs">状态</div>
              <div className="mt-1.5 flex items-center gap-2">
                <button
                  type="button"
                  role="switch"
                  aria-checked={enabled}
                  data-testid="drawer-enable-toggle"
                  onClick={onToggleEnabled}
                  className={cn(
                    'relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full transition-colors',
                    enabled ? 'bg-emerald-500' : 'bg-surface-tertiary',
                  )}
                >
                  <span
                    className={cn(
                      'inline-block h-3.5 w-3.5 transform rounded-full bg-white transition-transform',
                      enabled ? 'translate-x-4.5' : 'translate-x-0.5',
                    )}
                  />
                </button>
                <span className="text-text-primary text-xs font-medium">
                  {enabled ? '启用' : '停用'}
                </span>
              </div>
            </div>
          </div>

          {/* 3-Stage Data Lineage */}
          <section data-testid="drawer-lineage-section">
            <div className="mb-2.5 flex items-center gap-1.5">
              <GitBranch className="h-3.5 w-3.5 text-[#6EEDDE]" />
              <h4 className="text-text-primary text-xs font-semibold">血缘关系</h4>
            </div>
            <div className="bg-surface-secondary/50 grid grid-cols-[1fr_auto_1fr_auto_1fr] items-center gap-1.5 rounded-xl p-3 text-xs">
              <div className="min-w-0">
                <div className="text-text-tertiary text-[11px]">上游</div>
                <div className="text-text-primary mt-0.5 truncate font-medium">{upstream}</div>
              </div>
              <ArrowRight className="text-text-tertiary h-3.5 w-3.5 shrink-0" />
              <div className="min-w-0">
                <div className="text-[11px] text-[#6EEDDE]">当前</div>
                <div className="text-text-primary mt-0.5 truncate font-semibold">
                  {isKb ? kb.name : table!.name}
                </div>
              </div>
              <ArrowRight className="text-text-tertiary h-3.5 w-3.5 shrink-0" />
              <div className="min-w-0">
                <div className="text-text-tertiary text-[11px]">下游 ({downstreams.length})</div>
                <div className="text-text-primary mt-0.5 truncate font-medium">
                  {downstreams[0] ?? '无'}
                </div>
              </div>
            </div>
          </section>

          {/* Project & SubAgent Permissions */}
          <section className="space-y-3">
            <div className="flex items-center gap-1.5">
              <Shield className="h-3.5 w-3.5 text-sky-400" />
              <h4 className="text-text-primary text-xs font-semibold">授权项目</h4>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {AVAILABLE_PROJECTS.map((proj) => {
                const active = authProjects.includes(proj);
                return (
                  <button
                    key={proj}
                    type="button"
                    onClick={() => onToggleProjectAuth(proj)}
                    className={cn(
                      'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs transition-colors',
                      active
                        ? 'border-sky-500/40 bg-sky-500/12 text-sky-300'
                        : 'border-border-light text-text-secondary hover:bg-surface-hover',
                    )}
                  >
                    {active && <CheckCircle2 className="h-3 w-3" />}
                    <span>{proj}</span>
                  </button>
                );
              })}
            </div>

            <div className="pt-1 text-xs font-semibold text-text-primary">授权 SubAgent</div>
            <div className="flex flex-wrap gap-1.5">
              {AVAILABLE_SUBAGENTS.map((ag) => {
                const active = authAgents.includes(ag);
                return (
                  <button
                    key={ag}
                    type="button"
                    onClick={() => onToggleSubAgentAuth(ag)}
                    className={cn(
                      'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs transition-colors',
                      active
                        ? 'border-emerald-500/40 bg-emerald-500/12 text-emerald-300'
                        : 'border-border-light text-text-secondary hover:bg-surface-hover',
                    )}
                  >
                    {active && <CheckCircle2 className="h-3 w-3" />}
                    <span>{ag}</span>
                  </button>
                );
              })}
            </div>
          </section>
        </div>

        {/* Footer Actions + Delete */}
        <div className="border-border-light flex items-center justify-between gap-2 border-t px-5 py-3.5">
          <button
            type="button"
            data-testid="drawer-delete-asset"
            onClick={onDeleteAsset}
            className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 text-xs font-medium text-rose-300 transition-colors hover:bg-rose-500/20"
          >
            <Trash2 className="h-3.5 w-3.5" />
            <span>删除</span>
          </button>

          <div className="flex flex-1 items-center justify-end gap-2">
            {isKb ? (
              <>
                <button
                  type="button"
                  onClick={() => onJumpToWorkspace('kb', kb.id, 'recall')}
                  className="border-border-light bg-surface-secondary hover:bg-surface-hover text-text-primary inline-flex h-9 items-center gap-1.5 rounded-xl border px-3 text-xs font-medium"
                >
                  <Sparkles className="h-3.5 w-3.5 text-[#6EEDDE]" />
                  <span>召回测试</span>
                </button>
                <button
                  type="button"
                  data-testid="drawer-jump-primary"
                  onClick={() => onJumpToWorkspace('kb', kb.id, 'docs')}
                  className="bg-text-primary text-surface-canvas inline-flex h-9 items-center gap-1.5 rounded-xl px-3.5 text-xs font-medium"
                >
                  <span>进入知识库管理</span>
                  <ExternalLink className="h-3.5 w-3.5" />
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => onJumpToWorkspace('db', table!.id, 'permissions')}
                  className="border-border-light bg-surface-secondary hover:bg-surface-hover text-text-primary inline-flex h-9 items-center gap-1.5 rounded-xl border px-3 text-xs font-medium"
                >
                  <Database className="h-3.5 w-3.5 text-amber-400" />
                  <span>权限脱敏</span>
                </button>
                <button
                  type="button"
                  data-testid="drawer-jump-primary"
                  onClick={() => onJumpToWorkspace('db', table!.id, 'schema')}
                  className="bg-text-primary text-surface-canvas inline-flex h-9 items-center gap-1.5 rounded-xl px-3.5 text-xs font-medium"
                >
                  <span>进入数据库管理</span>
                  <ExternalLink className="h-3.5 w-3.5" />
                </button>
              </>
            )}
          </div>
        </div>
      </aside>
    </div>
  );
});

AssetDetailDrawer.displayName = 'AssetDetailDrawer';

export default AssetDetailDrawer;
