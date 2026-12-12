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
    (typeof model !== 'string' ||
      !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(model))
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
    if (serviceName === 'phoenix') {
      // The embedded service authenticates with its own cookies.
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
      // Never accept a delegated identity sent by the browser. Only signed-in
      // Vector turns enter the internal model-routing mount on Phoenix.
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
    // Automatically bridge authenticated LibreChat session cookies to a valid Vector JWT
    // when the browser has not yet acquired a dedicated Vector token (e.g. cold wake / OAuth).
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
