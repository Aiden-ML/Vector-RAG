import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  CheckCircle2,
  FlaskConical,
  GitCompare,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  XCircle,
} from 'lucide-react';
import {
  vectorApi,
  type EvalCompareResponse,
  type EvalDataset,
  type EvalRunDetail,
  type EvalRunSummary,
  type TelemetrySummary,
  type TraceDetail,
  type TraceSummary,
  type VectorDocument,
  type VectorDocVersion,
} from '~/services/vectorApi';

export type NativeEvalTab = 'telemetry' | 'eval_runs' | 'compare' | 'version_gate';

export function NativeTelemetryPanel() {
  const [windowHours, setWindowHours] = useState(24);
  const [summary, setSummary] = useState<TelemetrySummary | null>(null);
  const [traces, setTraces] = useState<TraceSummary[]>([]);
  const [selectedTrace, setSelectedTrace] = useState<TraceDetail | null>(null);
  const [kindFilter, setKindFilter] = useState<string>('');
  const [liveConnected, setLiveConnected] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [sum, list] = await Promise.all([
        vectorApi.getTelemetrySummary(windowHours),
        vectorApi.listTelemetryTraces({ kind: kindFilter || undefined, limit: 50 }),
      ]);
      setSummary(sum);
      setTraces(list);
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载遥测数据失败');
    } finally {
      setLoading(false);
    }
  }, [windowHours, kindFilter]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const kindFilterRef = useRef(kindFilter);
  kindFilterRef.current = kindFilter;

  const getTraceId = (t?: TraceSummary | TraceDetail | null): string =>
    (t as (TraceSummary & { trace_id?: string }) | null)?.trace_id || t?.id || '';

  useEffect(() => {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setLiveConnected(true);
    vectorApi
      .streamTelemetryTraces(
        5,
        {
          onEvent: (event, data) => {
            if (event === 'trace' && data && typeof data === 'object') {
              const item = data as TraceSummary & { trace_id?: string };
              const activeKind = kindFilterRef.current;
              if (activeKind && item.kind !== activeKind) {
                return;
              }
              const itemId = getTraceId(item);
              if (!itemId) return;
              setTraces((prev) =>
                [item, ...prev.filter((t) => getTraceId(t) !== itemId)].slice(0, 100),
              );
            }
          },
          onError: () => setLiveConnected(false),
        },
        ctrl.signal,
      )
      .catch(() => setLiveConnected(false));
    return () => ctrl.abort();
  }, []);

  const openTrace = async (traceId: string) => {
    try {
      const detail = await vectorApi.getTelemetryTrace(traceId);
      setSelectedTrace(detail);
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取 Trace 详情失败');
    }
  };

  return (
    <div className="flex h-full flex-col gap-4 overflow-auto p-5 text-text-primary">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <h2 className="text-base font-semibold">全链路遥测与实时 Trace</h2>
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs ${
              liveConnected
                ? 'bg-emerald-500/15 text-emerald-500'
                : 'bg-surface-tertiary text-text-secondary'
            }`}
          >
            <span className={`h-1.5 w-1.5 rounded-full ${liveConnected ? 'bg-emerald-500' : 'bg-gray-400'}`} />
            {liveConnected ? 'SSE 实时连接' : '离线'}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={windowHours}
            onChange={(e) => setWindowHours(Number(e.target.value))}
            className="rounded-lg border border-border-medium bg-surface-secondary px-2.5 py-1.5 text-xs"
          >
            <option value={24}>最近 24 小时</option>
            <option value={72}>最近 3 天</option>
            <option value={168}>最近 7 天</option>
          </select>
          <select
            value={kindFilter}
            onChange={(e) => setKindFilter(e.target.value)}
            className="rounded-lg border border-border-medium bg-surface-secondary px-2.5 py-1.5 text-xs"
          >
            <option value="">全部类型</option>
            <option value="rag_search">rag_search</option>
            <option value="rag_answer">rag_answer</option>
            <option value="rag_stream">rag_stream</option>
            <option value="agent_chat">agent_chat</option>
            <option value="agent_stream">agent_stream</option>
            <option value="sql_query">sql_query</option>
            <option value="eval_run">eval_run</option>
          </select>
          <button
            type="button"
            onClick={loadData}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border-medium bg-surface-secondary px-3 py-1.5 text-xs hover:bg-surface-hover"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            刷新
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-400">
          {error}
        </div>
      )}

      {summary && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
          <div className="rounded-xl border border-border-light bg-surface-secondary p-3.5">
            <div className="text-xs text-text-secondary">总调用 Trace</div>
            <div className="mt-1 text-xl font-semibold">{summary.total_traces}</div>
          </div>
          <div className="rounded-xl border border-border-light bg-surface-secondary p-3.5">
            <div className="text-xs text-text-secondary">成功率</div>
            <div className="mt-1 text-xl font-semibold text-emerald-500">
              {(summary.success_rate * 100).toFixed(1)}%
            </div>
          </div>
          <div className="rounded-xl border border-border-light bg-surface-secondary p-3.5">
            <div className="text-xs text-text-secondary">P50 / P95 延迟</div>
            <div className="mt-1 text-xl font-semibold">
              {Math.round(summary.p50_latency_ms)} / {Math.round(summary.p95_latency_ms)} ms
            </div>
          </div>
          <div className="rounded-xl border border-border-light bg-surface-secondary p-3.5">
            <div className="text-xs text-text-secondary">平均引用准确率</div>
            <div className="mt-1 text-xl font-semibold">
              {(summary.avg_citation_accuracy * 100).toFixed(1)}%
            </div>
          </div>
          <div className="rounded-xl border border-border-light bg-surface-secondary p-3.5">
            <div className="text-xs text-text-secondary">Token 总消耗</div>
            <div className="mt-1 text-xl font-semibold">{summary.total_tokens.toLocaleString()}</div>
          </div>
        </div>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="overflow-auto rounded-xl border border-border-light bg-surface-secondary lg:col-span-2">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-border-light bg-surface-tertiary text-text-secondary">
              <tr>
                <th className="px-3 py-2">类型</th>
                <th className="px-3 py-2">查询内容</th>
                <th className="px-3 py-2">状态</th>
                <th className="px-3 py-2">延迟</th>
                <th className="px-3 py-2">引用/工具</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border-light">
              {traces.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-4 py-8 text-center text-text-secondary">
                    暂无执行链路记录
                  </td>
                </tr>
              ) : (
                traces.map((t, idx) => {
                  const tid = getTraceId(t);
                  const selectedId = getTraceId(selectedTrace);
                  return (
                    <tr
                      key={tid || `trace-${idx}`}
                      onClick={() => tid && openTrace(tid)}
                      className={`cursor-pointer hover:bg-surface-hover ${
                        selectedId && selectedId === tid ? 'bg-surface-hover' : ''
                      }`}
                    >
                      <td className="px-3 py-2 font-mono">{t.kind}</td>
                      <td className="max-w-[260px] truncate px-3 py-2">{t.query}</td>
                      <td className="px-3 py-2">
                        <span
                          className={`rounded px-1.5 py-0.5 ${
                            t.status === 'succeeded'
                              ? 'bg-emerald-500/15 text-emerald-500'
                              : 'bg-amber-500/15 text-amber-500'
                          }`}
                        >
                          {t.status}
                        </span>
                      </td>
                      <td className="px-3 py-2">{t.latency_ms} ms</td>
                      <td className="px-3 py-2">
                        {t.citation_count} / {t.tool_count}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        <div className="overflow-auto rounded-xl border border-border-light bg-surface-secondary p-4">
          <h3 className="mb-3 flex items-center gap-1.5 text-sm font-medium">
            <Activity className="h-4 w-4 text-emerald-500" />
            Span 瀑布流详情
          </h3>
          {!selectedTrace ? (
            <div className="py-10 text-center text-xs text-text-secondary">
              点击左侧任意 Trace 查看子 Span 耗时分布
            </div>
          ) : (
            <div className="space-y-3 text-xs">
              <div>
                <div className="text-text-secondary">OTel Trace ID</div>
                <div className="font-mono text-[11px]">{selectedTrace.otel_trace_id}</div>
              </div>
              <div>
                <div className="text-text-secondary">Query</div>
                <div className="mt-0.5 rounded bg-surface-tertiary p-2">{selectedTrace.query}</div>
              </div>
              <div className="space-y-1.5">
                <div className="font-medium text-text-secondary">
                  Spans ({selectedTrace.spans.length})
                </div>
                {selectedTrace.spans.map((sp, i) => {
                  const pct = Math.min(
                    100,
                    Math.max(4, (sp.duration_ms / Math.max(1, selectedTrace.latency_ms)) * 100),
                  );
                  return (
                    <div key={`${sp.name}-${i}`} className="rounded bg-surface-tertiary p-2">
                      <div className="flex justify-between">
                        <span className="font-mono">{sp.name}</span>
                        <span>{sp.duration_ms} ms</span>
                      </div>
                      <div className="mt-1 h-1.5 w-full rounded bg-surface-primary">
                        <div className="h-1.5 rounded bg-emerald-500" style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export function NativeEvalRunsPanel() {
  const [runs, setRuns] = useState<EvalRunSummary[]>([]);
  const [datasets, setDatasets] = useState<EvalDataset[]>([]);
  const [datasetId, setDatasetId] = useState('');
  const dataset = datasets.find((item) => item.id === datasetId);
  const [useGraph, setUseGraph] = useState(false);
  const [selected, setSelected] = useState<EvalRunDetail | null>(null);
  const [name, setName] = useState('RAG 基准评测');
  const [target, setTarget] = useState<'rag' | 'agent'>('rag');
  const [useLlmJudge, setUseLlmJudge] = useState(false);
  const [asyncRun, setAsyncRun] = useState(false);
  const [cases, setCases] = useState([{ question: '', ground_truth: '', expected_paths: '' }]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadRuns = useCallback(async () => {
    try {
      setRuns(await vectorApi.listEvalRuns(50));
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载评测记录失败');
    }
  }, []);

  useEffect(() => {
    loadRuns();
  }, [loadRuns]);

  useEffect(() => {
    void vectorApi
      .listEvalDatasets()
      .then(setDatasets)
      .catch((e: Error) => setError(e.message));
  }, []);

  const validCases = () =>
    cases
      .filter((c) => c.question.trim())
      .map((c) => ({
        question: c.question.trim(),
        ground_truth: c.ground_truth.trim() || undefined,
        expected_paths: c.expected_paths.split(',').map((path) => path.trim()).filter(Boolean),
      }));

  const saveDataset = async () => {
    const samples = validCases();
    if (!samples.length) {
      setError('请至少填写一条测试问题');
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const saved = await vectorApi.createEvalDataset({
        name: name.trim() || 'RAG Eval',
        target,
        cases: samples,
      });
      setDatasets((previous) => [saved, ...previous]);
      setDatasetId(saved.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存评测数据集失败');
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmit = async () => {
    const valid = validCases();
    if (!dataset && !valid.length) {
      setError('请至少填写一条测试问题');
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      if (dataset) {
        await vectorApi.runEvalDataset(dataset.id, {
          name: name.trim() || dataset.name,
          use_graph: dataset.target === 'rag' ? useGraph : undefined,
          use_llm_judge: useLlmJudge,
        });
        await loadRuns();
        return;
      }
      const detail = await vectorApi.createEvalRun({
        name: name.trim() || 'RAG Eval',
        target,
        cases:
          target === 'rag' && useGraph
            ? valid.map((c) => ({ ...c, mode: 'hybrid_graph' }))
            : valid,
        use_llm_judge: useLlmJudge,
        async_run: asyncRun,
      });
      await loadRuns();
      if (detail.samples) {
        setSelected(detail);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '执行评测失败');
    } finally {
      setSubmitting(false);
    }
  };

  const inspectRun = async (evalId: string) => {
    try {
      setSelected(await vectorApi.getEvalRun(evalId));
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取评测详情失败');
    }
  };

  return (
    <div className="text-text-primary grid h-full grid-cols-1 gap-4 overflow-auto p-5 lg:grid-cols-3">
      <div className="border-border-light bg-surface-secondary space-y-3 rounded-xl border p-4">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold">
          <FlaskConical className="h-4 w-4 text-emerald-500" />
          新建批量评测
        </h2>
        {error && <div className="rounded bg-red-500/10 p-2 text-xs text-red-400">{error}</div>}
        <div className="space-y-2 text-xs">
          <select
            aria-label="选择评测数据集"
            value={datasetId}
            onChange={(event) => setDatasetId(event.target.value)}
            className="border-border-medium bg-surface-primary w-full rounded-lg border px-3 py-1.5"
          >
            <option value="">手动输入评测样本</option>
            {datasets.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name} · {item.cases.length} 条
              </option>
            ))}
          </select>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="评测名称"
            className="border-border-medium bg-surface-primary w-full rounded-lg border px-3 py-1.5"
          />
          <div className="flex gap-2">
            <select
              value={target}
              disabled={Boolean(dataset)}
              onChange={(e) => setTarget(e.target.value as 'rag' | 'agent')}
              className="border-border-medium bg-surface-primary flex-1 rounded-lg border px-2.5 py-1.5"
            >
              <option value="rag">目标：RAG 引擎</option>
              <option value="agent">目标：Agent 平台</option>
            </select>
          </div>
          <div className="flex items-center gap-4 pt-1">
            {(dataset?.target ?? target) === 'rag' && (
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={useGraph}
                  onChange={(e) => setUseGraph(e.target.checked)}
                />
                启用图检索
              </label>
            )}
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={useLlmJudge}
                onChange={(e) => setUseLlmJudge(e.target.checked)}
              />
              启用 LLM Judge
            </label>
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={Boolean(dataset) || asyncRun}
                disabled={Boolean(dataset)}
                onChange={(e) => setAsyncRun(e.target.checked)}
              />
              后台异步执行
            </label>
          </div>
          {!dataset && (
            <div className="space-y-2 pt-2">
              <div className="flex items-center justify-between">
                <span className="font-medium">评测样本 ({cases.length})</span>
                <button
                  type="button"
                  onClick={() => setCases((p) => [...p, { question: '', ground_truth: '', expected_paths: '' }])}
                  className="inline-flex items-center gap-1 text-emerald-500 hover:underline"
                >
                  <Plus className="h-3.5 w-3.5" /> 添加样本
                </button>
              </div>
              {cases.map((c, idx) => (
                <div key={idx} className="border-border-light space-y-1 rounded-lg border p-2">
                  <div className="flex items-center justify-between">
                    <span className="text-text-secondary text-[11px]">样本 #{idx + 1}</span>
                    {cases.length > 1 && (
                      <button
                        type="button"
                        onClick={() => setCases((p) => p.filter((_, i) => i !== idx))}
                        className="text-text-secondary hover:text-red-400"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                  <input
                    value={c.question}
                    onChange={(e) =>
                      setCases((p) =>
                        p.map((item, i) =>
                          i === idx ? { ...item, question: e.target.value } : item,
                        ),
                      )
                    }
                    placeholder="测试问题 (question)"
                    className="border-border-medium bg-surface-primary w-full rounded border px-2 py-1"
                  />
                  <input
                    value={c.ground_truth}
                    onChange={(e) =>
                      setCases((p) =>
                        p.map((item, i) =>
                          i === idx ? { ...item, ground_truth: e.target.value } : item,
                        ),
                      )
                    }
                    placeholder="参考答案 (ground_truth，可选)"
                    className="border-border-medium bg-surface-primary w-full rounded border px-2 py-1"
                  />
                  <input
                    value={c.expected_paths}
                    onChange={(e) =>
                      setCases((p) =>
                        p.map((item, i) => (i === idx ? { ...item, expected_paths: e.target.value } : item)),
                      )
                    }
                    placeholder="预期召回文件路径（以逗号分隔）"
                    className="border-border-medium bg-surface-primary w-full rounded border px-2 py-1"
                  />
                </div>
              ))}
            </div>
          )}
          {!dataset && (
            <button
              type="button"
              disabled={submitting}
              onClick={() => void saveDataset()}
              className="border-border-medium rounded-lg border px-3 py-1.5"
            >
              保存为数据集
            </button>
          )}
          <button
            type="button"
            disabled={submitting}
            onClick={handleSubmit}
            className="mt-2 inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-2 font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {submitting ? '正在运行评测...' : '发起评测'}
          </button>
        </div>
      </div>

      <div className="space-y-4 lg:col-span-2">
        <div className="border-border-light bg-surface-secondary overflow-auto rounded-xl border">
          <div className="border-border-light flex items-center justify-between border-b px-4 py-2.5">
            <span className="text-sm font-medium">历史评测记录 ({runs.length})</span>
            <button
              type="button"
              onClick={loadRuns}
              className="text-text-secondary hover:text-text-primary inline-flex items-center gap-1 text-xs"
            >
              <RefreshCw className="h-3.5 w-3.5" /> 刷新
            </button>
          </div>
          <table className="w-full text-left text-xs">
            <thead className="bg-surface-tertiary text-text-secondary">
              <tr>
                <th className="px-3 py-2">名称</th>
                <th className="px-3 py-2">目标</th>
                <th className="px-3 py-2">状态</th>
                <th className="px-3 py-2">通过样本</th>
                <th className="px-3 py-2">综合分</th>
              </tr>
            </thead>
            <tbody className="divide-border-light divide-y">
              {runs.map((r) => {
                const rid = r.eval_id || r.id || '';
                const selId = selected ? selected.eval_id || selected.id : '';
                return (
                  <tr
                    key={rid}
                    onClick={() => inspectRun(rid)}
                    className={`hover:bg-surface-hover cursor-pointer ${
                      selId === rid ? 'bg-surface-hover' : ''
                    }`}
                  >
                    <td className="px-3 py-2 font-medium">{r.name}</td>
                    <td className="px-3 py-2 font-mono">{r.target}</td>
                    <td className="px-3 py-2">{r.status}</td>
                    <td className="px-3 py-2">
                      {r.passed_count} / {r.sample_count}
                    </td>
                    <td className="px-3 py-2">
                      {typeof r.metrics?.overall_score === 'number'
                        ? r.metrics.overall_score.toFixed(3)
                        : '-'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {selected && (
          <div className="border-border-light bg-surface-secondary rounded-xl border p-4 text-xs">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-sm font-semibold">{selected.name} · 指标与样本诊断</span>
              <span className="text-text-secondary font-mono">
                {selected.eval_id || selected.id}
              </span>
            </div>
            <div className="mb-3 flex flex-wrap gap-2">
              {Object.entries(selected.metrics || {}).map(([k, v]) => (
                <span key={k} className="bg-surface-tertiary rounded px-2 py-1 font-mono">
                  {k}: {typeof v === 'number' ? v.toFixed(3) : String(v)}
                </span>
              ))}
            </div>
            <div className="max-h-64 space-y-2 overflow-auto">
              {(selected.samples || []).map((s, idx) => (
                <pre
                  key={idx}
                  className="bg-surface-tertiary overflow-auto rounded p-2 text-[11px]"
                >
                  {JSON.stringify(s, null, 2)}
                </pre>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export function NativeEvalComparePanel() {
  const [runs, setRuns] = useState<EvalRunSummary[]>([]);
  const [runA, setRunA] = useState('');
  const [runB, setRunB] = useState('');
  const [result, setResult] = useState<EvalCompareResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    vectorApi
      .listEvalRuns(50)
      .then((list) => {
        setRuns(list);
        if (list.length >= 2) {
          setRunA(list[1].eval_id || list[1].id || '');
          setRunB(list[0].eval_id || list[0].id || '');
        }
      })
      .catch((e) => setError(e instanceof Error ? e.message : '加载评测记录失败'));
  }, []);

  const handleCompare = async () => {
    setResult(null);
    if (!runA || !runB || runA === runB) {
      setError('请选择两条不同的评测记录进行 A/B 对比');
      return;
    }
    setError(null);
    try {
      setResult(await vectorApi.compareEvalRuns(runA, runB));
    } catch (e) {
      setResult(null);
      setError(e instanceof Error ? e.message : '对比失败');
    }
  };

  const fmtScore = (v: number | null | undefined) =>
    typeof v === 'number' && Number.isFinite(v) ? v.toFixed(4) : '—';
  const fmtDelta = (v: number | null | undefined) =>
    typeof v === 'number' && Number.isFinite(v) ? (v >= 0 ? `+${v.toFixed(4)}` : v.toFixed(4)) : '—';

  return (
    <div className="space-y-4 overflow-auto p-5 text-text-primary">
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border-light bg-surface-secondary p-4 text-xs">
        <GitCompare className="h-4 w-4 text-emerald-500" />
        <select
          value={runA}
          onChange={(e) => {
            setRunA(e.target.value);
            setResult(null);
            setError(null);
          }}
          className="rounded-lg border border-border-medium bg-surface-primary px-3 py-1.5"
        >
          <option value="">选择基线 Run A</option>
          {runs.map((r) => {
            const rid = r.eval_id || r.id || '';
            return (
              <option key={rid} value={rid}>
                {r.name} ({r.status})
              </option>
            );
          })}
        </select>
        <span>VS</span>
        <select
          value={runB}
          onChange={(e) => {
            setRunB(e.target.value);
            setResult(null);
            setError(null);
          }}
          className="rounded-lg border border-border-medium bg-surface-primary px-3 py-1.5"
        >
          <option value="">选择候选 Run B</option>
          {runs.map((r) => {
            const rid = r.eval_id || r.id || '';
            return (
              <option key={rid} value={rid}>
                {r.name} ({r.status})
              </option>
            );
          })}
        </select>
        <button
          type="button"
          onClick={handleCompare}
          className="rounded-lg bg-emerald-600 px-3 py-1.5 font-medium text-white hover:bg-emerald-500"
        >
          执行 A/B 对比
        </button>
      </div>

      {error && <div className="rounded bg-red-500/10 p-2 text-xs text-red-400">{error}</div>}

      {result && (
        <div className="overflow-auto rounded-xl border border-border-light bg-surface-secondary">
          <table className="w-full text-left text-xs">
            <thead className="bg-surface-tertiary text-text-secondary">
              <tr>
                <th className="px-4 py-2">指标</th>
                <th className="px-4 py-2">Run A ({result.run_a.name})</th>
                <th className="px-4 py-2">Run B ({result.run_b.name})</th>
                <th className="px-4 py-2">Delta</th>
                <th className="px-4 py-2">结论</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border-light">
              {result.comparisons.map((c) => (
                <tr key={c.metric}>
                  <td className="px-4 py-2 font-mono">{c.metric}</td>
                  <td className="px-4 py-2">{fmtScore(c.value_a)}</td>
                  <td className="px-4 py-2">{fmtScore(c.value_b)}</td>
                  <td className="px-4 py-2 font-mono">{fmtDelta(c.delta)}</td>
                  <td className="px-4 py-2">
                    {c.improved === true ? (
                      <span className="inline-flex items-center gap-1 text-emerald-500">
                        <CheckCircle2 className="h-3.5 w-3.5" /> 提升
                      </span>
                    ) : c.improved === false ? (
                      <span className="inline-flex items-center gap-1 text-red-400">
                        <XCircle className="h-3.5 w-3.5" /> 回归
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 text-text-secondary">
                        无变化 / 缺测
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function NativeVersionGatePanel() {
  const [docs, setDocs] = useState<VectorDocument[]>([]);
  const [docId, setDocId] = useState('');
  const [versions, setVersions] = useState<VectorDocVersion[]>([]);
  const [version, setVersion] = useState<number>(1);
  const [autoDecide, setAutoDecide] = useState(true);
  const [result, setResult] = useState<EvalRunDetail | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    vectorApi
      .listDocuments({ limit: 100 })
      .then((list) => {
        setDocs(list);
        if (list.length > 0) setDocId(list[0].id);
      })
      .catch((e) => setError(e instanceof Error ? e.message : '加载文档列表失败'));
  }, []);

  useEffect(() => {
    if (!docId) return;
    vectorApi
      .listDocVersions(docId)
      .then((vs) => {
        setVersions(vs);
        if (vs.length > 0) setVersion(vs[0].version);
      })
      .catch((e) => setError(e instanceof Error ? e.message : '加载文档版本失败'));
  }, [docId]);

  const selectedVersionObj = versions.find((v) => v.version === version);
  const isAlreadyPublished = selectedVersionObj?.status === 'published';

  const runGate = async () => {
    if (!docId || isAlreadyPublished) return;
    setRunning(true);
    setError(null);
    setResult(null);
    try {
      const res = await vectorApi.runVersionGate(docId, version, {
        auto_decide: autoDecide,
      });
      setResult(res);
      // 完成后刷新版本列表，显示新的发布或拒绝状态。
      const vs = await vectorApi.listDocVersions(docId).catch(() => null);
      if (vs) setVersions(vs);
    } catch (e) {
      setResult(null);
      setError(e instanceof Error ? e.message : '门禁评测执行失败');
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-4 overflow-auto p-5 text-text-primary">
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border-light bg-surface-secondary p-4 text-xs">
        <ShieldCheck className="h-4 w-4 text-emerald-500" />
        <select
          value={docId}
          onChange={(e) => setDocId(e.target.value)}
          className="rounded-lg border border-border-medium bg-surface-primary px-3 py-1.5"
        >
          <option value="">选择文档</option>
          {docs.map((d) => (
            <option key={d.id} value={d.id}>
              {d.file_path} (v{d.latest_version} · {d.status})
            </option>
          ))}
        </select>
        <select
          value={version}
          onChange={(e) => setVersion(Number(e.target.value))}
          className="rounded-lg border border-border-medium bg-surface-primary px-3 py-1.5"
        >
          {versions.map((v) => (
            <option key={v.version} value={v.version}>
              v{v.version} ({v.status})
            </option>
          ))}
        </select>
        <label className="flex items-center gap-1.5">
          <input
            type="checkbox"
            checked={autoDecide}
            onChange={(e) => setAutoDecide(e.target.checked)}
          />
          自动决策发布/驳回
        </label>
        <button
          type="button"
          disabled={running || !docId || isAlreadyPublished}
          onClick={runGate}
          className="rounded-lg bg-emerald-600 px-3 py-1.5 font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
        >
          {isAlreadyPublished ? '该版本已发布' : running ? '执行门禁中...' : '运行版本发布门禁'}
        </button>
      </div>

      {error && <div className="rounded bg-red-500/10 p-2 text-xs text-red-400">{error}</div>}

      {result && (
        <div className="rounded-xl border border-border-light bg-surface-secondary p-4 text-xs">
          <div className="mb-2 flex items-center gap-2 text-sm font-semibold">
            门禁结果：
            {result.gate_passed ? (
              <span className="text-emerald-500">PASSED（已通过）</span>
            ) : (
              <span className="text-red-400">FAILED（未通过）</span>
            )}
          </div>
          <pre className="overflow-auto rounded bg-surface-tertiary p-3 text-[11px]">
            {JSON.stringify(
              { metrics: result.metrics, gate_decision: result.gate_decision },
              null,
              2,
            )}
          </pre>
        </div>
      )}
    </div>
  );
}
