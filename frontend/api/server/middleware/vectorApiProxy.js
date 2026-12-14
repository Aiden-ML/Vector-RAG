const http = require('http');
const https = require('https');
const { URL } = require('url');
const jwt = require('jsonwebtoken');
const cookies = require('cookie');

function vectorJwtSettings() {
  return {
    secret: process.env.VRAG_JWT_SECRET || 'vector-rag-local-dev-jwt-secret-change-me-32b',
    issuer: process.env.VRAG_JWT_ISSUER || 'vector',
    audience: process.env.VRAG_JWT_AUDIENCE || 'vector-data',
  };
}

function mintVectorJwtFromLibreChatCookie(req) {
  try {
    const rawCookie = req.headers?.cookie;
    if (!rawCookie) return null;
    const parsed = cookies.parse(rawCookie);
    const refresh = parsed.refreshToken;
    if (!refresh) return null;
    const refreshSecret = process.env.JWT_REFRESH_SECRET;
    if (!refreshSecret) return null;
    const decoded = jwt.verify(refresh, refreshSecret);
    const rawId = decoded?.id || decoded?.sub;
    if (!rawId || typeof rawId !== 'string') return null;
    const cleanSub = rawId.replace(/[^a-zA-Z0-9_-]/g, '_').slice(0, 127);
    if (!cleanSub) return null;
    const { secret, issuer, audience } = vectorJwtSettings();
    return jwt.sign({ sub: cleanSub }, secret, {
      algorithm: 'HS256',
      issuer,
      audience,
      expiresIn: 300,
    });
  } catch {
    return null;
  }
}

/**
 * 将 /v1/* 的 HTTP 与 SSE 请求转发至 Vector FastAPI。
 * 在请求体解析和压缩中间件之前挂载，避免缓冲上传和 SSE 数据。
 * 任一端断开连接时立即结束对应请求。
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
    // 浏览器还没有 Vector JWT 时，使用已经验证的网页会话签发令牌。
    if (!headers['authorization'] && !upstreamPath.startsWith('/v1/auth/')) {
      const bridgedJwt = mintVectorJwtFromLibreChatCookie(req);
      if (bridgedJwt) {
        headers['authorization'] = `Bearer ${bridgedJwt}`;
      }
    }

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
}

module.exports = { createVectorApiProxy };
