const http = require('http');
const { createVectorApiProxy } = require('./vectorApiProxy');

describe('createVectorApiProxy', () => {
  let upstream;
  let proxyServer;
  let proxyPort;
  let upstreamClosedOnAbort = false;

  beforeAll((done) => {
    upstream = http.createServer((req, res) => {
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
      proxyServer = http.createServer((req, res) => middleware(req, res));
      proxyServer.listen(0, '127.0.0.1', () => {
        proxyPort = proxyServer.address().port;
        done();
      });
    });
  });

  afterAll((done) => {
    proxyServer.close(() => upstream.close(done));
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
