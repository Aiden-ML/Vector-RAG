const http = require('http');
const https = require('https');
const { URL } = require('url');

/**
 * Streaming HTTP/SSE reverse proxy forwarding /v1/* requests to the Vector-RAG FastAPI backend.
 * Mounted before body parsers and compression so multipart uploads and SSE streams flow unbuffered.
 * Handles both upstream mid-stream disconnects and downstream client aborts immediately.
 */
function createVectorApiProxy(targetBaseUrl, options = {}) {
  const resolved = (targetBaseUrl || process.env.VECTOR_API_URL || 'http://127.0.0.1:8000').replace(
    /\/+$/,
    '',
  );
  const target = new URL(resolved);
  const client = target.protocol === 'https:' ? https : http;
  const { onDemandManager = null, serviceName = 'vector-api', stripPrefix = '' } = options;

  return function vectorApiProxy(req, res) {
    const forward = () => {
      if (onDemandManager) {
        onDemandManager.touch(serviceName);
      }
      let upstreamPath = req.originalUrl || req.url;
      if (stripPrefix && upstreamPath.startsWith(stripPrefix)) {
        upstreamPath = upstreamPath.slice(stripPrefix.length) || '/';
      }
    const headers = { ...req.headers, host: target.host };
    delete headers['accept-encoding'];

    let finished = false;
    let activeUpstreamRes = null;

    const cleanupUpstream = () => {
      if (activeUpstreamRes && !activeUpstreamRes.destroyed) {
        activeUpstreamRes.destroy();
      }
      if (!upstreamReq.destroyed) {
        upstreamReq.destroy();
      }
    };

    const endDownstream = (abortedMidStream = false) => {
      if (finished) return;
      finished = true;
      if (!res.headersSent) {
        res.status(502).json({
          code: 'vector_upstream_disconnected',
          message: `Vector API upstream (${resolved}) closed unexpectedly`,
        });
        return;
      }
      if (!res.writableEnded) {
        if (abortedMidStream && !res.destroyed) {
          res.destroy();
        } else {
          res.end();
        }
      }
    };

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
        activeUpstreamRes = upstreamRes;
        const resHeaders = { ...upstreamRes.headers };
        const isSse = String(resHeaders['content-type'] || '').includes('text/event-stream');
        if (isSse) {
          resHeaders['cache-control'] = 'no-cache';
          resHeaders['x-accel-buffering'] = 'no';
        }
        res.writeHead(upstreamRes.statusCode || 502, resHeaders);
        if (typeof res.flushHeaders === 'function') {
          res.flushHeaders();
        }

        upstreamRes.on('data', (chunk) => {
          if (!res.writableEnded && !res.destroyed) {
            res.write(chunk);
          }
        });
        upstreamRes.on('end', () => {
          endDownstream(!upstreamRes.complete);
        });
        upstreamRes.on('aborted', () => {
          endDownstream(true);
        });
        upstreamRes.on('error', () => {
          endDownstream(true);
        });
        upstreamRes.on('close', () => {
          if (!finished) {
            endDownstream(!upstreamRes.complete);
          }
        });
      },
    );

    upstreamReq.on('error', (err) => {
      if (finished) return;
      if (!res.headersSent) {
        finished = true;
        res.status(502).json({
          code: 'vector_upstream_unavailable',
          message: `Vector API upstream (${resolved}) is unreachable: ${err.message}`,
        });
      } else {
        endDownstream(true);
      }
    });

    req.on('aborted', () => {
      finished = true;
      cleanupUpstream();
    });

    res.on('close', () => {
      if (!res.writableEnded) {
        finished = true;
        cleanupUpstream();
      }
    });

      req.pipe(upstreamReq);
    };

    if (onDemandManager) {
      onDemandManager
        .ensureAwake(serviceName)
        .then(() => forward())
        .catch(() => forward());
      return;
    }

    forward();
  };
}

module.exports = { createVectorApiProxy };
