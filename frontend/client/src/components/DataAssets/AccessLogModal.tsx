import { memo, useEffect, useMemo, useState } from 'react';
import { Check, Copy, Download, Search, Terminal, X } from 'lucide-react';
import type { AssetAccessLogItem, AssetHubView } from './types';
import { cn } from '~/utils';

interface AccessLogModalProps {
  open: boolean;
  logs: AssetAccessLogItem[];
  onClose: () => void;
  onNavigateView: (view: AssetHubView, targetId?: string) => void;
}

const CATEGORY_TEXT: Record<AssetAccessLogItem['category'], string> = {
  kb: 'KB',
  db: 'DB',
  mcp: 'MCP',
  conn: 'CONN',
};

const AccessLogModal = memo(function AccessLogModal({
  open,
  logs,
  onClose,
  onNavigateView,
}: AccessLogModalProps) {
  const [category, setCategory] = useState<'all' | AssetAccessLogItem['category']>('all');
  const [query, setQuery] = useState('');
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const filteredLogs = useMemo(() => {
    const q = query.trim().toLowerCase();
    return logs.filter((item) => {
      if (category !== 'all' && item.category !== category) return false;
      if (!q) return true;
      return (
        item.targetName.toLowerCase().includes(q) ||
        item.caller.toLowerCase().includes(q) ||
        item.summary.toLowerCase().includes(q)
      );
    });
  }, [logs, category, query]);

  if (!open) return null;

  const formatPlainLog = () =>
    filteredLogs
      .map(
        (l) =>
          `[${l.timestamp}] [${CATEGORY_TEXT[l.category]}] [${l.status.toUpperCase()}] ${l.caller} -> ${l.targetName} | ${l.summary}${l.count > 1 ? ` (x${l.count})` : ''}`,
      )
      .join('\n');

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(formatPlainLog());
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    }
  };

  const triggerDownload = (content: string, filename: string, mime: string) => {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  return (
    <div className="fixed inset-0 z-[100000] flex items-center justify-center p-4">
      <div
        className="absolute inset-0 bg-black/55 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />
      {/* Strictly Fixed Modal Dimensions (never resizes when filtering!) */}
      <div
        data-testid="access-log-modal"
        role="dialog"
        aria-label="调用与连接日志"
        className="border-border-light bg-[rgb(var(--surface-popover))] relative z-10 flex h-[540px] w-[840px] max-w-[94vw] max-h-[86vh] flex-col overflow-hidden rounded-2xl border shadow-2xl"
      >
        {/* Header */}
        <div className="border-border-light flex shrink-0 items-center justify-between gap-3 border-b px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Terminal className="text-text-secondary h-4 w-4" />
            <h3 className="text-text-primary text-sm font-semibold">调用与连接日志</h3>
            <span className="text-text-tertiary font-mono text-xs tabular-nums">
              {filteredLogs.length}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              data-testid="log-copy-btn"
              onClick={handleCopy}
              className="border-border-light bg-surface-secondary/70 hover:bg-surface-hover text-text-primary inline-flex h-7 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium"
            >
              {copied ? (
                <>
                  <Check className="h-3.5 w-3.5 text-emerald-400" />
                  <span className="text-emerald-400">已复制</span>
                </>
              ) : (
                <>
                  <Copy className="h-3.5 w-3.5" />
                  <span>复制</span>
                </>
              )}
            </button>
            <button
              type="button"
              data-testid="log-export-txt-btn"
              onClick={() =>
                triggerDownload(
                  formatPlainLog(),
                  `vector-asset-logs-${new Date().toISOString().slice(0, 10)}.log`,
                  'text/plain;charset=utf-8',
                )
              }
              className="border-border-light bg-surface-secondary/70 hover:bg-surface-hover text-text-primary inline-flex h-7 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium"
            >
              <Download className="h-3.5 w-3.5" />
              <span>导出 .log</span>
            </button>
            <button
              type="button"
              data-testid="log-export-json-btn"
              onClick={() =>
                triggerDownload(
                  JSON.stringify(filteredLogs, null, 2),
                  `vector-asset-logs-${new Date().toISOString().slice(0, 10)}.json`,
                  'application/json;charset=utf-8',
                )
              }
              className="border-border-light bg-surface-secondary/70 hover:bg-surface-hover text-text-primary inline-flex h-7 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium"
            >
              <Download className="h-3.5 w-3.5" />
              <span>JSON</span>
            </button>
            <button
              type="button"
              data-testid="log-modal-close"
              onClick={onClose}
              className="text-text-secondary hover:bg-surface-hover hover:text-text-primary ml-1 rounded-lg p-1"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Filter Bar */}
        <div className="border-border-light/70 flex shrink-0 flex-wrap items-center justify-between gap-2 border-b px-5 py-2.5">
          <div className="flex flex-wrap items-center gap-1">
            {(
              [
                { id: 'all', label: '全部' },
                { id: 'kb', label: '知识库' },
                { id: 'db', label: '数据库' },
                { id: 'mcp', label: 'MCP' },
                { id: 'conn', label: '连接事件' },
              ] as const
            ).map((f) => (
              <button
                key={f.id}
                type="button"
                data-testid={`log-filter-${f.id}`}
                onClick={() => setCategory(f.id)}
                className={cn(
                  'rounded-lg px-2.5 py-1 text-xs font-medium transition-colors',
                  category === f.id
                    ? 'bg-surface-hover text-text-primary'
                    : 'text-text-secondary hover:bg-surface-hover/60',
                )}
              >
                {f.label}
              </button>
            ))}
          </div>

          <div className="border-border-light bg-surface-primary/60 flex h-7 items-center gap-1.5 rounded-lg border px-2.5">
            <Search className="text-text-tertiary h-3.5 w-3.5" />
            <input
              type="text"
              data-testid="log-search-input"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="过滤关键词"
              className="text-text-primary placeholder:text-text-tertiary w-44 bg-transparent text-xs focus:outline-none"
            />
          </div>
        </div>

        {/* Fixed-Frame Scrollable Compact Monospace Log Stream (Restrained neutral tags!) */}
        <div className="bg-surface-canvas/55 min-h-0 flex-1 overflow-y-auto px-4 py-2 font-mono text-xs">
          <div className="divide-border-light/30 divide-y">
            {filteredLogs.map((log) => (
              <div
                key={log.id}
                onClick={() => {
                  if (log.targetKind === 'kb') {
                    onClose();
                    onNavigateView('kb', log.targetId);
                  } else if (log.targetKind === 'table') {
                    onClose();
                    onNavigateView('db', log.targetId);
                  }
                }}
                className={cn(
                  'hover:bg-surface-hover/40 flex items-center gap-3 rounded-lg px-2 py-2 transition-colors',
                  log.targetKind !== 'mcp' && 'cursor-pointer',
                )}
              >
                <span className="text-text-tertiary w-16 shrink-0 tabular-nums">
                  {log.timestamp}
                </span>
                <span className="text-text-secondary w-11 shrink-0 text-[11px]">
                  [{CATEGORY_TEXT[log.category]}]
                </span>
                <span
                  className={cn(
                    'h-1.5 w-1.5 shrink-0 rounded-full',
                    log.status === 'error' ? 'bg-rose-400' : 'bg-emerald-400',
                  )}
                />
                <span className="text-text-primary w-44 shrink-0 truncate font-sans font-medium">
                  {log.targetName}
                </span>
                <span
                  className={cn(
                    'min-w-0 flex-1 truncate font-sans',
                    log.status === 'error' ? 'text-rose-300' : 'text-text-secondary',
                  )}
                >
                  {log.summary}
                </span>
                {log.count > 1 && (
                  <span className="text-text-secondary shrink-0 text-[11px] tabular-nums">
                    ×{log.count}
                  </span>
                )}
                <span className="text-text-tertiary w-24 shrink-0 truncate text-right font-sans text-[11px]">
                  {log.caller}
                </span>
              </div>
            ))}
            {filteredLogs.length === 0 && (
              <div className="text-text-tertiary flex h-full items-center justify-center py-24 font-sans text-xs">
                暂无匹配日志
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
});

AccessLogModal.displayName = 'AccessLogModal';

export default AccessLogModal;
