const http = require('http');
const https = require('https');
const { URL } = require('url');
const jwt = require('jsonwebtoken');
const cookies = require('cookie');

const phoenixAssistantTurn = /^\/v1\/agent_sessions\/[^/]+\/(chat|compact)$/;

function vectorJwtSettings() {
  return {
    secret: process.env.VRAG_JWT_SECRET || 'vector-rag-local-dev-jwt-secret-change-me-32b',
    issuer: process.env.VRAG_JWT_ISSUER || 'vector',
    audience: process.env.VRAG_JWT_AUDIENCE || 'vector-data',
  };
}

function mintVectorJwtFromLibreChatCookie(req, extraClaims = {}) {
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
    return jwt.sign({ sub: cleanSub, ...extraClaims }, secret, {
      algorithm: 'HS256',
      issuer,
      audience,
      expiresIn: 300,
    });
  } catch {
    return null;
  }
}

function delegateAssistantActor(req) {
  const purpose = 'phoenix-assistant';
  const model = req.headers['x-vector-assistant-model'];
  const selection = model === undefined ? {} : { model_configuration_id: model };
  if (
    model !== undefined &&
    (typeof model !== 'string' || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(model))
  ) {
    return null;
  }
  const authorization = req.headers.authorization;
  if (!authorization) {
    return mintVectorJwtFromLibreChatCookie(req, { purpose, ...selection });
  }
  const bearer = /^Bearer (\S+)$/i.exec(authorization);
  if (!bearer) return null;
  try {
    const { secret, issuer, audience } = vectorJwtSettings();
    const claims = jwt.verify(bearer[1], secret, { algorithms: ['HS256'], issuer, audience });
    if (
      claims.purpose ||
      typeof claims.exp !== 'number' ||
      !/^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$/.test(claims.sub ?? '')
    ) {
      return null;
    }
    return jwt.sign({ sub: claims.sub, purpose, ...selection }, secret, {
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
function createVectorApiProxy(targetBaseUrl, options = {}) {
  const resolved = (targetBaseUrl || process.env.VECTOR_API_URL || 'http://127.0.0.1:8000').replace(
    /\/+$/,
    '',
  );
  const target = new URL(resolved);
  const client = target.protocol === 'https:' ? https : http;
  const { serviceName = 'vector-api', stripPrefix = '' } = options;

  return function vectorApiProxy(req, res) {
    let upstreamPath = req.originalUrl || req.url;
    if (stripPrefix && upstreamPath.startsWith(stripPrefix)) {
      upstreamPath = upstreamPath.slice(stripPrefix.length) || '/';
    }
    const headers = { ...req.headers, host: target.host };
    delete headers['accept-encoding'];
    if (serviceName === 'phoenix') {
      // 嵌入的评测服务使用它自己的会话 Cookie。
      const phoenixCookies = (headers.cookie || '')
        .split(';')
        .map((part) => part.trim())
        .filter((part) => part.startsWith('phoenix-'))
        .join('; ');
      if (phoenixCookies) {
        headers.cookie = phoenixCookies;
      } else {
        delete headers.cookie;
      }
      delete headers.authorization;
      // 忽略浏览器送来的委托身份。只有已登录的 Vector 回合可以访问内部模型路由。
      delete headers['x-vector-assistant-token'];
      delete headers['x-vector-assistant-model'];
      if (req.method === 'POST' && phoenixAssistantTurn.test(upstreamPath.split('?')[0])) {
        const actor = delegateAssistantActor(req);
        if (!actor) {
          res.statusCode = 401;
          res.setHeader('content-type', 'application/json');
          res.end(JSON.stringify({ detail: 'Vector authentication is required' }));
          return;
        }
        headers['x-vector-assistant-token'] = actor;
        upstreamPath = `/vector-assistant${upstreamPath}`;
      }
    }
    // 浏览器还没有 Vector JWT 时，使用已经验证的网页会话签发令牌。
    if (
      serviceName !== 'phoenix' &&
      !headers['authorization'] &&
      !upstreamPath.startsWith('/v1/auth/')
    ) {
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
