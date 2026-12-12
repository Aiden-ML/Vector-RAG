import { memo, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  Edit3,
  FileText,
  Globe,
  HardDrive,
  Layers,
  Loader2,
  MapPin,
  Merge,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Scissors,
  Search,
  Settings2,
  Shield,
  Sparkles,
  Tag,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import type {
  ChunkStrategy,
  DocPipelineStage,
  KnowledgeBaseAsset,
  KnowledgeChunk,
  KnowledgeDocument,
  RetrievalMode,
} from './types';
import { AVAILABLE_PROJECTS, AVAILABLE_SUBAGENTS } from './data';
import { DarkCheckbox } from './Controls';
import { vectorApi } from '~/services/vectorApi';
import { cn } from '~/utils';

export type KbSubTab = 'docs' | 'chunking' | 'recall' | 'permissions';

interface KnowledgeBaseViewProps {
  knowledgeBases: KnowledgeBaseAsset[];
  selectedKbId: string;
  initialSubTab?: KbSubTab;
  initialInspectDocId?: string | null;
  onSelectKb: (id: string) => void;
  onUpdateKb: (kbId: string, updater: (kb: KnowledgeBaseAsset) => KnowledgeBaseAsset) => void;
  onDeleteKb: (kbId: string) => void;
  onOpenCreateKb: () => void;
  onRefreshBackend?: () => Promise<void>;
}

const STRATEGY_LABELS: Record<ChunkStrategy, string> = {
  fixed_overlap: '固定长度 + 重叠',
  heading_paragraph: '按标题 / 段落结构',
  semantic: '语义自适应切分',
};

const ROLE_PERMISSIONS_DEFAULT = [
  { role: '管理员', canRead: true, canWrite: true, canDelete: true },
  { role: '研发成员', canRead: true, canWrite: true, canDelete: false },
  { role: '访客 / 只读', canRead: true, canWrite: false, canDelete: false },
];

function getDocumentStages(doc: KnowledgeDocument): DocPipelineStage[] {
  if (doc.pipelineStages && doc.pipelineStages.length > 0) {
    return doc.pipelineStages;
  }
  if (doc.status === 'deleting') {
    return [
      { key: 'detach', label: '摘除路由', status: 'done' },
      { key: 'purge_vector', label: '清理向量', status: 'running' },
      { key: 'remove_file', label: '删除原文件', status: 'pending' },
    ];
  }
  if (doc.status === 'ready') {
    return [
      { key: 'upload', label: '文件上传', status: 'done', detail: doc.sizeLabel },
      { key: 'parse', label: '文档解析', status: 'done' },
      { key: 'chunk', label: '切片分块', status: 'done' },
      { key: 'embed', label: '向量写入', status: 'done' },
    ];
  }
  if (doc.status === 'failed') {
    return [
      { key: 'upload', label: '文件上传', status: 'done' },
      {
        key: 'parse',
        label: '文档解析',
        status: 'failed',
        errorLocation: doc.errorLocation ?? '未知位置',
        errorReason: doc.errorMessage ?? '解析中断',
      },
      { key: 'chunk', label: '切片分块', status: 'pending' },
      { key: 'embed', label: '向量写入', status: 'pending' },
    ];
  }
  return [
    { key: 'upload', label: '文件上传', status: 'done' },
    { key: 'parse', label: '文档解析', status: 'running' },
    { key: 'chunk', label: '切片分块', status: 'pending' },
    { key: 'embed', label: '向量写入', status: 'pending' },
  ];
}

function getActiveStageLabel(doc: KnowledgeDocument): string {
  const stages = getDocumentStages(doc);
  const running = stages.find((s) => s.status === 'running');
  if (running) return running.label;
  const failed = stages.find((s) => s.status === 'failed');
  if (failed) return `${failed.label}失败`;
  return doc.status === 'deleting' ? '清理中' : '处理中';
}

const KnowledgeBaseView = memo(function KnowledgeBaseView({
  knowledgeBases,
  selectedKbId,
  initialSubTab = 'docs',
  initialInspectDocId = null,
  onSelectKb,
  onUpdateKb,
  onDeleteKb,
  onOpenCreateKb,
  onRefreshBackend,
}: KnowledgeBaseViewProps) {
  const [subTab, setSubTab] = useState<KbSubTab>(initialSubTab);
  const [kbSearch, setKbSearch] = useState('');
  const [docSearch, setDocSearch] = useState('');
  const [docFilter, setDocFilter] = useState<'all' | 'failed'>('all');
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);

  // Chunk Inspector (for ready docs) vs Task/Recovery Drawer (for processing/failed docs)
  const [inspectDocId, setInspectDocId] = useState<string | null>(null);
  const [taskDrawerDocId, setTaskDrawerDocId] = useState<string | null>(null);

  const [editingChunkId, setEditingChunkId] = useState<string | null>(null);
  const [chunkDraft, setChunkDraft] = useState('');
  const [showUploadModal, setShowUploadModal] = useState(false);
  const [uploadName, setUploadName] = useState('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadFiles, setUploadFiles] = useState<File[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadType, setUploadType] = useState<KnowledgeDocument['fileType']>('pdf');
  const [uploadSimulateError, setUploadSimulateError] = useState(false);

  // Real recall sandbox state (KB-04)
  const [recallLoading, setRecallLoading] = useState(false);
  const [recallError, setRecallError] = useState<string | null>(null);
  const [realRecallHits, setRealRecallHits] = useState<
    Array<{ docName: string; chunk: KnowledgeChunk; score: number }>
  >([]);
  const [reindexing, setReindexing] = useState(false);

  // Error recovery state inside slide-over drawer
  const [fixDraftText, setFixDraftText] = useState('');
  const [fixSkipFailedPage, setFixSkipFailedPage] = useState(true);
  const [fixAutoSplitLong, setFixAutoSplitLong] = useState(true);

  // KB settings & permissions state
  const [editKbName, setEditKbName] = useState('');
  const [editKbDomain, setEditKbDomain] = useState('');
  const [newMetaKey, setNewMetaKey] = useState('');
  const [newMetaVal, setNewMetaVal] = useState('');
  const [visibility, setVisibility] = useState<'private' | 'projects' | 'org'>('projects');
  const [roleMatrix, setRoleMatrix] = useState(ROLE_PERMISSIONS_DEFAULT);

  // Recall sandbox state
  const [recallQuery, setRecallQuery] = useState('RRF 融合重排的 k 参数以及灰度停用怎么工作？');
  const [recallMode, setRecallMode] = useState<RetrievalMode>('hybrid_rerank');
  const [recallRan, setRecallRan] = useState(true);

  const timersRef = useRef<number[]>([]);

  useEffect(() => {
    return () => {
      timersRef.current.forEach((id) => window.clearTimeout(id));
      timersRef.current = [];
    };
  }, []);

  useEffect(() => {
    setSubTab(initialSubTab);
  }, [initialSubTab]);

  const activeKb = useMemo(
    () => (selectedKbId ? knowledgeBases.find((k) => k.id === selectedKbId) ?? null : null),
    [knowledgeBases, selectedKbId],
  );

  // Route initialInspectDocId smartly: failed/parsing opens Task Recovery Drawer; ready opens Chunk Editor
  useEffect(() => {
    if (!initialInspectDocId || !activeKb) return;
    const hit = activeKb.documents.find((d) => d.id === initialInspectDocId);
    if (!hit) return;
    if (hit.status === 'failed' || hit.status === 'parsing') {
      setTaskDrawerDocId(hit.id);
      setInspectDocId(null);
    } else {
      setInspectDocId(hit.id);
      setTaskDrawerDocId(null);
    }
  }, [initialInspectDocId, activeKb?.id]);

  useEffect(() => {
    if (activeKb) {
      setEditKbName(activeKb.name);
      setEditKbDomain(activeKb.domain);
      setSelectedDocIds([]);
    }
  }, [activeKb?.id]);

  const inspectedDoc = useMemo(
    () => activeKb?.documents.find((d) => d.id === inspectDocId) ?? null,
    [activeKb, inspectDocId],
  );

  const taskDrawerDoc = useMemo(
    () => activeKb?.documents.find((d) => d.id === taskDrawerDocId) ?? null,
    [activeKb, taskDrawerDocId],
  );

  useEffect(() => {
    if (taskDrawerDoc) {
      setFixDraftText(taskDrawerDoc.rawText);
    }
  }, [taskDrawerDoc?.id]);

  // Hydrate real document lineage & parent chunks when inspecting a ready document (KB-03)
  useEffect(() => {
    if (!activeKb || !inspectedDoc) return;
    if (inspectedDoc.rawText && inspectedDoc.chunks.length > 0) return;
    let cancelled = false;
    void (async () => {
      try {
        const lineage = await vectorApi.getDocLineage(inspectedDoc.id);
        if (cancelled) return;
        const parentTexts: string[] = [];
        const chunks: KnowledgeChunk[] = [];
        const rawParents = (lineage as unknown as {
          parent_chunks?: Array<{ id?: string; chunk_id?: string; content?: string; text?: string; section?: string; tokens?: number }>;
          chunks?: Array<{ id?: string; chunk_id?: string; content?: string; text?: string; section?: string; tokens?: number }>;
          raw_text?: string;
        });
        const list = rawParents.parent_chunks || rawParents.chunks || [];
        if (Array.isArray(list) && list.length > 0) {
          list.forEach((item, idx) => {
            const text = item.content || item.text || '';
            if (text) parentTexts.push(text);
            chunks.push({
              id: item.id || item.chunk_id || `chunk-${inspectedDoc.id}-${idx + 1}`,
              index: idx + 1,
              section: item.section || `分段 ${idx + 1}`,
              content: text,
              tokens: item.tokens || Math.max(10, Math.round(text.length * 0.7)),
              vectorReady: true,
              enabled: true,
            });
          });
        } else {
          // Try fetching via RAG search scoped to this source as fallback for published content
          const versions = await vectorApi.listDocVersions(inspectedDoc.id).catch(() => []);
          const activeVer = versions.find((v) => v.status === 'published') || versions[0];
          const fallbackText =
            rawParents.raw_text ||
            (activeVer
              ? `文档：${inspectedDoc.name}\n版本：v${activeVer.version} (${activeVer.status})\n状态：已发布并完成向量索引`
              : '');
          if (fallbackText) {
            parentTexts.push(fallbackText);
            chunks.push({
              id: `ver-${inspectedDoc.id}`,
              index: 1,
              section: activeVer ? `v${activeVer.version}` : '已发布版本',
              content: fallbackText,
              tokens: Math.max(10, Math.round(fallbackText.length * 0.7)),
              vectorReady: true,
              enabled: true,
            });
          }
        }
        if (parentTexts.length > 0 || chunks.length > 0) {
          onUpdateKb(activeKb.id, (kb) => ({
            ...kb,
            documents: kb.documents.map((d) =>
              d.id === inspectedDoc.id
                ? {
                    ...d,
                    rawText: rawParents.raw_text || parentTexts.join('\n\n'),
                    chunks,
                    chunkCount: chunks.length,
                  }
                : d,
            ),
          }));
        }
      } catch {
        // ignore lineage fetch error
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeKb?.id, inspectedDoc?.id]);

  const overviewStats = useMemo(() => {
    const allDocs = knowledgeBases.flatMap((kb) => kb.documents);
    const readyDocs = allDocs.filter((d) => d.status === 'ready').length;
    const failedDocs = allDocs.filter((d) => d.status === 'failed').length;
    const processingDocs = allDocs.filter((d) => d.status === 'parsing' || d.status === 'queued').length;
    const readyPct = allDocs.length > 0 ? Math.round((readyDocs / allDocs.length) * 100) : 100;
    return {
      kbCount: knowledgeBases.length,
      docCount: allDocs.length,
      readyDocs,
      failedDocs,
      processingDocs,
      readyPct,
    };
  }, [knowledgeBases]);

  const filteredKbs = useMemo(() => {
    const q = kbSearch.trim().toLowerCase();
    if (!q) return knowledgeBases;
    return knowledgeBases.filter(
      (kb) =>
        kb.name.toLowerCase().includes(q) ||
        kb.domain.toLowerCase().includes(q) ||
        kb.embeddingModel.toLowerCase().includes(q),
    );
  }, [knowledgeBases, kbSearch]);

  const filteredDocs = useMemo(() => {
    if (!activeKb) return [];
    const q = docSearch.trim().toLowerCase();
    return activeKb.documents.filter((d) => {
      if (docFilter === 'failed' && d.status !== 'failed') return false;
      if (!q) return true;
      return d.name.toLowerCase().includes(q);
    });
  }, [activeKb, docSearch, docFilter]);

  const handleRunRecall = async () => {
    if (!activeKb || !recallQuery.trim()) return;
    setRecallLoading(true);
    setRecallError(null);
    setRecallRan(true);
    try {
      const apiMode =
        recallMode === 'vector' ? 'dense' : recallMode === 'bm25' ? 'sparse' : 'hybrid';
      const res = await vectorApi.searchRag({
        query: recallQuery.trim(),
        source_ids: [activeKb.id],
        mode: apiMode,
        top_k: 6,
      });
      const hits = (res.hits || []).map((h, idx) => ({
        docName: h.file_path || h.doc_id || '文档片段',
        score: typeof h.score === 'number' ? h.score : 0,
        chunk: {
          id: h.chunk_id || `hit-${idx}`,
          index: idx + 1,
          section: h.version ? `v${h.version}` : undefined,
          content: h.content || h.parent_content || '',
          tokens: Math.max(10, Math.round((h.content || '').length * 0.7)),
          vectorReady: true,
          enabled: true,
        },
      }));
      setRealRecallHits(hits);
    } catch (err) {
      setRealRecallHits([]);
      setRecallError(err instanceof Error ? err.message : '召回检索请求失败');
    } finally {
      setRecallLoading(false);
    }
  };

  const recallResults = realRecallHits;

  const scheduleStep = (fn: () => void, delayMs: number) => {
    const id = window.setTimeout(fn, delayMs);
    timersRef.current.push(id);
  };

  const runIngestPipeline = (
    kbId: string,
    docId: string,
    startStageIdx: number,
    options?: {
      simulateFailAtChunk?: boolean;
      patchedRawText?: string;
      chunkStrategyLabel?: string;
      vectorDim?: number;
    },
  ) => {
    const stageDefs: Array<{
      key: DocPipelineStage['key'];
      label: string;
      progress: number;
      detail: string;
    }> = [
      { key: 'upload', label: '文件上传', progress: 18, detail: '校验通过' },
      { key: 'parse', label: '文档解析', progress: 48, detail: '正文提取完成' },
      { key: 'chunk', label: '切片分块', progress: 76, detail: '切分完成' },
      { key: 'embed', label: '向量写入', progress: 95, detail: '索引已写入' },
    ];

    const buildStagesAt = (runningIdx: number, failedIdx?: number): DocPipelineStage[] =>
      stageDefs.map((s, idx) => {
        if (failedIdx !== undefined && idx === failedIdx) {
          return {
            key: s.key,
            label: s.label,
            status: 'failed',
            errorLocation: '第 3 节 · 超长代码块 (1,480 tok)',
            errorReason: '超出单切片 Token 上限，前 2 节解析结果已保留',
          };
        }
        if (idx < runningIdx) return { key: s.key, label: s.label, status: 'done', detail: s.detail };
        if (idx === runningIdx) return { key: s.key, label: s.label, status: 'running' };
        return { key: s.key, label: s.label, status: 'pending' };
      });

    const effectiveStart = Math.max(0, Math.min(startStageIdx, stageDefs.length - 1));
    let elapsed = 0;

    for (let idx = effectiveStart; idx < stageDefs.length; idx++) {
      const stepIdx = idx;
      const delay = elapsed;
      scheduleStep(() => {
        onUpdateKb(kbId, (kb) => ({
          ...kb,
          documents: kb.documents.map((d) =>
            d.id === docId
              ? {
                  ...d,
                  status: 'parsing',
                  pipelineMode: 'ingest',
                  progress: stageDefs[stepIdx].progress,
                  errorMessage: undefined,
                  errorLocation: undefined,
                  failedStageKey: undefined,
                  rawText: options?.patchedRawText ?? d.rawText,
                  pipelineStages: buildStagesAt(stepIdx),
                }
              : d,
          ),
        }));
      }, delay);

      if (options?.simulateFailAtChunk && stepIdx === 2) {
        scheduleStep(() => {
          onUpdateKb(kbId, (kb) => ({
            ...kb,
            documents: kb.documents.map((d) =>
              d.id === docId
                ? {
                    ...d,
                    status: 'failed',
                    pipelineMode: 'ingest',
                    progress: 62,
                    enabled: false,
                    failedStageKey: 'chunk',
                    errorLocation: '第 3 节 · 超长代码块',
                    errorMessage: '超出单切片 Token 上限，前 2 节已缓存',
                    pipelineStages: buildStagesAt(2, 2),
                    rawText: `# ${d.name}\n\n[第 1-2 节已解析完成]\n\n[第 3 节异常：检测到超长代码块，可勾选“自动拆分超长切片”或修订后点击“从断点继续”]`,
                  }
                : d,
            ),
          }));
        }, delay + 520);
        return;
      }

      elapsed += 500;
    }

    scheduleStep(() => {
      onUpdateKb(kbId, (kb) => ({
        ...kb,
        documents: kb.documents.map((d) => {
          if (d.id !== docId) return d;
          const baseText = (options?.patchedRawText ?? d.rawText).trim();
          const finalChunks: KnowledgeChunk[] =
            d.chunks.length > 0 && startStageIdx > 2
              ? d.chunks
              : [
                  {
                    id: `chk-${Date.now()}-1`,
                    index: 1,
                    section: '核心摘要',
                    content:
                      baseText.slice(0, 140) ||
                      `${d.name} 已完成 ${options?.chunkStrategyLabel ?? '语义'} 切分并写入 ${options?.vectorDim ?? 1024}d 向量索引。`,
                    tokens: 68,
                    vectorReady: true,
                    enabled: true,
                  },
                  {
                    id: `chk-${Date.now()}-2`,
                    index: 2,
                    section: '正文索引',
                    content: `${d.name} 已完成解析与向量化，可直接在召回测试中检索。`,
                    tokens: 62,
                    vectorReady: true,
                    enabled: true,
                  },
                ];
          return {
            ...d,
            status: 'ready',
            pipelineMode: 'ingest',
            progress: 100,
            enabled: true,
            errorMessage: undefined,
            errorLocation: undefined,
            failedStageKey: undefined,
            chunkCount: finalChunks.length,
            updatedAt: '刚刚',
            chunks: finalChunks,
            pipelineStages: stageDefs.map((s) => ({
              key: s.key,
              label: s.label,
              status: 'done',
              detail: s.detail,
            })),
          };
        }),
      }));
    }, elapsed + 400);
  };

  const handleAddUpload = async () => {
    if (!activeKb) return;
    if (uploadType === 'web') {
      setUploadError('当前后端暂不支持直接抓取网页 URL，请将网页内容保存为 Markdown/PDF 文件后上传');
      return;
    }
    const filesToUpload = uploadFiles.length > 0 ? uploadFiles : uploadFile ? [uploadFile] : [];
    if (filesToUpload.length === 0) {
      setUploadError('请先选择真实的本地文件后再上传（不允许仅输入文件名）');
      return;
    }
    setUploading(true);
    setUploadError(null);
    try {
      for (const file of filesToUpload) {
        await vectorApi.uploadDocument(activeKb.id, file, {
          file_path: file.name,
        });
      }
      setUploadName('');
      setUploadFile(null);
      setUploadFiles([]);
      setUploadSimulateError(false);
      setShowUploadModal(false);
      if (onRefreshBackend) {
        await onRefreshBackend();
      }
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : '文档上传失败，请检查后端服务状态');
    } finally {
      setUploading(false);
    }
  };

  const handleDeleteDoc = async (docId: string) => {
    if (!activeKb) return;
    if (inspectDocId === docId) setInspectDocId(null);
    if (taskDrawerDocId === docId) setTaskDrawerDocId(null);
    try {
      await vectorApi.deleteDocument(docId);
      setSelectedDocIds((prev) => prev.filter((id) => id !== docId));
      onUpdateKb(activeKb.id, (kb) => ({
        ...kb,
        documents: kb.documents.filter((d) => d.id !== docId),
      }));
      if (onRefreshBackend) {
        await onRefreshBackend();
      }
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : '删除文档失败');
    }
  };

  const handleResumeDoc = async (doc: KnowledgeDocument, _patchedRawText?: string) => {
    if (!activeKb) return;
    try {
      await vectorApi.rebuildDocument(doc.id);
      if (onRefreshBackend) {
        await onRefreshBackend();
      }
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : '重试解析任务失败');
    }
  };

  const handleRestartDoc = async (doc: KnowledgeDocument, _patchedRawText?: string) => {
    if (!activeKb) return;
    try {
      await vectorApi.rebuildDocument(doc.id);
      if (onRefreshBackend) {
        await onRefreshBackend();
      }
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : '重新解析任务失败');
    }
  };

  const handleReindexAll = async () => {
    if (!activeKb || reindexing) return;
    setReindexing(true);
    try {
      await vectorApi.updateSource(activeKb.id, {
        name: activeKb.name,
        config: {
          domain: activeKb.domain,
          description: activeKb.description,
          chunk_size: Math.max(256, activeKb.chunkSize),
          chunk_overlap: Math.max(0, activeKb.chunkOverlap),
          chunk_strategy: activeKb.chunkStrategy,
          enable_ocr: activeKb.enableOcr,
          table_to_markdown: activeKb.tableToMarkdown,
          default_retrieval: activeKb.defaultRetrieval,
        },
      });
      for (const doc of activeKb.documents) {
        await vectorApi.rebuildDocument(doc.id).catch(() => undefined);
      }
      onUpdateKb(activeKb.id, (kb) => ({ ...kb, needsReindex: false }));
      if (onRefreshBackend) {
        await onRefreshBackend();
      }
    } finally {
      setReindexing(false);
    }
  };

  const handleSaveChunkEdit = (docId: string, chunkId: string) => {
    if (!activeKb) return;
    const text = chunkDraft.trim();
    if (!text) return;
    onUpdateKb(activeKb.id, (kb) => ({
      ...kb,
      documents: kb.documents.map((d) =>
        d.id === docId
          ? {
              ...d,
              updatedAt: '刚刚',
              chunks: d.chunks.map((c) =>
                c.id === chunkId
                  ? { ...c, content: text, tokens: Math.max(10, Math.round(text.length * 0.9)) }
                  : c,
              ),
            }
          : d,
      ),
    }));
    setEditingChunkId(null);
  };

  const handleSplitChunk = (docId: string, chunkId: string) => {
    if (!activeKb) return;
    onUpdateKb(activeKb.id, (kb) => ({
      ...kb,
      documents: kb.documents.map((d) => {
        if (d.id !== docId) return d;
        const idx = d.chunks.findIndex((c) => c.id === chunkId);
        if (idx < 0) return d;
        const target = d.chunks[idx];
        const mid = Math.max(10, Math.floor(target.content.length / 2));
        const nextChunks = [
          ...d.chunks.slice(0, idx),
          { ...target, content: target.content.slice(0, mid).trim(), tokens: Math.max(8, Math.round(mid * 0.9)) },
          {
            id: `chk-split-${Date.now()}`,
            index: target.index + 1,
            section: `${target.section ?? '段落'} (续)`,
            content: target.content.slice(mid).trim() || target.content,
            tokens: Math.max(8, Math.round((target.content.length - mid) * 0.9)),
            vectorReady: true,
            enabled: true,
          },
          ...d.chunks.slice(idx + 1),
        ].map((c, i) => ({ ...c, index: i + 1 }));
        return { ...d, chunkCount: nextChunks.length, chunks: nextChunks };
      }),
    }));
  };

  const handleMergeChunkNext = (docId: string, chunkId: string) => {
    if (!activeKb) return;
    onUpdateKb(activeKb.id, (kb) => ({
      ...kb,
      documents: kb.documents.map((d) => {
        if (d.id !== docId) return d;
        const idx = d.chunks.findIndex((c) => c.id === chunkId);
        if (idx < 0 || idx >= d.chunks.length - 1) return d;
        const nextChunks = [
          ...d.chunks.slice(0, idx),
          {
            ...d.chunks[idx],
            content: `${d.chunks[idx].content}\n${d.chunks[idx + 1].content}`,
            tokens: d.chunks[idx].tokens + d.chunks[idx + 1].tokens,
          },
          ...d.chunks.slice(idx + 2),
        ].map((c, i) => ({ ...c, index: i + 1 }));
        return { ...d, chunkCount: nextChunks.length, chunks: nextChunks };
      }),
    }));
  };

  const handleDeleteChunk = (docId: string, chunkId: string) => {
    if (!activeKb) return;
    onUpdateKb(activeKb.id, (kb) => ({
      ...kb,
      documents: kb.documents.map((d) => {
        if (d.id !== docId) return d;
        const nextChunks = d.chunks
          .filter((c) => c.id !== chunkId)
          .map((c, i) => ({ ...c, index: i + 1 }));
        return { ...d, chunkCount: nextChunks.length, chunks: nextChunks };
      }),
    }));
  };

  // =========================================================================
  // LEVEL 1: KNOWLEDGE BASE CARD WALL (Dify / RAGFlow pattern — Zero empty left column!)
  // =========================================================================
  if (!activeKb) {
    return (
      <div data-testid="kb-catalog-wall" className="space-y-5">
        {/* Clean Compact Overview Strip */}
        <div className="border-border-light bg-surface-secondary/55 flex flex-wrap items-center justify-between gap-4 rounded-2xl border px-5 py-4">
          <div className="flex flex-wrap items-center gap-8">
            <div>
              <div className="text-text-tertiary text-xs">知识库</div>
              <div className="text-text-primary mt-0.5 font-mono text-2xl font-semibold tabular-nums">
                {overviewStats.kbCount}
              </div>
            </div>
            <div>
              <div className="text-text-tertiary text-xs">文档总数</div>
              <div className="text-text-primary mt-0.5 font-mono text-2xl font-semibold tabular-nums">
                {overviewStats.docCount}
              </div>
            </div>
            <div>
              <div className="text-text-tertiary text-xs">可用文档</div>
              <div className="mt-0.5 font-mono text-2xl font-semibold text-[#6EEDDE] tabular-nums">
                {overviewStats.readyDocs}/{overviewStats.docCount}
              </div>
            </div>
            {overviewStats.failedDocs > 0 && (
              <div>
                <div className="text-text-tertiary text-xs">待处理异常</div>
                <div className="mt-0.5 font-mono text-2xl font-semibold text-rose-400 tabular-nums">
                  {overviewStats.failedDocs}
                </div>
              </div>
            )}
          </div>

          <div className="flex items-center gap-2.5">
            <div className="border-border-light bg-surface-primary/60 flex h-9 items-center gap-1.5 rounded-xl border px-3">
              <Search className="text-text-tertiary h-3.5 w-3.5" />
              <input
                type="text"
                data-testid="kb-wall-search"
                value={kbSearch}
                onChange={(e) => setKbSearch(e.target.value)}
                placeholder="搜索知识库"
                className="text-text-primary placeholder:text-text-tertiary w-44 bg-transparent text-xs focus:outline-none"
              />
            </div>
            <button
              type="button"
              data-testid="kb-create-btn"
              onClick={onOpenCreateKb}
              className="bg-text-primary text-surface-canvas inline-flex h-9 items-center gap-1.5 rounded-xl px-4 text-xs font-medium transition-opacity hover:opacity-90"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>新建知识库</span>
            </button>
          </div>
        </div>

        {/* Scalable Full-Width Card Grid */}
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {filteredKbs.map((kb) => {
            const failedCount = kb.documents.filter((d) => d.status === 'failed').length;
            const parsingCount = kb.documents.filter((d) => d.status === 'parsing').length;
            return (
              <div
                key={kb.id}
                data-testid={`kb-card-${kb.id}`}
                onClick={() => {
                  onSelectKb(kb.id);
                  setInspectDocId(null);
                  setTaskDrawerDocId(null);
                  setSubTab('docs');
                }}
                className="border-border-light bg-surface-secondary/55 group flex cursor-pointer flex-col justify-between rounded-2xl border p-5 transition-colors hover:border-[#6EEDDE]/45"
              >
                <div>
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#6EEDDE]/12 text-[#6EEDDE]">
                        <BookOpen className="h-4.5 w-4.5" />
                      </span>
                      <div className="min-w-0">
                        <h3 className="text-text-primary group-hover:text-[#6EEDDE] truncate text-sm font-semibold transition-colors">
                          {kb.name}
                        </h3>
                        <div className="mt-1 flex items-center gap-2 text-xs">
                          <span className="bg-surface-tertiary text-text-secondary rounded px-1.5 py-0.5 text-[11px]">
                            {kb.domain}
                          </span>
                          <span className="text-text-tertiary font-mono text-[11px]">
                            {kb.embeddingModel}
                          </span>
                        </div>
                      </div>
                    </div>

                    <button
                      type="button"
                      title="删除知识库"
                      data-testid={`kb-delete-${kb.id}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteKb(kb.id);
                      }}
                      className="text-text-tertiary hover:text-rose-400 shrink-0 rounded-lg p-1.5 opacity-0 transition-opacity group-hover:opacity-100"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>

                <div className="border-border-light/50 mt-5 flex items-center justify-between border-t pt-3.5 text-xs">
                  <div className="flex items-center gap-3">
                    <span className="text-text-secondary font-mono tabular-nums">
                      {kb.documents.length} 文档
                    </span>
                    {failedCount > 0 ? (
                      <span className="inline-flex items-center gap-1 text-rose-400">
                        <span className="h-1.5 w-1.5 rounded-full bg-rose-400" />
                        {failedCount} 异常
                      </span>
                    ) : parsingCount > 0 ? (
                      <span className="inline-flex items-center gap-1 text-sky-400">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        处理中
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 text-emerald-400">
                        <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                        正常
                      </span>
                    )}
                  </div>
                  <span className="text-text-secondary group-hover:text-text-primary inline-flex items-center gap-1 font-medium transition-colors">
                    <span>打开</span>
                    <ArrowRight className="h-3.5 w-3.5" />
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  // =========================================================================
  // LEVEL 2: FULL-WIDTH KNOWLEDGE BASE WORKSPACE (Dify Classic Clean Layout)
  // =========================================================================
  return (
    <div data-testid="kb-management-view" className="space-y-4">
      {/* Unified Full-Width KB Header + 4 Clean Tabs */}
      <div className="border-border-light bg-surface-secondary/55 rounded-2xl border">
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              data-testid="kb-back-wall"
              onClick={() => {
                onSelectKb('');
                setInspectDocId(null);
                setTaskDrawerDocId(null);
              }}
              className="text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex h-7 items-center gap-1 rounded-lg px-2 text-xs font-medium"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              <span>知识库列表</span>
            </button>
            <span className="bg-border-light h-4 w-px" />
            <h2 className="text-text-primary text-sm font-semibold">{activeKb.name}</h2>
            <span className="bg-surface-tertiary text-text-secondary rounded px-2 py-0.5 text-xs">
              {activeKb.domain}
            </span>
            <span className="text-text-tertiary font-mono text-xs">
              {activeKb.embeddingModel}
            </span>
          </div>

          <div className="flex items-center gap-2">
            {activeKb.needsReindex && (
              <button
                type="button"
                disabled={reindexing}
                onClick={() => void handleReindexAll()}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 text-xs font-medium text-amber-300 disabled:opacity-50"
              >
                <RefreshCw className={cn('h-3.5 w-3.5', reindexing && 'animate-spin')} />
                <span>{reindexing ? '重建中…' : '应用新分块规则'}</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => setShowUploadModal(true)}
              data-testid="kb-upload-btn"
              className="bg-text-primary text-surface-canvas inline-flex h-8 items-center gap-1.5 rounded-lg px-3.5 text-xs font-medium transition-opacity hover:opacity-90"
            >
              <Upload className="h-3.5 w-3.5" />
              <span>上传文档</span>
            </button>
          </div>
        </div>

        <div className="border-border-light/60 flex flex-wrap items-center gap-1 border-t px-4 py-1.5">
          {(
            [
              { id: 'docs', label: `文档 (${activeKb.documents.length})`, icon: FileText },
              { id: 'recall', label: '召回测试', icon: Sparkles },
              { id: 'chunking', label: '分块与设置', icon: Settings2 },
              { id: 'permissions', label: '权限', icon: Shield },
            ] as const
          ).map((t) => {
            const Icon = t.icon;
            return (
              <button
                key={t.id}
                type="button"
                data-testid={`kb-subtab-${t.id}`}
                onClick={() => {
                  setSubTab(t.id);
                  setInspectDocId(null);
                }}
                className={cn(
                  'inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-medium transition-colors',
                  subTab === t.id
                    ? 'bg-[#6EEDDE]/15 text-[#6EEDDE]'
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

      {/* TAB 1: DOCUMENTS TABLE OR CHUNK INSPECTOR */}
      {subTab === 'docs' &&
        (inspectedDoc ? (
          <div
            data-testid="chunk-inspector-split"
            className="border-border-light bg-surface-secondary/55 rounded-2xl border p-5"
          >
            <div className="border-border-light mb-4 flex flex-wrap items-center justify-between gap-2 border-b pb-3">
              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  data-testid="back-to-doc-list"
                  onClick={() => setInspectDocId(null)}
                  className="text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex h-7 items-center gap-1 rounded-lg px-2 text-xs font-medium"
                >
                  <ArrowLeft className="h-3.5 w-3.5" />
                  <span>返回文档</span>
                </button>
                <span className="bg-border-light h-4 w-px" />
                <span className="text-text-primary text-sm font-semibold">{inspectedDoc.name}</span>
              </div>

              <button
                type="button"
                onClick={() => {
                  setTaskDrawerDocId(inspectedDoc.id);
                  handleRestartDoc(inspectedDoc);
                }}
                className="border-border-light bg-surface-primary/60 text-text-secondary hover:text-text-primary inline-flex h-7 items-center gap-1 rounded-lg border px-2.5 text-xs"
              >
                <RotateCcw className="h-3 w-3" />
                <span>重新解析</span>
              </button>
            </div>

            <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
              <div className="border-border-light bg-surface-primary/40 rounded-xl border p-4">
                <div className="text-text-secondary mb-2.5 text-xs font-semibold">原文</div>
                <pre className="text-text-primary max-h-[30rem] overflow-y-auto font-sans text-xs leading-6 whitespace-pre-wrap">
                  {inspectedDoc.rawText}
                </pre>
              </div>

              <div className="divide-border-light/50 max-h-[32rem] divide-y overflow-y-auto pr-1">
                {inspectedDoc.chunks.map((chunk, idx) => (
                  <div key={chunk.id} data-testid={`chunk-card-${chunk.id}`} className="py-3.5 first:pt-0">
                    <div className="mb-1.5 flex items-center justify-between gap-2 text-xs">
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-semibold text-[#6EEDDE]">#{chunk.index}</span>
                        {chunk.section && (
                          <span className="text-text-primary font-medium">{chunk.section}</span>
                        )}
                      </div>
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          title="编辑"
                          onClick={() => {
                            setEditingChunkId(chunk.id);
                            setChunkDraft(chunk.content);
                          }}
                          className="text-text-secondary hover:text-text-primary rounded p-1"
                        >
                          <Edit3 className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          title="拆分"
                          onClick={() => handleSplitChunk(inspectedDoc.id, chunk.id)}
                          className="text-text-secondary hover:text-text-primary rounded p-1"
                        >
                          <Scissors className="h-3.5 w-3.5" />
                        </button>
                        {idx < inspectedDoc.chunks.length - 1 && (
                          <button
                            type="button"
                            title="合并下一块"
                            onClick={() => handleMergeChunkNext(inspectedDoc.id, chunk.id)}
                            className="text-text-secondary hover:text-text-primary rounded p-1"
                          >
                            <Merge className="h-3.5 w-3.5" />
                          </button>
                        )}
                        <button
                          type="button"
                          title="删除切片"
                          onClick={() => handleDeleteChunk(inspectedDoc.id, chunk.id)}
                          className="text-text-tertiary hover:text-rose-400 rounded p-1"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    {editingChunkId === chunk.id ? (
                      <div className="space-y-2">
                        <textarea
                          value={chunkDraft}
                          onChange={(e) => setChunkDraft(e.target.value)}
                          rows={3}
                          className="border-border-medium bg-surface-primary text-text-primary w-full rounded-lg border p-2 text-xs focus:outline-none"
                        />
                        <div className="flex justify-end gap-1.5">
                          <button
                            type="button"
                            onClick={() => setEditingChunkId(null)}
                            className="text-text-secondary px-2 py-1 text-xs"
                          >
                            取消
                          </button>
                          <button
                            type="button"
                            onClick={() => handleSaveChunkEdit(inspectedDoc.id, chunk.id)}
                            className="bg-text-primary text-surface-canvas rounded-lg px-2.5 py-1 text-xs font-medium"
                          >
                            保存
                          </button>
                        </div>
                      </div>
                    ) : (
                      <p className="text-text-secondary text-xs leading-relaxed">{chunk.content}</p>
                    )}
                  </div>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <div className="border-border-light bg-surface-secondary/55 rounded-2xl border p-5">
            {/* Clean Filter + Batch Bar + Search */}
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setDocFilter('all')}
                  className={cn(
                    'rounded-lg px-2.5 py-1 text-xs font-medium transition-colors',
                    docFilter === 'all'
                      ? 'bg-[#6EEDDE]/15 text-[#6EEDDE]'
                      : 'text-text-secondary hover:bg-surface-hover',
                  )}
                >
                  全部 ({activeKb.documents.length})
                </button>
                <button
                  type="button"
                  onClick={() => setDocFilter('failed')}
                  className={cn(
                    'rounded-lg px-2.5 py-1 text-xs font-medium transition-colors',
                    docFilter === 'failed'
                      ? 'bg-rose-500/15 text-rose-300'
                      : 'text-text-secondary hover:bg-surface-hover',
                  )}
                >
                  异常 ({activeKb.documents.filter((d) => d.status === 'failed').length})
                </button>

                {selectedDocIds.length > 0 && (
                  <div
                    data-testid="kb-batch-bar"
                    className="border-border-light bg-surface-primary/80 ml-2 inline-flex items-center gap-3 rounded-lg border px-3 py-1 text-xs"
                  >
                    <span className="text-text-primary font-medium">
                      已选 {selectedDocIds.length} 篇
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        const ids = [...selectedDocIds];
                        setSelectedDocIds([]);
                        ids.forEach((id) => handleDeleteDoc(id));
                      }}
                      className="text-rose-400 hover:underline"
                    >
                      批量删除
                    </button>
                  </div>
                )}
              </div>

              <div className="border-border-light bg-surface-primary/50 flex h-8 items-center gap-1.5 rounded-lg border px-2.5">
                <Search className="text-text-tertiary h-3.5 w-3.5" />
                <input
                  type="text"
                  data-testid="kb-doc-search"
                  value={docSearch}
                  onChange={(e) => setDocSearch(e.target.value)}
                  placeholder="搜索文档"
                  className="text-text-primary placeholder:text-text-tertiary w-44 bg-transparent text-xs focus:outline-none"
                />
              </div>
            </div>

            {/* Ultra-Clean 4-Column Dify-Style Document Table (NO enable switch, NO noisy stepper rows!) */}
            <div className="max-h-[540px] overflow-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-surface-secondary/95 sticky top-0 z-10 backdrop-blur-sm">
                  <tr className="border-border-light text-text-tertiary border-b">
                    <th className="w-10 py-2.5 pr-2">
                      <DarkCheckbox
                        checked={
                          filteredDocs.length > 0 &&
                          filteredDocs.every((d) => selectedDocIds.includes(d.id))
                        }
                        onChange={(checked) => {
                          const filteredIds = filteredDocs.map((d) => d.id);
                          setSelectedDocIds((prev) =>
                            checked
                              ? Array.from(new Set([...prev, ...filteredIds]))
                              : prev.filter((id) => !filteredIds.includes(id)),
                          );
                        }}
                        ariaLabel="全选文档"
                      />
                    </th>
                    <th className="py-2.5 pr-4 font-medium">文档名称</th>
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">状态</th>
                    <th className="px-3 py-2.5 font-medium whitespace-nowrap">更新时间</th>
                    <th className="py-2.5 pl-3 text-right font-medium whitespace-nowrap">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-border-light/40 divide-y">
                  {filteredDocs.map((doc) => {
                    const checked = selectedDocIds.includes(doc.id);
                    const isProcessing = doc.status === 'parsing' || doc.status === 'deleting';
                    return (
                      <tr
                        key={doc.id}
                        className="hover:bg-surface-hover/40 transition-colors"
                      >
                        <td className="py-3.5 pr-2">
                          <DarkCheckbox
                            testId={`doc-checkbox-${doc.id}`}
                            checked={checked}
                            onChange={(next) =>
                              setSelectedDocIds((prev) =>
                                next ? [...prev, doc.id] : prev.filter((id) => id !== doc.id),
                              )
                            }
                            ariaLabel={`选择 ${doc.name}`}
                          />
                        </td>
                        <td className="py-3.5 pr-4">
                          <button
                            type="button"
                            data-testid={`inspect-doc-${doc.id}`}
                            onClick={() => {
                              if (doc.status === 'ready') setInspectDocId(doc.id);
                              else setTaskDrawerDocId(doc.id);
                            }}
                            className="inline-flex items-center gap-2 text-left"
                          >
                            <FileText className="text-text-tertiary h-4 w-4 shrink-0" />
                            <span className="text-text-primary hover:text-[#6EEDDE] font-medium transition-colors">
                              {doc.name}
                            </span>
                          </button>
                        </td>
                        <td className="px-3 py-3.5 whitespace-nowrap">
                          {doc.status === 'ready' ? (
                            <span className="inline-flex items-center gap-1.5 text-emerald-400">
                              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                              可用
                            </span>
                          ) : doc.status === 'failed' ? (
                            <button
                              type="button"
                              data-testid={`fix-doc-${doc.id}`}
                              onClick={() => setTaskDrawerDocId(doc.id)}
                              className="inline-flex items-center gap-1.5 rounded-md bg-rose-500/12 px-2 py-0.5 text-rose-300 transition-colors hover:bg-rose-500/22"
                            >
                              <AlertTriangle className="h-3 w-3 shrink-0" />
                              <span>{doc.errorLocation ?? '处理异常'}</span>
                            </button>
                          ) : isProcessing ? (
                            <button
                              type="button"
                              data-testid={`doc-progress-pill-${doc.id}`}
                              onClick={() => setTaskDrawerDocId(doc.id)}
                              className="inline-flex items-center gap-2.5 text-left"
                            >
                              <Loader2
                                className={cn(
                                  'h-3.5 w-3.5 shrink-0 animate-spin',
                                  doc.status === 'deleting' ? 'text-amber-400' : 'text-sky-400',
                                )}
                              />
                              <div className="w-36">
                                <div className="mb-1 flex items-center justify-between text-[11px]">
                                  <span
                                    className={
                                      doc.status === 'deleting' ? 'text-amber-300' : 'text-sky-300'
                                    }
                                  >
                                    {getActiveStageLabel(doc)}
                                  </span>
                                  <span className="text-text-secondary font-mono tabular-nums">
                                    {doc.progress}%
                                  </span>
                                </div>
                                <div className="bg-surface-tertiary h-1 w-full overflow-hidden rounded-full">
                                  <div
                                    className={cn(
                                      'h-full rounded-full transition-all duration-300',
                                      doc.status === 'deleting' ? 'bg-amber-400' : 'bg-[#6EEDDE]',
                                    )}
                                    style={{ width: `${doc.progress}%` }}
                                  />
                                </div>
                              </div>
                            </button>
                          ) : (
                            <span className="text-text-secondary">排队中</span>
                          )}
                        </td>
                        <td className="text-text-tertiary px-3 py-3.5 font-mono whitespace-nowrap">
                          {doc.updatedAt}
                        </td>
                        <td className="py-3.5 pl-3 text-right whitespace-nowrap">
                          <div className="inline-flex items-center gap-2">
                            {doc.status === 'failed' ? (
                              <button
                                type="button"
                                onClick={() => setTaskDrawerDocId(doc.id)}
                                className="rounded-md bg-rose-500/15 px-2.5 py-1 text-xs font-medium text-rose-300 hover:bg-rose-500/25"
                              >
                                处理异常
                              </button>
                            ) : doc.status === 'ready' ? (
                              <button
                                type="button"
                                onClick={() => setInspectDocId(doc.id)}
                                className="text-text-secondary hover:text-text-primary px-1.5 py-1 text-xs font-medium transition-colors"
                              >
                                查看切片
                              </button>
                            ) : (
                              <button
                                type="button"
                                onClick={() => setTaskDrawerDocId(doc.id)}
                                className="text-sky-400 hover:text-sky-300 px-1.5 py-1 text-xs font-medium"
                              >
                                进度
                              </button>
                            )}
                            {doc.status !== 'deleting' && (
                              <button
                                type="button"
                                title="删除文档"
                                data-testid={`delete-doc-${doc.id}`}
                                onClick={() => handleDeleteDoc(doc.id)}
                                className="text-text-tertiary hover:text-rose-400 rounded p-1"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                  {filteredDocs.length === 0 && (
                    <tr>
                      <td colSpan={5} className="text-text-tertiary py-10 text-center text-xs">
                        暂无文档
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        ))}

      {/* TAB 2: RECALL SANDBOX */}
      {subTab === 'recall' && (
        <div
          data-testid="kb-recall-sandbox"
          className="border-border-light bg-surface-secondary/55 space-y-4 rounded-2xl border p-5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-text-primary text-sm font-semibold">召回测试</h3>
            <div className="border-border-light bg-surface-primary/60 inline-flex rounded-lg border p-0.5 text-xs">
              {(
                [
                  { id: 'vector', label: '向量' },
                  { id: 'bm25', label: 'BM25' },
                  { id: 'hybrid_rerank', label: '混合 + Rerank' },
                ] as const
              ).map((m) => (
                <button
                  key={m.id}
                  type="button"
                  data-testid={`recall-mode-${m.id}`}
                  onClick={() => setRecallMode(m.id)}
                  className={cn(
                    'rounded-md px-2.5 py-1 text-xs font-medium',
                    recallMode === m.id ? 'bg-[#6EEDDE]/15 text-[#6EEDDE]' : 'text-text-secondary',
                  )}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="border-border-light bg-surface-primary/60 flex h-9 flex-1 items-center gap-2 rounded-xl border px-3">
              <Search className="text-text-tertiary h-4 w-4" />
              <input
                type="text"
                value={recallQuery}
                onChange={(e) => setRecallQuery(e.target.value)}
                data-testid="recall-query-input"
                placeholder="输入测试问题"
                className="text-text-primary w-full bg-transparent text-xs focus:outline-none"
              />
            </div>
            <button
              type="button"
              disabled={recallLoading || !recallQuery.trim()}
              onClick={() => void handleRunRecall()}
              data-testid="recall-run-btn"
              className="bg-text-primary text-surface-canvas inline-flex h-9 items-center gap-1.5 rounded-xl px-4 text-xs font-medium disabled:opacity-50"
            >
              {recallLoading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Sparkles className="h-3.5 w-3.5" />
              )}
              <span>{recallLoading ? '检索中…' : '测试'}</span>
            </button>
          </div>

          {recallError && (
            <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-300">
              {recallError}
            </div>
          )}

          <div className="divide-border-light/40 divide-y">
            {recallResults.length === 0 && !recallLoading && !recallError && (
              <div className="text-text-tertiary py-6 text-center text-xs">
                输入问题并点击「测试」执行真实向量/混合检索
              </div>
            )}
            {recallResults.map((hit, idx) => (
              <div key={`${hit.chunk.id}-${idx}`} data-testid={`recall-hit-${idx}`} className="py-3">
                <div className="mb-1 flex items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-semibold text-[#6EEDDE]">Top {idx + 1}</span>
                    <span className="text-text-primary font-medium">{hit.docName}</span>
                  </div>
                  <span className="font-mono font-semibold text-[#6EEDDE]">
                    {hit.score.toFixed(2)}
                  </span>
                </div>
                <p className="text-text-secondary text-xs leading-relaxed">{hit.chunk.content}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* TAB 3: CHUNKING, METADATA & KB SETTINGS */}
      {subTab === 'chunking' && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <section className="border-border-light bg-surface-secondary/55 space-y-5 rounded-2xl border p-5">
            <div className="space-y-3">
              <h3 className="text-text-primary text-sm font-semibold">基础信息</h3>
              <div className="grid grid-cols-2 gap-3 text-xs">
                <label className="block space-y-1">
                  <span className="text-text-secondary">知识库名称</span>
                  <input
                    type="text"
                    value={editKbName}
                    onChange={(e) => setEditKbName(e.target.value)}
                    onBlur={() => {
                      if (editKbName.trim() && editKbName.trim() !== activeKb.name) {
                        onUpdateKb(activeKb.id, (kb) => ({ ...kb, name: editKbName.trim() }));
                      }
                    }}
                    className="border-border-light bg-surface-primary text-text-primary h-8 w-full rounded-lg border px-2.5 text-xs focus:outline-none"
                  />
                </label>
                <label className="block space-y-1">
                  <span className="text-text-secondary">业务域</span>
                  <input
                    type="text"
                    value={editKbDomain}
                    onChange={(e) => setEditKbDomain(e.target.value)}
                    onBlur={() => {
                      if (editKbDomain.trim() && editKbDomain.trim() !== activeKb.domain) {
                        onUpdateKb(activeKb.id, (kb) => ({ ...kb, domain: editKbDomain.trim() }));
                      }
                    }}
                    className="border-border-light bg-surface-primary text-text-primary h-8 w-full rounded-lg border px-2.5 text-xs focus:outline-none"
                  />
                </label>
              </div>
            </div>

            <div className="border-border-light/50 space-y-4 border-t pt-4">
              <h3 className="text-text-primary text-sm font-semibold">分块规则</h3>
              <div className="grid grid-cols-3 gap-2">
                {(Object.keys(STRATEGY_LABELS) as ChunkStrategy[]).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    onClick={() =>
                      onUpdateKb(activeKb.id, (kb) => ({
                        ...kb,
                        chunkStrategy: mode,
                        needsReindex: true,
                      }))
                    }
                    className={cn(
                      'rounded-xl border px-3 py-2 text-xs font-medium transition-colors',
                      activeKb.chunkStrategy === mode
                        ? 'border-[#6EEDDE]/50 bg-[#6EEDDE]/10 text-[#6EEDDE]'
                        : 'border-border-light text-text-secondary hover:bg-surface-hover',
                    )}
                  >
                    {STRATEGY_LABELS[mode]}
                  </button>
                ))}
              </div>

              <div className="grid grid-cols-2 gap-4">
                <label className="block text-xs">
                  <span className="text-text-secondary">
                    分块上限{' '}
                    <strong className="text-text-primary font-mono">{activeKb.chunkSize}</strong>
                  </span>
                  <input
                    type="range"
                    min={256}
                    max={1536}
                    step={64}
                    value={Math.max(256, activeKb.chunkSize)}
                    onChange={(e) =>
                      onUpdateKb(activeKb.id, (kb) => ({
                        ...kb,
                        chunkSize: Number(e.target.value),
                        needsReindex: true,
                      }))
                    }
                    className="mt-2 w-full accent-[#6EEDDE]"
                  />
                </label>
                <label className="block text-xs">
                  <span className="text-text-secondary">
                    重叠窗口{' '}
                    <strong className="text-text-primary font-mono">{activeKb.chunkOverlap}</strong>
                  </span>
                  <input
                    type="range"
                    min={0}
                    max={256}
                    step={16}
                    value={activeKb.chunkOverlap}
                    onChange={(e) =>
                      onUpdateKb(activeKb.id, (kb) => ({
                        ...kb,
                        chunkOverlap: Number(e.target.value),
                        needsReindex: true,
                      }))
                    }
                    className="mt-2 w-full accent-[#6EEDDE]"
                  />
                </label>
              </div>

              <div className="flex items-center gap-6 text-xs">
                <label className="inline-flex cursor-pointer items-center gap-2">
                  <DarkCheckbox
                    checked={activeKb.enableOcr}
                    onChange={(checked) =>
                      onUpdateKb(activeKb.id, (kb) => ({ ...kb, enableOcr: checked }))
                    }
                  />
                  <span className="text-text-primary">图片 OCR</span>
                </label>
                <label className="inline-flex cursor-pointer items-center gap-2">
                  <DarkCheckbox
                    checked={activeKb.tableToMarkdown}
                    onChange={(checked) =>
                      onUpdateKb(activeKb.id, (kb) => ({ ...kb, tableToMarkdown: checked }))
                    }
                  />
                  <span className="text-text-primary">表格转 Markdown</span>
                </label>
              </div>
            </div>

            <div className="border-border-light/50 flex items-center justify-between border-t pt-4">
              <button
                type="button"
                disabled={reindexing}
                onClick={() => void handleReindexAll()}
                className="border-border-light bg-surface-primary/60 text-text-primary hover:bg-surface-hover inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium disabled:opacity-50"
              >
                <RefreshCw className={cn('h-3.5 w-3.5', reindexing && 'animate-spin')} />
                <span>{reindexing ? '重建中…' : '重建全库索引'}</span>
              </button>
              <button
                type="button"
                data-testid="kb-delete-active-btn"
                onClick={() => {
                  onDeleteKb(activeKb.id);
                  onSelectKb('');
                }}
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 text-xs font-medium text-rose-300 hover:bg-rose-500/20"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>删除知识库</span>
              </button>
            </div>
          </section>

          <section className="border-border-light bg-surface-secondary/55 flex flex-col justify-between rounded-2xl border p-5">
            <div>
              <div className="mb-3 flex items-center gap-1.5">
                <Tag className="h-4 w-4 text-[#6EEDDE]" />
                <h3 className="text-text-primary text-sm font-semibold">元数据标签</h3>
              </div>
              <div className="divide-border-light/40 max-h-[300px] divide-y overflow-y-auto">
                {activeKb.documents.map((doc) => (
                  <div key={doc.id} className="py-2.5 first:pt-0">
                    <div className="text-text-primary truncate text-xs font-medium">{doc.name}</div>
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {Object.entries(doc.metadata).map(([k, v]) => (
                        <span
                          key={k}
                          className="bg-surface-tertiary text-text-secondary rounded px-2 py-0.5 text-[11px]"
                        >
                          {k}: {v}
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            <div className="border-border-light/60 mt-4 flex items-center gap-2 border-t pt-3">
              <input
                type="text"
                value={newMetaKey}
                onChange={(e) => setNewMetaKey(e.target.value)}
                placeholder="标签名"
                className="border-border-light bg-surface-primary text-text-primary h-8 flex-1 rounded-lg border px-2.5 text-xs focus:outline-none"
              />
              <input
                type="text"
                value={newMetaVal}
                onChange={(e) => setNewMetaVal(e.target.value)}
                placeholder="标签值"
                className="border-border-light bg-surface-primary text-text-primary h-8 flex-1 rounded-lg border px-2.5 text-xs focus:outline-none"
              />
              <button
                type="button"
                onClick={() => {
                  if (!newMetaKey.trim() || !newMetaVal.trim()) return;
                  onUpdateKb(activeKb.id, (kb) => ({
                    ...kb,
                    documents: kb.documents.map((d) => ({
                      ...d,
                      metadata: { ...d.metadata, [newMetaKey.trim()]: newMetaVal.trim() },
                    })),
                  }));
                  setNewMetaKey('');
                  setNewMetaVal('');
                }}
                className="bg-text-primary text-surface-canvas h-8 rounded-lg px-3 text-xs font-medium"
              >
                添加
              </button>
            </div>
          </section>
        </div>
      )}

      {/* TAB 4: PERMISSIONS */}
      {subTab === 'permissions' && (
        <div
          data-testid="kb-permissions-panel"
          className="grid grid-cols-1 gap-4 xl:grid-cols-2"
        >
          <section className="border-border-light bg-surface-secondary/55 space-y-4 rounded-2xl border p-5">
            <h3 className="text-text-primary text-sm font-semibold">可见范围与授权</h3>

            <div className="grid grid-cols-3 gap-2">
              {(
                [
                  { id: 'private', label: '仅管理员' },
                  { id: 'projects', label: '指定项目' },
                  { id: 'org', label: '全员只读' },
                ] as const
              ).map((v) => (
                <button
                  key={v.id}
                  type="button"
                  onClick={() => setVisibility(v.id)}
                  className={cn(
                    'rounded-xl border py-2 text-xs font-medium transition-colors',
                    visibility === v.id
                      ? 'border-[#6EEDDE]/50 bg-[#6EEDDE]/10 text-[#6EEDDE]'
                      : 'border-border-light text-text-secondary hover:bg-surface-hover',
                  )}
                >
                  {v.label}
                </button>
              ))}
            </div>

            <div>
              <div className="text-text-secondary mb-2 text-xs font-medium">授权项目</div>
              <div className="flex flex-wrap gap-1.5">
                {AVAILABLE_PROJECTS.map((proj) => {
                  const active = activeKb.authorizedProjects.includes(proj);
                  return (
                    <button
                      key={proj}
                      type="button"
                      onClick={() =>
                        onUpdateKb(activeKb.id, (kb) => ({
                          ...kb,
                          authorizedProjects: active
                            ? kb.authorizedProjects.filter((p) => p !== proj)
                            : [...kb.authorizedProjects, proj],
                        }))
                      }
                      className={cn(
                        'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs',
                        active
                          ? 'border-sky-500/40 bg-sky-500/12 text-sky-300'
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

            <div>
              <div className="text-text-secondary mb-2 text-xs font-medium">授权 SubAgent</div>
              <div className="flex flex-wrap gap-1.5">
                {AVAILABLE_SUBAGENTS.map((ag) => {
                  const active = activeKb.authorizedSubAgents.includes(ag);
                  return (
                    <button
                      key={ag}
                      type="button"
                      onClick={() =>
                        onUpdateKb(activeKb.id, (kb) => ({
                          ...kb,
                          authorizedSubAgents: active
                            ? kb.authorizedSubAgents.filter((a) => a !== ag)
                            : [...kb.authorizedSubAgents, ag],
                        }))
                      }
                      className={cn(
                        'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs',
                        active
                          ? 'border-emerald-500/40 bg-emerald-500/12 text-emerald-300'
                          : 'border-border-light text-text-secondary hover:bg-surface-hover',
                      )}
                    >
                      {active && <Check className="h-3 w-3" />}
                      <span>{ag}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          </section>

          <section className="border-border-light bg-surface-secondary/55 rounded-2xl border p-5">
            <h3 className="text-text-primary mb-3 text-sm font-semibold">角色权限矩阵</h3>
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-border-light text-text-tertiary border-b">
                  <th className="py-2 font-medium">角色</th>
                  <th className="py-2 text-center font-medium">召回只读</th>
                  <th className="py-2 text-center font-medium">上传/切片</th>
                  <th className="py-2 text-center font-medium">删除/删库</th>
                </tr>
              </thead>
              <tbody className="divide-border-light/40 divide-y">
                {roleMatrix.map((row, idx) => (
                  <tr key={row.role}>
                    <td className="text-text-primary py-3 font-medium">{row.role}</td>
                    {(['canRead', 'canWrite', 'canDelete'] as const).map((field) => (
                      <td key={field} className="py-3 text-center">
                        <div className="inline-flex justify-center">
                          <DarkCheckbox
                            checked={row[field]}
                            onChange={(checked) =>
                              setRoleMatrix((prev) =>
                                prev.map((r, i) => (i === idx ? { ...r, [field]: checked } : r)),
                              )
                            }
                          />
                        </div>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </div>
      )}

      {/* SLIDE-OVER TASK PROGRESS & ERROR RECOVERY DRAWER (Clean vertical pipeline!) */}
      {taskDrawerDoc && (
        <div className="fixed inset-0 z-[100000] flex justify-end">
          <div
            className="absolute inset-0 bg-black/50 backdrop-blur-[2px]"
            onClick={() => setTaskDrawerDocId(null)}
          />
          <aside
            data-testid="doc-task-drawer"
            className="border-border-light bg-[rgb(var(--surface-popover))] relative z-10 flex h-full w-full max-w-md flex-col border-l shadow-2xl"
          >
            <div className="border-border-light flex items-center justify-between border-b px-5 py-4">
              <div className="min-w-0">
                <h3 className="text-text-primary truncate text-sm font-semibold">
                  {taskDrawerDoc.name}
                </h3>
                <div className="text-text-tertiary mt-0.5 text-xs">
                  {taskDrawerDoc.status === 'failed'
                    ? '任务异常中断'
                    : taskDrawerDoc.status === 'ready'
                      ? '任务已完成'
                      : taskDrawerDoc.status === 'deleting'
                        ? '正在清理索引与原文件'
                        : `正在执行 · ${taskDrawerDoc.progress}%`}
                </div>
              </div>
              <button
                type="button"
                data-testid="task-drawer-close"
                onClick={() => setTaskDrawerDocId(null)}
                className="text-text-secondary hover:bg-surface-hover hover:text-text-primary rounded-lg p-1.5"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="flex-1 space-y-5 overflow-y-auto px-5 py-5">
              {/* Crisp Vertical 4-Stage Pipeline */}
              <div className="space-y-3">
                {getDocumentStages(taskDrawerDoc).map((st, idx, arr) => (
                  <div key={st.key} className="flex gap-3">
                    <div className="flex flex-col items-center">
                      <span
                        className={cn(
                          'flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs',
                          st.status === 'done' &&
                            'border-emerald-500/40 bg-emerald-500/15 text-emerald-400',
                          st.status === 'running' &&
                            'border-sky-500/40 bg-sky-500/15 text-sky-400',
                          st.status === 'failed' &&
                            'border-rose-500/40 bg-rose-500/15 text-rose-400',
                          st.status === 'pending' &&
                            'border-border-light bg-surface-primary text-text-tertiary',
                        )}
                      >
                        {st.status === 'done' && <Check className="h-3.5 w-3.5" />}
                        {st.status === 'running' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                        {st.status === 'failed' && <AlertTriangle className="h-3.5 w-3.5" />}
                        {st.status === 'pending' && <span className="text-[10px]">{idx + 1}</span>}
                      </span>
                      {idx < arr.length - 1 && (
                        <span
                          className={cn(
                            'mt-1 h-5 w-px',
                            st.status === 'done' ? 'bg-emerald-500/40' : 'bg-border-light',
                          )}
                        />
                      )}
                    </div>

                    <div className="min-w-0 flex-1 pt-0.5">
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="text-text-primary font-medium">{st.label}</span>
                        {st.detail && (
                          <span className="text-text-tertiary font-mono text-[11px]">
                            {st.detail}
                          </span>
                        )}
                      </div>
                      {st.status === 'failed' && (
                        <div className="mt-1.5 space-y-1 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-2 text-xs">
                          <div className="inline-flex items-center gap-1 font-medium text-rose-300">
                            <MapPin className="h-3 w-3 shrink-0" />
                            <span>{st.errorLocation ?? taskDrawerDoc.errorLocation}</span>
                          </div>
                          <div className="text-rose-200/85">
                            {st.errorReason ?? taskDrawerDoc.errorMessage}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              {/* Inline Fix Controls when Failed */}
              {taskDrawerDoc.status === 'failed' && (
                <div
                  data-testid="doc-error-recovery-panel"
                  className="border-border-light space-y-3 border-t pt-4"
                >
                  <div className="text-text-primary text-xs font-semibold">在线修正</div>
                  <div className="space-y-2 text-xs">
                    <label className="inline-flex cursor-pointer items-center gap-2">
                      <DarkCheckbox
                        checked={fixSkipFailedPage}
                        onChange={setFixSkipFailedPage}
                      />
                      <span className="text-text-secondary">跳过损坏页 / 纯文本回退</span>
                    </label>
                    <br />
                    <label className="inline-flex cursor-pointer items-center gap-2">
                      <DarkCheckbox
                        checked={fixAutoSplitLong}
                        onChange={setFixAutoSplitLong}
                      />
                      <span className="text-text-secondary">自动拆分超长切片</span>
                    </label>
                  </div>
                  <textarea
                    data-testid="doc-fix-textarea"
                    value={fixDraftText}
                    onChange={(e) => setFixDraftText(e.target.value)}
                    rows={5}
                    className="border-border-light bg-surface-primary text-text-primary w-full rounded-xl border p-3 font-sans text-xs leading-6 focus:outline-none"
                  />
                </div>
              )}
            </div>

            {/* Drawer Footer */}
            <div className="border-border-light flex items-center justify-between gap-2 border-t px-5 py-3.5">
              {taskDrawerDoc.status === 'failed' ? (
                <>
                  <button
                    type="button"
                    data-testid="doc-restart-btn"
                    onClick={() => handleRestartDoc(taskDrawerDoc, fixDraftText)}
                    className="border-border-light bg-surface-secondary hover:bg-surface-hover text-text-primary inline-flex h-9 items-center gap-1.5 rounded-xl border px-3 text-xs font-medium"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    <span>从头重新开始</span>
                  </button>
                  <button
                    type="button"
                    data-testid="doc-resume-btn"
                    onClick={() => handleResumeDoc(taskDrawerDoc, fixDraftText)}
                    className="inline-flex h-9 flex-1 items-center justify-center gap-1.5 rounded-xl bg-[#6EEDDE] px-4 text-xs font-semibold text-zinc-950"
                  >
                    <Play className="h-3.5 w-3.5" />
                    <span>从断点继续</span>
                  </button>
                </>
              ) : taskDrawerDoc.status === 'ready' ? (
                <button
                  type="button"
                  onClick={() => {
                    setInspectDocId(taskDrawerDoc.id);
                    setTaskDrawerDocId(null);
                  }}
                  className="bg-text-primary text-surface-canvas inline-flex h-9 w-full items-center justify-center gap-1.5 rounded-xl text-xs font-medium"
                >
                  <span>查看切片</span>
                  <ArrowRight className="h-3.5 w-3.5" />
                </button>
              ) : (
                <div className="text-text-tertiary flex w-full items-center justify-center gap-2 text-xs">
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-400" />
                  <span>正在处理中…</span>
                </div>
              )}
            </div>
          </aside>
        </div>
      )}

      {/* Upload Document Modal */}
      {showUploadModal && (
        <div className="fixed inset-0 z-[100000] flex items-center justify-center bg-black/55 p-4 backdrop-blur-xs">
          <div className="border-border-light bg-[rgb(var(--surface-popover))] w-full max-w-md rounded-2xl border p-5 shadow-2xl">
            <div className="mb-4 flex items-center justify-between">
              <h3 className="text-text-primary text-sm font-semibold">上传文档</h3>
              <button
                type="button"
                onClick={() => setShowUploadModal(false)}
                className="text-text-secondary hover:text-text-primary rounded p-1"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="mb-3 grid grid-cols-5 gap-1.5 text-xs">
              {(
                [
                  { id: 'pdf', label: 'PDF', icon: FileText },
                  { id: 'docx', label: 'Word', icon: FileText },
                  { id: 'md', label: 'MD', icon: Layers },
                  { id: 'web', label: '网页', icon: Globe },
                  { id: 'local', label: '目录', icon: HardDrive },
                ] as const
              ).map((t) => {
                const Icon = t.icon;
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setUploadType(t.id)}
                    className={cn(
                      'flex flex-col items-center gap-1 rounded-xl border py-2 text-[11px]',
                      uploadType === t.id
                        ? 'border-[#6EEDDE]/50 bg-[#6EEDDE]/10 text-[#6EEDDE]'
                        : 'border-border-light text-text-secondary hover:bg-surface-hover',
                    )}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    <span>{t.label}</span>
                  </button>
                );
              })}
            </div>
            <div className="mb-3 space-y-2">
              <input
                type="file"
                multiple={uploadType === 'local'}
                data-testid="upload-doc-file-input"
                onChange={(e) => {
                  const list = e.target.files ? Array.from(e.target.files) : [];
                  const f = list[0] ?? null;
                  setUploadFile(f);
                  setUploadFiles(list);
                  if (list.length > 1) {
                    setUploadName(`已选择 ${list.length} 个文件`);
                  } else if (f) {
                    setUploadName(f.name);
                  }
                  setUploadError(null);
                }}
                className="border-border-light bg-surface-secondary text-text-secondary file:bg-surface-hover file:text-text-primary w-full rounded-xl border px-3 py-2 text-xs file:mr-2 file:rounded-lg file:border-0 file:px-2.5 file:py-1 file:text-xs"
              />
              <input
                type="text"
                data-testid="upload-doc-name-input"
                value={uploadName}
                onChange={(e) => {
                  setUploadName(e.target.value);
                  setUploadError(null);
                }}
                placeholder={uploadType === 'web' ? '输入网页 URL' : '或直接输入文件名'}
                className="border-border-light bg-surface-secondary text-text-primary h-9 w-full rounded-xl border px-3 text-xs focus:outline-none"
              />
            </div>
            {uploadError && (
              <div className="mb-3 rounded-lg border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
                {uploadError}
              </div>
            )}
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowUploadModal(false)}
                className="text-text-secondary rounded-lg px-3 py-1.5 text-xs"
              >
                取消
              </button>
              <button
                type="button"
                data-testid="upload-doc-submit"
                disabled={uploading}
                onClick={() => void handleAddUpload()}
                className="bg-text-primary text-surface-canvas rounded-lg px-4 py-1.5 text-xs font-medium disabled:opacity-50"
              >
                {uploading ? '上传中…' : '开始入库'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
});

KnowledgeBaseView.displayName = 'KnowledgeBaseView';

export default KnowledgeBaseView;
