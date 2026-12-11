const http = require('http');
const https = require('https');
const { URL } = require('url');

/**
 * Streaming HTTP/SSE reverse proxy forwarding /v1/* requests to the Vector-RAG FastAPI backend.
 * Mounted before body parsers and compression so multipart uploads and SSE streams flow unbuffered.
 */
function createVectorApiProxy(targetBaseUrl) {
  const resolved = (targetBaseUrl || process.env.VECTOR_API_URL || 'http://127.0.0.1:8000').replace(
    /\/+$/,
    '',
  );
  const target = new URL(resolved);
  const client = target.protocol === 'https:' ? https : http;

  return function vectorApiProxy(req, res) {
    const upstreamPath = req.originalUrl || req.url;
    const headers = { ...req.headers, host: target.host };
    delete headers['accept-encoding'];

    const upstreamReq = client.request(
      {
        protocol: target.protocol,
        hostname: target.hostname,
        port: target.port || (target.protocol === 'https:' ? 443 : 80),
        method: req.method,
        path: upstreamPath,
        headers,
      },
      (upstreamRes) => {
        const resHeaders = { ...upstreamRes.headers };
        if (String(resHeaders['content-type'] || '').includes('text/event-stream')) {
          resHeaders['cache-control'] = 'no-cache';
          resHeaders['x-accel-buffering'] = 'no';
        }
        res.writeHead(upstreamRes.statusCode || 502, resHeaders);
        upstreamRes.pipe(res);
      },
    );

    upstreamReq.on('error', (err) => {
      if (!res.headersSent) {
        res.status(502).json({
          code: 'vector_upstream_unavailable',
          message: `Vector API upstream (${resolved}) is unreachable: ${err.message}`,
        });
      } else {
        res.end();
      }
    });

    req.on('aborted', () => {
      upstreamReq.destroy();
    });

    req.pipe(upstreamReq);
  };
}

module.exports = { createVectorApiProxy };
