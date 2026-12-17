const http = require('http');
const jwt = require('jsonwebtoken');
const { createVectorApiProxy } = require('./vectorApiProxy');

describe('createVectorApiProxy', () => {
  let upstream;
  let proxyServer;
  let proxyPort;
  let upstreamClosedOnAbort = false;

  beforeAll((done) => {
    upstream = http.createServer((req, res) => {
      if (req.url === '/vector-assistant/v1/agent_sessions/test-session/chat') {
        res.writeHead(200, { 'content-type': 'application/json' });
        res.end(JSON.stringify(jwt.decode(req.headers['x-vector-assistant-token'])));
        return;
      }
      if (req.url === '/v1/eval/assistant-model/analyze') {
        res.writeHead(200, { 'content-type': 'application/json' });
        res.end(JSON.stringify(jwt.decode(req.headers.authorization?.split(' ')[1] || '')));
        return;
      }
      if (req.url === '/healthz') {
        res.writeHead(200, { 'content-type': 'application/json' });
        res.end(JSON.stringify({
          cookie: req.headers.cookie,
          authorized: !!req.headers.authorization,
        }));
        return;
      }
      if (req.url === '/v1/agent/capabilities') {
        res.writeHead(200, { 'content-type': 'application/json' });
        res.end(JSON.stringify({ llm_model: 'deepseek-chat', user_header: req.headers['x-user-id'] }));
        return;
      }
      if (req.url === '/v1/agent/chat/stream') {
        res.writeHead(200, { 'content-type': 'text/event-stream' });
        res.end('event: delta\ndata: {"text":"ok"}\n\n');
        return;
      }
      if (req.url === '/v1/agent/chat/drop') {
        res.writeHead(200, { 'content-type': 'text/event-stream' });
        res.write('event: delta\ndata: {"text":"partial"}\n\n');
        setTimeout(() => req.socket.destroy(), 30);
        return;
      }
      if (req.url === '/v1/agent/chat/slow') {
        res.writeHead(200, { 'content-type': 'text/event-stream' });
        res.write('event: delta\ndata: {"text":"start"}\n\n');
        const timer = setInterval(() => {
          if (!res.writableEnded) res.write('event: delta\ndata: {"text":"."}\n\n');
        }, 50);
        req.on('close', () => {
          clearInterval(timer);
          upstreamClosedOnAbort = true;
        });
        return;
      }
      res.writeHead(404);
      res.end();
    });
    upstream.listen(0, '127.0.0.1', () => {
      const upPort = upstream.address().port;
      const middleware = createVectorApiProxy(`http://127.0.0.1:${upPort}`);
      const phoenix = createVectorApiProxy(`http://127.0.0.1:${upPort}`, {
        serviceName: 'phoenix',
        stripPrefix: '/phoenix',
      });
      proxyServer = http.createServer((req, res) =>
        (req.url.startsWith('/phoenix/') ? phoenix : middleware)(req, res),
      );
      proxyServer.listen(0, '127.0.0.1', () => {
        proxyPort = proxyServer.address().port;
        done();
      });
    });
  });

  afterAll((done) => {
    proxyServer.close(() => upstream.close(done));
  });

  it('forwards the same account authorization to the evaluation assistant', async () => {
    const secret = process.env.VRAG_JWT_SECRET || 'vector-rag-local-dev-jwt-secret-change-me-32b';
    const token = jwt.sign({ sub: 'vector-owner' }, secret, {
      issuer: process.env.VRAG_JWT_ISSUER || 'vector',
      audience: process.env.VRAG_JWT_AUDIENCE || 'vector-data',
      expiresIn: 60,
    });
    const response = await fetch(`http://127.0.0.1:${proxyPort}/v1/eval/assistant-model/analyze`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
    });
    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({ sub: 'vector-owner' });
  });

  it('forwards only Phoenix session cookies on the Phoenix route', async () => {
    const response = await fetch(`http://127.0.0.1:${proxyPort}/phoenix/healthz`, {
      headers: {
        Cookie: 'refreshToken=local; phoenix-access-token=phoenix; connect.sid=local',
        Authorization: 'Bearer librechat',
      },
    });
    expect(await response.json()).toEqual({
      cookie: 'phoenix-access-token=phoenix',
      authorized: false,
    });
  });

  it('delegates assistant turns to the same Vector owner as the model catalog', async () => {
    const url = `http://127.0.0.1:${proxyPort}/phoenix/v1/agent_sessions/test-session/chat`;
    const forged = { 'x-vector-assistant-token': 'browser-controlled' };
    const denied = await fetch(url, { method: 'POST', headers: forged });
    expect(denied.status).toBe(401);

    const secret = process.env.VRAG_JWT_SECRET || 'vector-rag-local-dev-jwt-secret-change-me-32b';
    const token = jwt.sign({ sub: 'vector-owner' }, secret, {
      issuer: process.env.VRAG_JWT_ISSUER || 'vector',
      audience: process.env.VRAG_JWT_AUDIENCE || 'vector-data',
      expiresIn: 60,
    });
    const configurationId = '8a550581-02b0-4f1d-aa18-3536524b9519';
    const response = await fetch(url, {
      method: 'POST',
      headers: {
        ...forged,
        Authorization: `Bearer ${token}`,
        'X-Vector-Assistant-Model': configurationId,
      },
    });
    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({
      sub: 'vector-owner',
      purpose: 'phoenix-assistant',
      model_configuration_id: configurationId,
    });
  });

  it('forwards /v1 JSON requests and auth headers', async () => {
    const resp = await fetch(`http://127.0.0.1:${proxyPort}/v1/agent/capabilities`, {
      headers: { 'X-User-ID': 'tenant-qa' },
    });
    expect(resp.status).toBe(200);
    const data = await resp.json();
    expect(data).toEqual({ llm_model: 'deepseek-chat', user_header: 'tenant-qa' });
  });

  it('forwards /v1 SSE streams with x-accel-buffering disabled', async () => {
    const resp = await fetch(`http://127.0.0.1:${proxyPort}/v1/agent/chat/stream`, {
      method: 'POST',
      body: JSON.stringify({ message: 'hi' }),
    });
    expect(resp.status).toBe(200);
    expect(resp.headers.get('x-accel-buffering')).toBe('no');
    const text = await resp.text();
    expect(text).toContain('event: delta');
  });

  it('ends downstream promptly when upstream disconnects mid-SSE (D07)', async () => {
    const started = Date.now();
    try {
      const resp = await fetch(`http://127.0.0.1:${proxyPort}/v1/agent/chat/drop`);
      await resp.text();
    } catch {
      // fetch rejecting on mid-stream socket destroy is also expected and prompt
    }
    expect(Date.now() - started).toBeLessThan(1000);
  });

  it('closes upstream promptly when downstream client aborts (D07)', async () => {
    upstreamClosedOnAbort = false;
    const ctrl = new AbortController();
    const reqPromise = fetch(`http://127.0.0.1:${proxyPort}/v1/agent/chat/slow`, {
      signal: ctrl.signal,
    })
      .then(async (r) => {
        const reader = r.body.getReader();
        await reader.read();
        ctrl.abort();
      })
      .catch(() => {});
    await reqPromise;
    await new Promise((r) => setTimeout(r, 150));
    expect(upstreamClosedOnAbort).toBe(true);
  });
});
