import { memo, useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  Database,
  Eye,
  EyeOff,
  FileSpreadsheet,
  Filter,
  Link2,
  Loader2,
  Plus,
  ScanLine,
  Table2,
  Upload,
  Wifi,
  X,
} from 'lucide-react';
import type { ChunkStrategy, DbEngine, RetrievalMode, SyncMode } from './types';
import { AVAILABLE_PROJECTS } from './data';
import { vectorApi, type TableAccessSpec } from '~/services/vectorApi';
import { DarkCheckbox, DarkSelect } from './Controls';
import { cn } from '~/utils';

// ============================================================================
// 1. FOOLPROOF CREATE KNOWLEDGE BASE MODAL (HYBRID CHUNKING + COMPOSABLE PARSING)
// ============================================================================
const SYSTEM_DEFAULT_EMBEDDING = {
  model: 'bge-m3-dense-sparse',
  dim: 1024,
} as const;

export interface CreateKbPayload {
  name: string;
  description: string;
  domain: string;
  embeddingModel: string;
  vectorDim: number;
  defaultRetrieval: RetrievalMode;
  chunkStrategy: ChunkStrategy;
  chunkSize: number;
  chunkOverlap: number;
  enableOcr: boolean;
  tableToMarkdown: boolean;
  preserveCodeBlocks: boolean;
  stripHeadersFooters: boolean;
  hybridStrategies: {
    structure: { enabled: boolean; minMergeTokens: number };
    semantic: { enabled: boolean; breakpointThreshold: number };
    slidingWindow: { enabled: boolean; maxTokens: number; maxOverlapTokens: number };
  };
  authorizedProjects: string[];
}

interface CreateKbModalProps {
  open: boolean;
  onClose: () => void;
  onCreate: (payload: CreateKbPayload) => void;
}

const DEFAULT_DOMAIN_PRESETS = ['核心研发', '产品设计', '客户支持', '行政合规', '科研分析'];

const RETRIEVAL_OPTIONS: Array<{ value: RetrievalMode; label: string }> = [
  { value: 'hybrid_rerank', label: '混合检索 + 重排（推荐）' },
  { value: 'vector', label: '纯向量检索' },
  { value: 'bm25', label: '关键词 BM25' },
];

