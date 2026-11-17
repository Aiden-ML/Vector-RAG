const http = require('http');
const { createVectorApiProxy } = require('./vectorApiProxy');

describe('createVectorApiProxy', () => {
  let upstream;
  let proxyServer;
  let proxyPort;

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
});
