import {
  buildVectorAuthHeaders,
  getVectorUserId,
  setVectorJwtToken,
  setVectorUserId,
  VectorApiError,
  vectorApi,
} from './vectorApi';

describe('vectorApi client', () => {
  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
  });

  it('defaults to demo-user and sends X-User-ID header', () => {
    expect(getVectorUserId()).toBe('demo-user');
    const headers = buildVectorAuthHeaders();
    expect(headers.get('X-User-ID')).toBe('demo-user');
    expect(headers.get('Authorization')).toBeNull();
  });

  it('switches tenant X-User-ID and prioritizes Bearer JWT when set', () => {
    setVectorUserId('tenant_alpha');
    expect(buildVectorAuthHeaders().get('X-User-ID')).toBe('tenant_alpha');

    setVectorJwtToken('test-jwt-token');
    const authHeaders = buildVectorAuthHeaders();
    expect(authHeaders.get('Authorization')).toBe('Bearer test-jwt-token');
    expect(authHeaders.get('X-User-ID')).toBeNull();
  });

  it('parses structured VectorError responses', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 422,
      json: async () => ({
        code: 'invalid_dsn',
        message: 'Bad DSN',
        request_id: 'req-123',
      }),
    }) as unknown as typeof fetch;

    await expect(vectorApi.listSources()).rejects.toMatchObject({
      name: 'VectorApiError',
      status: 422,
      code: 'invalid_dsn',
      message: 'Bad DSN',
      requestId: 'req-123',
    });
  });

  it('calls real FastAPI /v1/models and /v1/data/permissions endpoints', async () => {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => [],
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    await vectorApi.listUserModels();
    await vectorApi.listAssetPermissions({ asset_type: 'source' });

    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      '/v1/models',
      expect.objectContaining({ headers: expect.any(Headers) }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      '/v1/data/permissions?asset_type=source',
      expect.objectContaining({ headers: expect.any(Headers) }),
    );
  });

  it('submits graph recall with the selected knowledge-base scope', async () => {
    const fetchMock = jest.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
    global.fetch = fetchMock as unknown as typeof fetch;
    const query = {
      query: 'ORD-42 合同条款',
      mode: 'hybrid_graph' as const,
      filters: { source_ids: ['kb-a'] },
    };

    await vectorApi.ragSearch(query);

    expect(fetchMock).toHaveBeenCalledWith(
      '/v1/rag/search',
      expect.objectContaining({ method: 'POST', body: JSON.stringify(query) }),
    );
  });
});
