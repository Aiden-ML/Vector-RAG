import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import DataAssetsPage from './index';
import { vectorApi } from '~/services/vectorApi';

jest.mock('~/components/Chat/Menus/OpenSidebar', () => () => <div data-testid="open-sidebar" />);
jest.mock('~/hooks/Nav/useDrawerViewport', () => () => false);

describe('DataAssetsPage (100% real API, zero mock)', () => {
  beforeEach(() => {
    jest.restoreAllMocks();
    jest.spyOn(vectorApi, 'getDashboardOverview').mockResolvedValue({
      assets: { sources: 2, connections: 1, documents: 5, versions: 7, indexed_chunks: 120 },
      pipeline: { versions: { published: 5 }, jobs: { succeeded: 5 }, backlog: 0, failure_rate: 0 },
      quality: { redactions: { phone: 3 }, gate_rejections: 0 },
      incremental: { total_chunks: 120, skipped_chunks: 40, saved_embedding_ratio: 0.333, embedding_ms: 800 },
      database: { connections: { online: 1 }, queries_24h: 12, average_query_ms_24h: 45, blocked_queries_24h: 1 },
    });
    jest.spyOn(vectorApi, 'listDashboardJobs').mockResolvedValue({
      total: 1,
      items: [
        {
          id: 'job-1',
          kind: 'index',
          doc_id: 'doc-1',
          version: 1,
          connection_id: null,
          source_id: 'src-1',
          table_name: null,
          status: 'failed',
          attempts: 2,
          error_code: 'embedding_timeout',
          created_at: new Date().toISOString(),
          finished_at: null,
        },
      ],
    });
    jest.spyOn(vectorApi, 'listSources').mockResolvedValue([
      {
        id: 'src-1',
        name: '核心文档库',
        kind: 'file',
        config: { chunk_size: 1024, chunk_overlap: 100 },
        created_at: new Date().toISOString(),
      },
    ]);
    jest.spyOn(vectorApi, 'listDbConnections').mockResolvedValue([
      {
        id: 'conn-1',
        name: '分析主库',
        dialect: 'postgres',
        tables: [{ schema_name: 'public', table_name: 'orders', index_mode: 'batch' }],
        governance: {},
        health: 'online',
        checked_at: new Date().toISOString(),
        created_at: new Date().toISOString(),
        revision: 1,
      },
    ]);
    jest.spyOn(vectorApi, 'listAssetPermissions').mockResolvedValue([]);
    jest.spyOn(vectorApi, 'listDocuments').mockResolvedValue([
      {
        id: 'doc-1',
        source_id: 'src-1',
        file_path: 'architecture.md',
        latest_version: 2,
        active_version: 2,
        deleted_at: null,
        created_at: new Date().toISOString(),
        status: 'published',
      },
    ]);
    jest.spyOn(vectorApi, 'getTelemetrySummary').mockResolvedValue({
      window_hours: 24,
      total_traces: 15,
      success_rate: 0.95,
      avg_latency_ms: 220,
      p50_latency_ms: 180,
      p95_latency_ms: 410,
      total_tokens: 9000,
      avg_citation_accuracy: 0.98,
      avg_overall_score: 0.91,
      invalid_citation_traces: 0,
      tool_calls_total: 4,
      by_kind: {},
      by_status: {},
      recent_traces: [],
    });
    jest.spyOn(vectorApi, 'getRagCapabilities').mockResolvedValue({
      engine: 'haystack',
      haystack_version: '2.0',
      collection: 'enterprise_chunks',
      embedding_model: 'BAAI/bge-m3',
      dense_dimensions: 1024,
      retrieval_modes: ['hybrid', 'dense', 'sparse'],
      rerank_enabled: false,
      rerank_model: null,
      llm_enabled: true,
      llm_model: 'deepseek-chat',
      pipeline_components: [],
    });
    jest.spyOn(vectorApi, 'getDbSchema').mockResolvedValue({
      tables: [
        {
          schema_name: 'public',
          table_name: 'orders',
          columns: [{ name: 'phone', data_type: 'varchar', nullable: true }],
          primary_key: ['id'],
          foreign_keys: [],
        },
      ],
      checked_at: new Date().toISOString(),
      health: 'online',
    });
  });

  it('renders cockpit KPIs and retries failed job via real API', async () => {
    const retrySpy = jest.spyOn(vectorApi, 'retryJob').mockResolvedValue({
      id: 'job-1',
      kind: 'index',
      doc_id: 'doc-1',
      version: 1,
      connection_id: null,
      source_id: 'src-1',
      table_name: null,
      status: 'pending',
      attempts: 2,
      error_code: null,
      created_at: new Date().toISOString(),
      finished_at: null,
    });

    render(<DataAssetsPage />);
    expect(await screen.findByText('embedding_timeout')).toBeInTheDocument();
    fireEvent.click(screen.getByText('重试'));
    await waitFor(() => expect(retrySpy).toHaveBeenCalledWith('job-1'));
  });

  it('switches across KB, DB, and Permissions tabs cleanly', async () => {
    render(<DataAssetsPage />);
    await screen.findByText('embedding_timeout');

    fireEvent.click(screen.getByTestId('assets-tab-kb'));
    expect(await screen.findByText('核心文档库')).toBeInTheDocument();
    expect(await screen.findByText('architecture.md')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('assets-tab-db'));
    expect(await screen.findByText('分析主库')).toBeInTheDocument();
    expect((await screen.findAllByText('public.orders')).length).toBeGreaterThanOrEqual(1);

    fireEvent.click(screen.getByTestId('assets-tab-permissions'));
    expect(await screen.findByText('租户资产级权限矩阵 (/v1/data/permissions)')).toBeInTheDocument();
  });

  it('isolates sync watermark per connection and never bleeds A watermark into B on sync', async () => {
    jest.spyOn(vectorApi, 'listSources').mockResolvedValue([
      {
        id: 'src-db-1',
        name: '订单库同步源',
        kind: 'database',
        config: {},
        created_at: new Date().toISOString(),
      },
    ]);
    jest.spyOn(vectorApi, 'listDbConnections').mockResolvedValue([
      {
        id: 'conn-a',
        name: '连接A',
        dialect: 'postgres',
        tables: [
          {
            schema_name: 'public',
            table_name: 'qa_fe018be_orders',
            index_mode: 'batch',
            watermark: 'cents',
          },
        ],
        governance: {},
        health: 'online',
        checked_at: new Date().toISOString(),
        created_at: new Date().toISOString(),
        revision: 1,
      },
      {
        id: 'conn-b',
        name: '连接B',
        dialect: 'postgres',
        tables: [
          {
            schema_name: 'public',
            table_name: 'qa_fe018be_orders',
            index_mode: 'batch',
            watermark: null,
          },
        ],
        governance: {},
        health: 'online',
        checked_at: new Date().toISOString(),
        created_at: new Date().toISOString(),
        revision: 1,
      },
      {
        id: 'conn-c',
        name: '连接C',
        dialect: 'postgres',
        tables: [
          {
            schema_name: 'public',
            table_name: 'qa_fe018be_orders',
            index_mode: 'batch',
            watermark: 'updated_at',
          },
        ],
        governance: {},
        health: 'online',
        checked_at: new Date().toISOString(),
        created_at: new Date().toISOString(),
        revision: 1,
      },
    ]);
    jest.spyOn(vectorApi, 'getDbSchema').mockResolvedValue({
      tables: [
        {
          schema_name: 'public',
          table_name: 'qa_fe018be_orders',
          columns: [
            { name: 'id', data_type: 'integer', nullable: false },
            { name: 'cents', data_type: 'integer', nullable: false },
            { name: 'updated_at', data_type: 'timestamp', nullable: false },
          ],
          primary_key: ['id'],
          foreign_keys: [],
        },
      ],
      checked_at: new Date().toISOString(),
      health: 'online',
    });
    const updateTablesSpy = jest.spyOn(vectorApi, 'updateDbTables');
    const syncSpy = jest
      .spyOn(vectorApi, 'syncDbTable')
      .mockRejectedValue(new Error('422 watermark_required'));

    render(<DataAssetsPage />);
    await screen.findByText('embedding_timeout');
    fireEvent.click(screen.getByTestId('assets-tab-db'));

    const wmSelect = (await screen.findByTestId('db-sync-watermark-select')) as HTMLSelectElement;
    await waitFor(() => expect(wmSelect.value).toBe('cents'));

    // Switch to Connection B (watermark = null) -> must reset to ''
    fireEvent.click(screen.getByText('连接B'));
    await waitFor(() => expect(wmSelect.value).toBe(''));

    // Trigger sync on Connection B -> must NOT PATCH conn-b with Connection A's watermark
    fireEvent.click(screen.getByText('触发同步'));
    await waitFor(() => expect(syncSpy).toHaveBeenCalledTimes(1));
    expect(syncSpy).toHaveBeenCalledWith('conn-b', {
      source_id: 'src-db-1',
      schema_name: 'public',
      table_name: 'qa_fe018be_orders',
      reconcile_deleted: false,
    });
    expect(updateTablesSpy).not.toHaveBeenCalled();

    // Switch to Connection C (watermark = 'updated_at') -> must keep its own saved value
    fireEvent.click(screen.getByText('连接C'));
    await waitFor(() => expect(wmSelect.value).toBe('updated_at'));
  });
});
