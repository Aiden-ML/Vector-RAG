import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import {
  NativeEvalComparePanel,
  NativeEvalRunsPanel,
  NativeTelemetryPanel,
  NativeVersionGatePanel,
} from './NativeEvalPanels';
import { vectorApi } from '~/services/vectorApi';

describe('NativeEvalPanels', () => {
  beforeEach(() => {
    jest.restoreAllMocks();
    jest.spyOn(vectorApi, 'streamTelemetryTraces').mockResolvedValue();
    jest.spyOn(vectorApi, 'listEvalDatasets').mockResolvedValue([]);
  });

  it('renders telemetry KPIs and opens span waterfall on click', async () => {
    jest.spyOn(vectorApi, 'getTelemetrySummary').mockResolvedValue({
      window_hours: 24,
      total_traces: 42,
      success_rate: 0.976,
      avg_latency_ms: 190,
      p50_latency_ms: 150,
      p95_latency_ms: 380,
      total_tokens: 12000,
      avg_citation_accuracy: 0.95,
      avg_overall_score: 0.92,
      invalid_citation_traces: 1,
      tool_calls_total: 8,
      by_kind: {},
      by_status: {},
      recent_traces: [],
    });
    jest.spyOn(vectorApi, 'listTelemetryTraces').mockResolvedValue([
      {
        id: 'tr-1',
        otel_trace_id: 'otel-abc',
        kind: 'rag_answer',
        status: 'succeeded',
        session_id: null,
        mode: null,
        query: '什么是 Vector RAG',
        latency_ms: 210,
        prompt_tokens: 100,
        completion_tokens: 50,
        total_tokens: 150,
        citation_count: 2,
        invalid_citation_count: 0,
        tool_count: 0,
        scores: {},
        warnings: [],
        created_at: new Date().toISOString(),
      },
    ]);
    jest.spyOn(vectorApi, 'getTelemetryTrace').mockResolvedValue({
      id: 'tr-1',
      otel_trace_id: 'otel-abc',
      kind: 'rag_answer',
      status: 'succeeded',
      session_id: null,
      mode: null,
      query: '什么是 Vector RAG',
      latency_ms: 210,
      prompt_tokens: 100,
      completion_tokens: 50,
      total_tokens: 150,
      citation_count: 2,
      invalid_citation_count: 0,
      tool_count: 0,
      scores: {},
      warnings: [],
      created_at: new Date().toISOString(),
      spans: [{ name: 'qdrant.hybrid_search', duration_ms: 85 }],
    });

    render(<NativeTelemetryPanel />);
    expect(await screen.findByText('什么是 Vector RAG')).toBeInTheDocument();
    fireEvent.click(screen.getByText('什么是 Vector RAG'));
    expect(await screen.findByText('qdrant.hybrid_search')).toBeInTheDocument();
  });

  it('creates an eval run and compares two runs', async () => {
    jest.spyOn(vectorApi, 'listEvalRuns').mockResolvedValue([
      {
        eval_id: 'run-b',
        name: 'Run B',
        target: 'rag',
        doc_id: null,
        version: null,
        status: 'succeeded',
        sample_count: 2,
        passed_count: 2,
        gate_passed: true,
        metrics: { overall_score: 0.92 },
        thresholds: {},
        gate_decision: null,
        error_code: null,
        created_at: new Date().toISOString(),
        finished_at: new Date().toISOString(),
      },
      {
        eval_id: 'run-a',
        name: 'Run A',
        target: 'rag',
        doc_id: null,
        version: null,
        status: 'succeeded',
        sample_count: 2,
        passed_count: 1,
        gate_passed: false,
        metrics: { overall_score: 0.8 },
        thresholds: {},
        gate_decision: null,
        error_code: null,
        created_at: new Date().toISOString(),
        finished_at: new Date().toISOString(),
      },
    ]);
    const compareSpy = jest.spyOn(vectorApi, 'compareEvalRuns').mockResolvedValue({
      run_a: { id: 'run-a', name: 'Run A' } as never,
      run_b: { id: 'run-b', name: 'Run B' } as never,
      comparisons: [
        {
          metric: 'overall_score',
          value_a: 0.8,
          value_b: 0.92,
          delta: 0.12,
          pct_change: 15,
          improved: true,
        },
      ],
      improved_metrics: ['overall_score'],
      regressed_metrics: [],
    });

    render(<NativeEvalComparePanel />);
    await screen.findByText(/Run B/);
    fireEvent.click(screen.getByText('执行 A/B 对比'));
    await waitFor(() => expect(compareSpy).toHaveBeenCalledWith('run-a', 'run-b'));
    expect(await screen.findByText('overall_score')).toBeInTheDocument();
  });

  it('renders eval runs list and version gate panel', async () => {
    jest.spyOn(vectorApi, 'listEvalRuns').mockResolvedValue([]);
    jest.spyOn(vectorApi, 'listDocuments').mockResolvedValue([]);
    render(
      <>
        <NativeEvalRunsPanel />
        <NativeVersionGatePanel />
      </>,
    );
    expect(await screen.findByText('新建批量评测')).toBeInTheDocument();
    expect(await screen.findByText('运行版本发布门禁')).toBeInTheDocument();
  });

  it('queues graph evaluation on a saved dataset', async () => {
    jest.spyOn(vectorApi, 'listEvalRuns').mockResolvedValue([]);
    jest
      .spyOn(vectorApi, 'listEvalDatasets')
      .mockResolvedValue([
        {
          id: 'orders',
          name: '订单付款',
          target: 'rag',
          cases: [{ question: '付款条款是什么？' }],
        },
      ]);
    const queue = jest.spyOn(vectorApi, 'runEvalDataset').mockRejectedValue(new Error('fixture'));
    render(<NativeEvalRunsPanel />);
    await screen.findByRole('option', { name: '订单付款 · 1 条' });
    fireEvent.change(screen.getByLabelText('选择评测数据集'), { target: { value: 'orders' } });
    fireEvent.click(screen.getByRole('checkbox', { name: '启用图检索' }));
    fireEvent.click(screen.getByRole('button', { name: '发起评测' }));
    await waitFor(() =>
      expect(queue).toHaveBeenCalledWith('orders', {
        name: 'RAG 基准评测',
        use_graph: true,
        use_llm_judge: false,
      }),
    );
  });
});