export const CreateKbModal = memo(function CreateKbModal({
  open,
  onClose,
  onCreate,
}: CreateKbModalProps) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');

  // Customizable business domain
  const [domainOptions, setDomainOptions] = useState<string[]>(DEFAULT_DOMAIN_PRESETS);
  const [domain, setDomain] = useState('核心研发');
  const [addingDomain, setAddingDomain] = useState(false);
  const [customDomainInput, setCustomDomainInput] = useState('');

  // Hybrid composable chunking strategies with per-strategy boundaries
  const [useStructure, setUseStructure] = useState(true);
  const [minMergeTokens, setMinMergeTokens] = useState(120);

  const [useSemantic, setUseSemantic] = useState(true);
  const [semanticThreshold, setSemanticThreshold] = useState('0.72');

  const [useSlidingWindow, setUseSlidingWindow] = useState(true);
  const [chunkSize, setChunkSize] = useState(512);
  const [chunkOverlap, setChunkOverlap] = useState(64);

  // Composable document parsing enhancements
  const [enableOcr, setEnableOcr] = useState(true);
  const [tableToMarkdown, setTableToMarkdown] = useState(true);
  const [preserveCodeBlocks, setPreserveCodeBlocks] = useState(true);
  const [stripHeadersFooters, setStripHeadersFooters] = useState(true);

  // Advanced settings
  const [retrieval, setRetrieval] = useState<RetrievalMode>('hybrid_rerank');
  const [projects, setProjects] = useState<string[]>([AVAILABLE_PROJECTS[0]]);
  const [showAdvanced, setShowAdvanced] = useState(false);

  const modalRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const prevFocus = document.activeElement as HTMLElement | null;
    requestAnimationFrame(() => {
      const firstInput = modalRef.current?.querySelector<HTMLElement>(
        'input:not([disabled]), button:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      (firstInput || modalRef.current)?.focus();
    });
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key === 'Tab' && modalRef.current) {
        const focusables = Array.from(
          modalRef.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
          ),
        ).filter((el) => el.offsetParent !== null);
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('keydown', onKey, true);
      prevFocus?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;

  const commitCustomDomain = () => {
    const trimmed = customDomainInput.trim();
    if (!trimmed) {
      setAddingDomain(false);
      return;
    }
    if (!domainOptions.includes(trimmed)) {
      setDomainOptions((prev) => [...prev, trimmed]);
    }
    setDomain(trimmed);
    setCustomDomainInput('');
    setAddingDomain(false);
  };

  const enabledStrategyCount = [useStructure, useSemantic, useSlidingWindow].filter(Boolean).length;
  const enabledParseCount = [
    enableOcr,
    tableToMarkdown,
    preserveCodeBlocks,
    stripHeadersFooters,
  ].filter(Boolean).length;

  const clampedChunkSize = Math.max(256, Math.min(2048, Number(chunkSize) || 512));
  const clampedOverlap = Math.max(
    0,
    Math.min(Math.min(256, Math.floor(clampedChunkSize / 2)), Number(chunkOverlap) || 0),
  );
  const clampedMinMerge = Math.max(32, Math.min(512, Number(minMergeTokens) || 120));
  const parsedThreshold = Number.parseFloat(semanticThreshold);
  const clampedThreshold = Number.isFinite(parsedThreshold)
    ? Math.max(0.5, Math.min(0.95, parsedThreshold))
    : 0.72;

  const canSubmit = name.trim().length > 0 && enabledStrategyCount > 0;

  const handleSubmit = () => {
    if (!canSubmit) return;
    const primaryStrategy: ChunkStrategy = useSemantic
      ? 'semantic'
      : useStructure
        ? 'heading_paragraph'
        : 'fixed_overlap';

    onCreate({
      name: name.trim(),
      description: description.trim(),
      domain: domain.trim() || '通用',
      embeddingModel: SYSTEM_DEFAULT_EMBEDDING.model,
      vectorDim: SYSTEM_DEFAULT_EMBEDDING.dim,
      defaultRetrieval: retrieval,
      chunkStrategy: primaryStrategy,
      chunkSize: clampedChunkSize,
      chunkOverlap: clampedOverlap,
      enableOcr,
      tableToMarkdown,
      preserveCodeBlocks,
      stripHeadersFooters,
      hybridStrategies: {
        structure: { enabled: useStructure, minMergeTokens: clampedMinMerge },
        semantic: { enabled: useSemantic, breakpointThreshold: clampedThreshold },
        slidingWindow: {
          enabled: useSlidingWindow,
          maxTokens: clampedChunkSize,
          maxOverlapTokens: clampedOverlap,
        },
      },
      authorizedProjects: projects,
    });
    setName('');
    setDescription('');
    setShowAdvanced(false);
    onClose();
  };

  const parseCaps = [
    {
      id: 'ocr',
      testId: 'kb-cap-ocr',
      title: '图片 OCR 识别',
      icon: ScanLine,
      checked: enableOcr,
      onChange: setEnableOcr,
    },
    {
      id: 'table',
      testId: 'kb-cap-table',
      title: '表格转 Markdown',
      icon: Table2,
      checked: tableToMarkdown,
      onChange: setTableToMarkdown,
    },
    {
      id: 'code',
      testId: 'kb-cap-code',
      title: '代码与公式保留',
      icon: Code2,
      checked: preserveCodeBlocks,
      onChange: setPreserveCodeBlocks,
    },
    {
      id: 'denoise',
      testId: 'kb-cap-denoise',
      title: '页眉页脚去噪',
      icon: Filter,
      checked: stripHeadersFooters,
      onChange: setStripHeadersFooters,
    },
  ];

  return (
    <div className="fixed inset-0 z-[100000] flex items-center justify-center p-4">
      <div
        className="absolute inset-0 bg-black/55 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <div
        ref={modalRef}
        tabIndex={-1}
        data-testid="create-kb-modal"
        role="dialog"
        aria-modal="true"
        aria-label="新建知识库"
        className="border-border-light bg-[rgb(var(--surface-popover))] relative z-10 flex max-h-[88vh] w-[620px] max-w-[94vw] flex-col overflow-hidden rounded-2xl border shadow-2xl"
      >
        {/* Header */}
        <div className="border-border-light flex shrink-0 items-center justify-between border-b px-5 py-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#6EEDDE]/12 text-[#6EEDDE]">
              <BookOpen className="h-4 w-4" />
            </span>
            <h3 className="text-text-primary text-sm font-semibold">新建知识库</h3>
          </div>
          <button
            type="button"
            data-testid="create-kb-close"
            onClick={onClose}
            className="text-text-secondary hover:bg-surface-hover hover:text-text-primary rounded-lg p-1.5"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Guided Body */}
        <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4 text-xs">
          {/* Step 1: Name & Customizable Business Domain */}
          <div className="space-y-2.5">
            <div className="text-text-primary font-medium">1. 基本信息</div>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              <div>
                <label className="text-text-secondary mb-1 block font-medium">
                  知识库名称 <span className="text-rose-400">*</span>
                </label>
                <input
                  type="text"
                  data-testid="create-kb-name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="例如：研发接口规范库"
                  className="border-border-light bg-surface-primary text-text-primary placeholder:text-text-tertiary h-9 w-full rounded-xl border px-3 text-xs focus:border-[#6EEDDE]/60 focus:outline-none"
                />
              </div>

              <div>
                <label className="text-text-secondary mb-1 block font-medium">
                  一句话说明（选填）
                </label>
                <input
                  type="text"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="存放哪些资料，方便 Agent 调用"
                  className="border-border-light bg-surface-primary text-text-primary placeholder:text-text-tertiary h-9 w-full rounded-xl border px-3 text-xs focus:border-[#6EEDDE]/60 focus:outline-none"
                />
              </div>
            </div>

            <div>
              <label className="text-text-secondary mb-1.5 block font-medium">
                业务归属（支持自定义）
              </label>
              <div className="flex flex-wrap items-center gap-1.5">
                {domainOptions.map((item) => (
                  <button
                    key={item}
                    type="button"
                    onClick={() => setDomain(item)}
                    className={cn(
                      'rounded-lg border px-2.5 py-1 text-xs transition-colors',
                      domain === item
                        ? 'border-[#6EEDDE]/50 bg-[#6EEDDE]/12 font-medium text-[#6EEDDE]'
                        : 'border-border-light text-text-secondary hover:bg-surface-hover',
                    )}
                  >
                    {item}
                  </button>
                ))}

                {addingDomain ? (
                  <div className="inline-flex items-center gap-1">
                    <input
                      type="text"
                      autoFocus
                      data-testid="kb-domain-custom-input"
                      value={customDomainInput}
                      onChange={(e) => setCustomDomainInput(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault();
                          commitCustomDomain();
                        } else if (e.key === 'Escape') {
                          e.stopPropagation();
                          setAddingDomain(false);
                          setCustomDomainInput('');
                        }
                      }}
                      placeholder="输入业务归属…"
                      className="border-[#6EEDDE]/50 bg-surface-primary text-text-primary placeholder:text-text-tertiary h-7 w-28 rounded-lg border px-2 text-xs focus:outline-none"
                    />
                    <button
                      type="button"
                      data-testid="kb-domain-custom-confirm"
                      onClick={commitCustomDomain}
                      className="rounded-lg bg-[#6EEDDE]/15 px-2 py-1 text-[11px] font-medium text-[#6EEDDE] hover:bg-[#6EEDDE]/25"
                    >
                      确认
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    data-testid="kb-domain-custom-btn"
                    onClick={() => setAddingDomain(true)}
                    className="border-border-light text-text-secondary hover:border-[#6EEDDE]/40 hover:text-text-primary inline-flex items-center gap-1 rounded-lg border border-dashed px-2.5 py-1 text-xs transition-colors"
                  >
                    <Plus className="h-3 w-3" />
                    <span>自定义</span>
                  </button>
                )}
              </div>
            </div>
          </div>

          {/* Step 2: Hybrid Composable Chunking Strategies with Boundaries */}
          <div className="border-border-light/60 space-y-2.5 border-t pt-4">
            <div className="flex items-center justify-between">
              <span className="text-text-primary font-medium">2. 混合切分策略与边界（可组合启用）</span>
              <span className="text-text-tertiary text-[11px]">
                已组合 {enabledStrategyCount}/3 项策略
              </span>
            </div>

            <div className="border-border-light/70 bg-surface-primary/30 divide-border-light/50 divide-y rounded-xl border">
              {/* Strategy A: Structure / Heading + Paragraph */}
              <div
                data-testid="kb-strategy-structure"
                className="flex flex-wrap items-center justify-between gap-2.5 px-3.5 py-2.5"
              >
                <label className="inline-flex cursor-pointer items-center gap-2.5">
                  <DarkCheckbox checked={useStructure} onChange={setUseStructure} />
                  <div>
                    <div className="text-text-primary font-medium">标题与段落优先</div>
                    <div className="text-text-tertiary text-[11px]">按章节与自然段切分，避免跨节拼接</div>
                  </div>
                </label>
                <div
                  className={cn(
                    'flex items-center gap-1.5 text-[11px]',
                    !useStructure && 'pointer-events-none opacity-40',
                  )}
                >
                  <span className="text-text-secondary">短段合并上限</span>
                  <input
                    type="text"
                    inputMode="numeric"
                    data-testid="kb-boundary-min-merge"
                    value={minMergeTokens}
                    onChange={(e) => {
                      const d = e.target.value.replace(/\D/g, '');
                      setMinMergeTokens(d ? Number(d) : 0);
                    }}
                    className="border-border-light bg-surface-primary text-text-primary h-7 w-14 rounded-lg border px-2 text-center font-mono text-xs focus:border-[#6EEDDE]/60 focus:outline-none"
                  />
                  <span className="text-text-tertiary font-mono">tok</span>
                </div>
              </div>

              {/* Strategy B: Semantic Similarity */}
              <div
                data-testid="kb-strategy-semantic"
                className="flex flex-wrap items-center justify-between gap-2.5 px-3.5 py-2.5"
              >
                <label className="inline-flex cursor-pointer items-center gap-2.5">
                  <DarkCheckbox checked={useSemantic} onChange={setUseSemantic} />
                  <div>
                    <div className="text-text-primary font-medium">语义相似度切分</div>
                    <div className="text-text-tertiary text-[11px]">相邻句语义跳变低于阈值时自动切开</div>
                  </div>
                </label>
                <div
                  className={cn(
                    'flex items-center gap-1.5 text-[11px]',
                    !useSemantic && 'pointer-events-none opacity-40',
                  )}
                >
                  <span className="text-text-secondary">断点阈值</span>
                  <input
                    type="text"
                    inputMode="decimal"
                    data-testid="kb-boundary-semantic-threshold"
                    value={semanticThreshold}
                    onChange={(e) => {
                      const cleaned = e.target.value.replace(/[^0-9.]/g, '');
                      setSemanticThreshold(cleaned);
                    }}
                    className="border-border-light bg-surface-primary text-text-primary h-7 w-14 rounded-lg border px-2 text-center font-mono text-xs focus:border-[#6EEDDE]/60 focus:outline-none"
                  />
                  <span className="text-text-tertiary font-mono">0.5–0.95</span>
                </div>
              </div>

              {/* Strategy C: Sliding Window Guard */}
              <div
                data-testid="kb-strategy-window"
                className="flex flex-wrap items-center justify-between gap-2.5 px-3.5 py-2.5"
              >
                <label className="inline-flex cursor-pointer items-center gap-2.5">
                  <DarkCheckbox checked={useSlidingWindow} onChange={setUseSlidingWindow} />
                  <div>
                    <div className="text-text-primary font-medium">滑动窗口边界</div>
                    <div className="text-text-tertiary text-[11px]">限制单块分词上限，超长块带重叠二次切分</div>
                  </div>
                </label>
                <div
                  className={cn(
                    'flex flex-wrap items-center gap-2 text-[11px]',
                    !useSlidingWindow && 'pointer-events-none opacity-40',
                  )}
                >
                  <div className="flex items-center gap-1">
                    <span className="text-text-secondary">单块上限</span>
                    <input
                      type="text"
                      inputMode="numeric"
                      data-testid="create-kb-chunk-size"
                      value={chunkSize}
                      onChange={(e) => {
                        const d = e.target.value.replace(/\D/g, '');
                        setChunkSize(d ? Number(d) : 0);
                      }}
                      className="border-border-light bg-surface-primary text-text-primary h-7 w-14 rounded-lg border px-2 text-center font-mono text-xs focus:border-[#6EEDDE]/60 focus:outline-none"
                    />
                  </div>
                  <div className="flex items-center gap-1">
                    <span className="text-text-secondary">最大重叠</span>
                    <input
                      type="text"
                      inputMode="numeric"
                      data-testid="create-kb-chunk-overlap"
                      value={chunkOverlap}
                      onChange={(e) => {
                        const d = e.target.value.replace(/\D/g, '');
                        setChunkOverlap(d ? Number(d) : 0);
                      }}
                      className="border-border-light bg-surface-primary text-text-primary h-7 w-12 rounded-lg border px-2 text-center font-mono text-xs focus:border-[#6EEDDE]/60 focus:outline-none"
                    />
                    <span className="text-text-tertiary font-mono">tok</span>
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Step 3: Composable Document Parsing Enhancements */}
          <div className="border-border-light/60 space-y-2 border-t pt-4">
            <div className="flex items-center justify-between">
              <span className="text-text-primary font-medium">3. 文档解析增强（可多选）</span>
              <span className="text-text-tertiary text-[11px]">已启用 {enabledParseCount}/4 项</span>
            </div>
            <div className="grid grid-cols-2 gap-2">
              {parseCaps.map((cap) => {
                const Icon = cap.icon;
                return (
                  <div
                    key={cap.id}
                    data-testid={cap.testId}
                    role="checkbox"
                    aria-checked={cap.checked}
                    tabIndex={0}
                    onClick={() => cap.onChange(!cap.checked)}
                    onKeyDown={(e) => {
                      if (e.key === ' ' || e.key === 'Enter') {
                        e.preventDefault();
                        cap.onChange(!cap.checked);
                      }
                    }}
                    className={cn(
                      'flex cursor-pointer items-center justify-between gap-2 rounded-xl border px-3 py-2 transition-colors select-none',
                      cap.checked
                        ? 'border-[#6EEDDE]/45 bg-[#6EEDDE]/8'
                        : 'border-border-light bg-surface-primary/35 hover:bg-surface-hover/40',
                    )}
                  >
                    <div className="flex items-center gap-2">
                      <Icon
                        className={cn(
                          'h-3.5 w-3.5 shrink-0',
                          cap.checked ? 'text-[#6EEDDE]' : 'text-text-tertiary',
                        )}
                      />
                      <span className="text-text-primary font-medium">{cap.title}</span>
                    </div>
                    <DarkCheckbox checked={cap.checked} onChange={cap.onChange} />
                  </div>
                );
              })}
            </div>
          </div>

          {/* Collapsible Advanced Section */}
          <div className="border-border-light/60 border-t pt-3">
            <button
              type="button"
              data-testid="create-kb-advanced-toggle"
              onClick={() => setShowAdvanced((v) => !v)}
              className="text-text-secondary hover:text-text-primary inline-flex items-center gap-1 text-xs font-medium"
            >
              <span>高级配置（检索方式与默认授权项目）</span>
              {showAdvanced ? (
                <ChevronUp className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>

            {showAdvanced && (
              <div className="border-border-light/60 bg-surface-primary/35 mt-3 space-y-3 rounded-xl border p-3.5">
                <div className="flex items-center justify-between gap-3">
                  <span className="text-text-secondary">默认检索方式</span>
                  <DarkSelect
                    value={retrieval}
                    align="right"
                    testId="create-kb-retrieval"
                    options={RETRIEVAL_OPTIONS}
                    onChange={(v) => setRetrieval(v as RetrievalMode)}
                  />
                </div>

                <div>
                  <div className="text-text-secondary mb-1.5">默认授权项目</div>
                  <div className="flex flex-wrap gap-1.5">
                    {AVAILABLE_PROJECTS.map((proj) => {
                      const active = projects.includes(proj);
                      return (
                        <button
                          key={proj}
                          type="button"
                          onClick={() =>
                            setProjects((prev) =>
                              active ? prev.filter((p) => p !== proj) : [...prev, proj],
                            )
                          }
                          className={cn(
                            'inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px]',
                            active
                              ? 'border-[#6EEDDE]/45 bg-[#6EEDDE]/12 text-[#6EEDDE]'
                              : 'border-border-light text-text-secondary hover:bg-surface-hover',
                          )}
                        >
                          {active && <Check className="h-3 w-3" />}
                          <span>{proj}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Footer */}
        <div className="border-border-light flex shrink-0 items-center justify-between gap-3 border-t px-5 py-3.5">
          <span
            data-testid="create-kb-footer-summary"
            className="text-text-tertiary font-mono text-[11px]"
          >
            {domain} · {enabledStrategyCount}项混合切分 · ≤{clampedChunkSize}t / 重叠{clampedOverlap}t
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="text-text-secondary hover:text-text-primary rounded-xl px-3.5 py-2 text-xs font-medium"
            >
              取消
            </button>
            <button
              type="button"
              data-testid="create-kb-submit"
              disabled={!canSubmit}
              onClick={handleSubmit}
              className="bg-text-primary text-surface-canvas rounded-xl px-4 py-2 text-xs font-semibold transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
            >
              创建并进入
            </button>
          </div>
        </div>
      </div>
    </div>
  );
});

CreateKbModal.displayName = 'CreateKbModal';

// ============================================================================
// 2. FOOLPROOF CONNECT DATABASE SOURCE MODAL (REAL BACKEND HANDSHAKE + URI)
// ============================================================================
export interface CreateDbPayload {
  name: string;
  engine: DbEngine;
  host: string;
  syncMode: SyncMode;
  readOnlyVerified: boolean;
  dsn?: string;
  discoveredTables?: TableAccessSpec[];
}

interface CreateDbModalProps {
  open: boolean;
  onClose: () => void;
  onCreate: (payload: CreateDbPayload) => void;
}

const ENGINE_CARDS: Array<{
  id: DbEngine;
  label: string;
  defaultPort: string;
  hint: string;
  uriExample: string;
}> = [
  {
    id: 'PostgreSQL',
    label: 'PostgreSQL',
    defaultPort: '5432',
    hint: '关系型业务库',
    uriExample: 'postgresql://ro_reader:secret@10.0.1.24:5432/vector_prod?sslmode=require',
  },
  {
    id: 'MySQL',
    label: 'MySQL',
    defaultPort: '3306',
    hint: '业务主库 / 只读从库',
    uriExample: 'mysql://rfamro@mysql-rfam-public.ebi.ac.uk:4497/Rfam',
  },
  {
    id: 'ClickHouse',
    label: 'ClickHouse',
    defaultPort: '8123',
    hint: '日志与分析数仓',
    uriExample: 'clickhouse://readonly:pass@10.0.2.18:8123/analytics',
  },
  {
    id: 'CSV 托管表',
    label: 'CSV / Excel',
    defaultPort: '',
    hint: '本地表格直接托管',
    uriExample: '',
  },
];

const SYNC_OPTIONS: Array<{ value: SyncMode; label: string }> = [
  { value: 'realtime_ro', label: '实时只读直连（推荐）' },
  { value: 'incremental_meta', label: '增量元数据同步' },
  { value: 'scheduled_full', label: '定时全量同步' },
];

function parseConnectionUri(raw: string): {
  engine?: DbEngine;
  host: string;
  port: string;
  database: string;
  username: string;
  password: string;
  useSsl?: boolean;
} | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const normalized = trimmed.replace(/^jdbc:/i, '');
  try {
    const url = new URL(normalized.includes('://') ? normalized : `postgresql://${normalized}`);
    const proto = url.protocol.replace(':', '').toLowerCase();
    let engine: DbEngine | undefined;
    let defaultPort = '';
    if (proto.startsWith('postgres')) {
      engine = 'PostgreSQL';
      defaultPort = '5432';
    } else if (proto.startsWith('mysql') || proto.startsWith('mariadb')) {
      engine = 'MySQL';
      defaultPort = '3306';
    } else if (proto.startsWith('clickhouse') || proto === 'http' || proto === 'https') {
      engine = 'ClickHouse';
      defaultPort = '8123';
    }
    const dbName = decodeURIComponent(url.pathname.replace(/^\/+/, '').split('/')[0] || '');
    const sslParam = (url.searchParams.get('sslmode') || url.searchParams.get('ssl') || '').toLowerCase();
    const useSsl =
      proto === 'https'
        ? true
        : sslParam === 'disable' || sslParam === 'false' || sslParam === '0'
          ? false
          : sslParam === 'require' || sslParam === 'true' || sslParam === '1'
            ? true
            : undefined;
    return {
      engine,
      host: url.hostname,
      port: url.port || defaultPort,
      database: dbName,
      username: decodeURIComponent(url.username || ''),
      password: decodeURIComponent(url.password || ''),
      useSsl,
    };
  } catch {
    return null;
  }
}

export const CreateDbModal = memo(function CreateDbModal({
  open,
  onClose,
  onCreate,
}: CreateDbModalProps) {
  const [engine, setEngine] = useState<DbEngine>('PostgreSQL');
  const [inputMode, setInputMode] = useState<'form' | 'uri'>('form');
  const [uriText, setUriText] = useState('');

  const [name, setName] = useState('');
  const [host, setHost] = useState('');
  const [port, setPort] = useState('5432');
  const [databaseName, setDatabaseName] = useState('');
  const [username, setUsername] = useState('ro_reader');
  const [password, setPassword] = useState('');
  const [showPwd, setShowPwd] = useState(false);
  const [useSsl, setUseSsl] = useState(false);
  const [syncMode, setSyncMode] = useState<SyncMode>('realtime_ro');
  const [csvFileName, setCsvFileName] = useState('');

  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null);
  const [discoveredTables, setDiscoveredTables] = useState<TableAccessSpec[]>([]);

  const modalRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const prevFocus = document.activeElement as HTMLElement | null;
    requestAnimationFrame(() => {
      const firstInput = modalRef.current?.querySelector<HTMLElement>(
        'input:not([disabled]), button:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      (firstInput || modalRef.current)?.focus();
    });
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key === 'Tab' && modalRef.current) {
        const focusables = Array.from(
          modalRef.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
          ),
        ).filter((el) => el.offsetParent !== null);
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('keydown', onKey, true);
      prevFocus?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;

  const isCsv = engine === 'CSV 托管表';
  const isClickHouse = engine === 'ClickHouse';
  const isUnsupportedEngine = isCsv || isClickHouse;
  const activeEngineMeta = ENGINE_CARDS.find((c) => c.id === engine) ?? ENGINE_CARDS[0];

  const handleSelectEngine = (next: DbEngine) => {
    setEngine(next);
    const meta = ENGINE_CARDS.find((c) => c.id === next);
    if (meta?.defaultPort) setPort(meta.defaultPort);
    if (next === 'ClickHouse') {
      setTestResult({
        ok: false,
        text: '当前后端数据库引擎仅支持 PostgreSQL 与 MySQL，ClickHouse 暂未接入，请切换为 PostgreSQL 或 MySQL。',
      });
    } else if (next === 'CSV 托管表') {
      setTestResult({
        ok: false,
        text: 'CSV / Excel 托管表暂未接入数据库引擎，请前往「知识库」上传 CSV/表格文档。',
      });
    } else {
      setTestResult(null);
    }
  };

  const handleParseUri = () => {
    const parsed = parseConnectionUri(uriText);
    if (!parsed || !parsed.host) {
      setTestResult({
        ok: false,
        text: '无法识别该连接串，请检查格式（例如 postgresql://user:pass@host:5432/db）',
      });
      return;
    }
    if (parsed.engine) setEngine(parsed.engine);
    setHost(parsed.host);
    if (parsed.port) setPort(parsed.port);
    if (parsed.database) setDatabaseName(parsed.database);
    if (parsed.username) setUsername(parsed.username);
    setPassword(parsed.password);
    if (parsed.useSsl !== undefined) setUseSsl(parsed.useSsl);
    if (!name.trim() && parsed.database) {
      setName(`${parsed.database} 数据源`);
    }
    setInputMode('form');
    setTestResult({
      ok: true,
      text: `已自动解析连接串 → ${parsed.host}:${parsed.port}/${parsed.database || '?'}，可点击「测试连接」验证真实连通性`,
    });
  };

  const canSubmit = isUnsupportedEngine
    ? false
    : name.trim().length > 0 && host.trim().length > 0 && databaseName.trim().length > 0;

  const buildDsn = () => {
    const scheme =
      engine === 'MySQL'
        ? 'mysql'
        : engine === 'ClickHouse'
          ? 'clickhouse'
          : 'postgresql';
    const resolvedPort =
      Number(port.trim() || activeEngineMeta.defaultPort) || (engine === 'MySQL' ? 3306 : 5432);
    const authPart = username.trim()
      ? `${encodeURIComponent(username.trim())}:${encodeURIComponent(password)}@`
      : '';
    const sslSuffix = useSsl ? (engine === 'MySQL' ? '?ssl=true' : '?sslmode=require') : '';
    return `${scheme}://${authPart}${host.trim()}:${resolvedPort}/${encodeURIComponent(databaseName.trim())}${sslSuffix}`;
  };

  const handleTestConnection = async () => {
    if (isClickHouse) {
      setTestResult({
        ok: false,
        text: '当前后端仅支持 PostgreSQL / MySQL 协议探测，暂不支持 ClickHouse。',
      });
      return;
    }
    if (isCsv) {
      setTestResult({
        ok: false,
        text: 'CSV 托管表暂不支持数据库直连，请在「知识库」中上传真实文件。',
      });
      return;
    }

    if (!host.trim() || !databaseName.trim()) {
      setTestResult({ ok: false, text: '请先填写主机地址 (Host) 与数据库名 (Database)' });
      return;
    }

    setTesting(true);
    setTestResult(null);
    setDiscoveredTables([]);
    try {
      const dsn = buildDsn();
      const data = await vectorApi.probePreviewDbConnection({ dsn });
      const rawTables = (data as unknown as { tables?: Array<{ schema_name: string; table_name: string }>; discovered_tables?: Array<{ schema_name: string; table_name: string }> }).tables
        || data.discovered_tables
        || [];
      const specs: TableAccessSpec[] = rawTables.map((t) => ({
        schema_name: t.schema_name,
        table_name: t.table_name,
        index_mode: 'batch',
      }));
      setDiscoveredTables(specs);
      if (data.ok !== false) {
        setTestResult({
          ok: true,
          text:
            data.message ||
            `真实连接成功 (${host.trim()}:${port.trim() || activeEngineMeta.defaultPort}/${databaseName.trim()} · 探测到 ${specs.length} 张表)`,
        });
      } else {
        setTestResult({
          ok: false,
          text: '数据库连接失败，请核对地址、端口与账号密码',
        });
      }
    } catch (err) {
      setTestResult({
        ok: false,
        text: `探测请求失败：${err instanceof Error ? err.message : '后端探测服务未响应'}`,
      });
    } finally {
      setTesting(false);
    }
  };

  const handleSubmit = () => {
    if (!canSubmit) return;
    const resolvedPort =
      Number(port.trim() || activeEngineMeta.defaultPort) || (engine === 'MySQL' ? 3306 : 5432);
    const formattedHost = isCsv
      ? `managed://${csvFileName.trim()}`
      : `${host.trim()}:${resolvedPort}/${databaseName.trim()}`;
    onCreate({
      name: name.trim(),
      engine,
      host: formattedHost,
      syncMode,
      readOnlyVerified: Boolean(testResult?.ok),
      dsn: isCsv ? undefined : buildDsn(),
      discoveredTables,
    });
    setName('');
    setHost('');
    setDatabaseName('');
    setPassword('');
    setCsvFileName('');
    setUriText('');
    setDiscoveredTables([]);
    setTestResult(null);
    onClose();
  };

  return (
    <div className="fixed inset-0 z-[100000] flex items-center justify-center p-4">
      <div
        className="absolute inset-0 bg-black/55 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <div
        ref={modalRef}
        tabIndex={-1}
        data-testid="create-db-modal"
        role="dialog"
        aria-modal="true"
        aria-label="接入数据源"
        className="border-border-light bg-[rgb(var(--surface-popover))] relative z-10 flex max-h-[88vh] w-[620px] max-w-[94vw] flex-col overflow-hidden rounded-2xl border shadow-2xl"
      >
        {/* Header */}
        <div className="border-border-light flex shrink-0 items-center justify-between border-b px-5 py-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#60A5FA]/15 text-[#60A5FA]">
              <Database className="h-4 w-4" />
            </span>
            <h3 className="text-text-primary text-sm font-semibold">接入数据源</h3>
          </div>
          <button
            type="button"
            data-testid="create-db-close"
            onClick={onClose}
            className="text-text-secondary hover:bg-surface-hover hover:text-text-primary rounded-lg p-1.5"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Guided Form Body */}
        <div className="flex-1 space-y-5 overflow-y-auto px-5 py-5 text-xs">
          {/* Step 1: Visual Engine Selector Cards */}
          <div>
            <label className="text-text-primary mb-2 block font-medium">1. 选择数据源类型</label>
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
              {ENGINE_CARDS.map((card) => {
                const active = engine === card.id;
                return (
                  <button
                    key={card.id}
                    type="button"
                    data-testid={`db-engine-card-${card.id}`}
                    onClick={() => handleSelectEngine(card.id)}
                    className={cn(
                      'flex flex-col items-start rounded-xl border p-3 text-left transition-colors',
                      active
                        ? 'border-[#60A5FA]/60 bg-[#60A5FA]/12'
                        : 'border-border-light bg-surface-primary/40 hover:bg-surface-hover/50',
                    )}
                  >
                    {card.id === 'CSV 托管表' ? (
                      <FileSpreadsheet
                        className={cn(
                          'mb-1.5 h-4 w-4',
                          active ? 'text-[#60A5FA]' : 'text-text-secondary',
                        )}
                      />
                    ) : (
                      <Database
                        className={cn(
                          'mb-1.5 h-4 w-4',
                          active ? 'text-[#60A5FA]' : 'text-text-secondary',
                        )}
                      />
                    )}
                    <div className="text-text-primary font-semibold">{card.label}</div>
                    <div className="text-text-tertiary mt-0.5 text-[11px]">{card.hint}</div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Step 2: Structured Connection Form or URI Paste */}
          <div className="border-border-light/60 space-y-3 border-t pt-4">
            <div className="flex items-center justify-between gap-2">
              <label className="text-text-primary font-medium">2. 填写连接信息</label>
              {!isCsv && (
                <div className="border-border-light bg-surface-primary/70 inline-flex rounded-lg border p-0.5 text-[11px]">
                  <button
                    type="button"
                    data-testid="db-mode-form"
                    onClick={() => setInputMode('form')}
                    className={cn(
                      'rounded-md px-2.5 py-1 transition-colors',
                      inputMode === 'form'
                        ? 'bg-surface-hover text-text-primary font-medium'
                        : 'text-text-secondary hover:text-text-primary',
                    )}
                  >
                    分项填写
                  </button>
                  <button
                    type="button"
                    data-testid="db-mode-uri"
                    onClick={() => setInputMode('uri')}
                    className={cn(
                      'inline-flex items-center gap-1 rounded-md px-2.5 py-1 transition-colors',
                      inputMode === 'uri'
                        ? 'bg-surface-hover text-text-primary font-medium'
                        : 'text-text-secondary hover:text-text-primary',
                    )}
                  >
                    <Link2 className="h-3 w-3" />
                    <span>连接串 URI</span>
                  </button>
                </div>
              )}
            </div>

            {!isCsv && inputMode === 'uri' ? (
              <div className="border-border-light bg-surface-primary/35 space-y-2.5 rounded-xl border p-3.5">
                <div className="text-text-secondary">
                  粘贴数据库连接串，自动拆分主机、端口、库名与凭证
                </div>
                <textarea
                  rows={2}
                  data-testid="create-db-uri-input"
                  value={uriText}
                  onChange={(e) => setUriText(e.target.value)}
                  placeholder={activeEngineMeta.uriExample}
                  className="border-border-light bg-surface-primary text-text-primary placeholder:text-text-tertiary w-full resize-none rounded-xl border px-3 py-2 font-mono text-xs focus:border-[#60A5FA]/60 focus:outline-none"
                />
                <div className="flex items-center justify-end">
                  <button
                    type="button"
                    data-testid="create-db-uri-parse"
                    onClick={handleParseUri}
                    className="rounded-lg bg-[#60A5FA]/15 px-3 py-1.5 text-xs font-medium text-[#60A5FA] transition-colors hover:bg-[#60A5FA]/25"
                  >
                    解析并填充表单
                  </button>
                </div>
              </div>
            ) : (
              <>
                <div>
                  <label className="text-text-secondary mb-1 block">
                    显示名称 <span className="text-rose-400">*</span>
                  </label>
                  <input
                    type="text"
                    data-testid="create-db-name"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder={isCsv ? '例如：2026 销售月度台账' : '例如：订单业务只读库'}
                    className="border-border-light bg-surface-primary text-text-primary placeholder:text-text-tertiary h-9 w-full rounded-xl border px-3 text-xs focus:border-[#60A5FA]/60 focus:outline-none"
                  />
                </div>

                {isCsv ? (
                  <div className="border-border-medium bg-surface-primary/40 space-y-2.5 rounded-xl border border-dashed p-4">
                    <div className="flex items-center justify-between gap-2">
                      <div className="text-text-secondary flex items-center gap-2">
                        <Upload className="h-4 w-4 text-[#60A5FA]" />
                        <span>选择或输入本地 CSV / Excel 文件</span>
                      </div>
                      <label className="border-border-light bg-surface-secondary hover:bg-surface-hover text-text-primary cursor-pointer rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors">
                        选择文件
                        <input
                          type="file"
                          accept=".csv,.xlsx,.xls"
                          className="hidden"
                          onChange={(e) => {
                            const file = e.target.files?.[0];
                            if (!file) return;
                            setCsvFileName(file.name);
                            if (!name.trim()) {
                              setName(file.name.replace(/\.[^/.]+$/, ''));
                            }
                            setTestResult(null);
                          }}
                        />
                      </label>
                    </div>
                    <input
                      type="text"
                      data-testid="create-db-csv-input"
                      value={csvFileName}
                      onChange={(e) => setCsvFileName(e.target.value)}
                      placeholder="例如：sales_2026_q4.csv"
                      className="border-border-light bg-surface-primary text-text-primary placeholder:text-text-tertiary h-9 w-full rounded-xl border px-3 font-mono text-xs focus:border-[#60A5FA]/60 focus:outline-none"
                    />
                  </div>
                ) : (
                  <>
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_110px]">
                      <div>
                        <label className="text-text-secondary mb-1 block">
                          主机地址 (Host) <span className="text-rose-400">*</span>
                        </label>
                        <input
                          type="text"
                          data-testid="create-db-host"
                          value={host}
                          onChange={(e) => {
                            setHost(e.target.value);
                            setTestResult(null);
                          }}
                          placeholder="127.0.0.1 或 db.internal.company.com"
                          className="border-border-light bg-surface-primary text-text-primary placeholder:text-text-tertiary h-9 w-full rounded-xl border px-3 font-mono text-xs focus:border-[#60A5FA]/60 focus:outline-none"
                        />
                      </div>
                      <div>
                        <label className="text-text-secondary mb-1 block">端口 (Port)</label>
                        <input
                          type="text"
                          data-testid="create-db-port"
                          value={port}
                          onChange={(e) => {
                            setPort(e.target.value);
                            setTestResult(null);
                          }}
                          className="border-border-light bg-surface-primary text-text-primary h-9 w-full rounded-xl border px-3 font-mono text-xs focus:border-[#60A5FA]/60 focus:outline-none"
                        />
                      </div>
                    </div>

                    <div>
                      <label className="text-text-secondary mb-1 block">
                        数据库名 (Database) <span className="text-rose-400">*</span>
                      </label>
                      <input
                        type="text"
                        data-testid="create-db-database"
                        value={databaseName}
                        onChange={(e) => {
                          setDatabaseName(e.target.value);
                          setTestResult(null);
                        }}
                        placeholder="例如：vector_prod 或 Rfam"
                        className="border-border-light bg-surface-primary text-text-primary placeholder:text-text-tertiary h-9 w-full rounded-xl border px-3 font-mono text-xs focus:border-[#60A5FA]/60 focus:outline-none"
                      />
                    </div>

                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <div>
                        <label className="text-text-secondary mb-1 block">只读账号 (Username)</label>
                        <input
                          type="text"
                          data-testid="create-db-username"
                          value={username}
                          onChange={(e) => {
                            setUsername(e.target.value);
                            setTestResult(null);
                          }}
                          className="border-border-light bg-surface-primary text-text-primary h-9 w-full rounded-xl border px-3 font-mono text-xs focus:border-[#60A5FA]/60 focus:outline-none"
                        />
                      </div>
                      <div>
                        <label className="text-text-secondary mb-1 block">密码 (Password)</label>
                        <div className="border-border-light bg-surface-primary flex h-9 items-center rounded-xl border px-3 focus-within:border-[#60A5FA]/60">
                          <input
                            type={showPwd ? 'text' : 'password'}
                            data-testid="create-db-password"
                            value={password}
                            onChange={(e) => {
                              setPassword(e.target.value);
                              setTestResult(null);
                            }}
                            placeholder="留空表示无密码"
                            className="text-text-primary placeholder:text-text-tertiary w-full bg-transparent font-mono text-xs focus:outline-none"
                          />
                          <button
                            type="button"
                            onClick={() => setShowPwd((v) => !v)}
                            className="text-text-tertiary hover:text-text-primary ml-1.5"
                          >
                            {showPwd ? (
                              <EyeOff className="h-3.5 w-3.5" />
                            ) : (
                              <Eye className="h-3.5 w-3.5" />
                            )}
                          </button>
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                      <label className="inline-flex cursor-pointer items-center gap-2">
                        <DarkCheckbox accent="blue" checked={useSsl} onChange={setUseSsl} />
                        <span className="text-text-primary">SSL 加密连接</span>
                      </label>

                      <div className="flex items-center gap-2">
                        <span className="text-text-secondary">同步模式</span>
                        <DarkSelect
                          value={syncMode}
                          align="right"
                          options={SYNC_OPTIONS}
                          onChange={(v) => setSyncMode(v as SyncMode)}
                        />
                      </div>
                    </div>
                  </>
                )}
              </>
            )}

            {/* Real Backend Connection Test Feedback */}
            {testResult && (
              <div
                data-testid="create-db-test-result"
                className={cn(
                  'flex items-start gap-2 rounded-xl border px-3.5 py-2.5 text-xs leading-relaxed',
                  testResult.ok
                    ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                    : 'border-rose-500/35 bg-rose-500/10 text-rose-300',
                )}
              >
                {testResult.ok ? (
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                ) : (
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                )}
                <span className="break-all">{testResult.text}</span>
              </div>
            )}
          </div>
        </div>

        {/* Footer */}
        <div className="border-border-light flex shrink-0 items-center justify-between gap-3 border-t px-5 py-3.5">
          <button
            type="button"
            data-testid="create-db-test-btn"
            onClick={handleTestConnection}
            disabled={testing || (!isCsv && inputMode === 'uri')}
            className="border-border-medium bg-surface-primary/80 hover:bg-surface-hover text-text-primary inline-flex h-9 items-center gap-1.5 rounded-xl border px-3.5 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40"
          >
            {testing ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-[#60A5FA]" />
            ) : (
              <Wifi className="h-3.5 w-3.5 text-[#60A5FA]" />
            )}
            <span>{testing ? '真实探测中…' : '测试连接'}</span>
          </button>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="text-text-secondary hover:text-text-primary rounded-xl px-3.5 py-2 text-xs font-medium"
            >
              取消
            </button>
            <button
              type="button"
              data-testid="create-db-submit"
              disabled={!canSubmit}
              onClick={handleSubmit}
              className="bg-text-primary text-surface-canvas rounded-xl px-4 py-2 text-xs font-semibold transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
            >
              确认接入
            </button>
          </div>
        </div>
      </div>
    </div>
  );
});

CreateDbModal.displayName = 'CreateDbModal';
