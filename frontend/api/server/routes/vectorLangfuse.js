const { createHmac, timingSafeEqual } = require('node:crypto');
const express = require('express');
const { logger } = require('@librechat/data-schemas');
const {
  buildLangfuseConfig,
  getLangfuseSampleRate,
  isEnabled,
  usesLangfuseMultiTenantRouting,
} = require('@librechat/api');
const { getAppConfig } = require('~/server/services/Config');

const router = express.Router();
const protobuf = 'application/x-protobuf';

/** 只接受 Vector 运行指标导出器派生的专用凭据。 */
function authorizeExporter(req, res, next) {
  const secret = process.env.VRAG_JWT_SECRET;
  const token = /^Bearer ([a-f0-9]{64})$/.exec(req.headers.authorization ?? '')?.[1];
  if (!secret || Buffer.byteLength(secret) < 32 || !token) {
    return res.sendStatus(401);
  }
  const expected = createHmac('sha256', secret).update('vector-langfuse-otlp-v1').digest();
  if (!timingSafeEqual(expected, Buffer.from(token, 'hex'))) {
    return res.sendStatus(401);
  }
  if (usesLangfuseMultiTenantRouting() || isEnabled(process.env.TRUST_TENANT_HEADER)) {
    return res.sendStatus(204);
  }
  return next();
}

router.post(
  '/v1/traces',
  authorizeExporter,
  express.raw({ type: protobuf, limit: '512kb', inflate: false }),
  async (req, res) => {
    if (!Buffer.isBuffer(req.body) || req.body.length === 0) {
      return res.sendStatus(415);
    }
    try {
      if (Math.random() >= getLangfuseSampleRate()) {
        return res.sendStatus(204);
      }
      // 此中继复用同一部署的连接。按租户路由需要指标携带可验证的租户身份。
      const appConfig = await getAppConfig({ failClosed: true });
      const destination = buildLangfuseConfig({ appConfig });
      if (
        destination.enabled === false ||
        !destination.baseUrl ||
        !destination.publicKey ||
        !destination.secretKey
      ) {
        return res.sendStatus(204);
      }
      const auth = Buffer.from(`${destination.publicKey}:${destination.secretKey}`).toString(
        'base64',
      );
      const headers = new Headers(destination.additionalHeaders);
      headers.set('Authorization', `Basic ${auth}`);
      headers.set('Content-Type', protobuf);
      headers.set('x-langfuse-ingestion-version', '4');
      const upstream = await fetch(
        `${destination.baseUrl.replace(/\/+$/, '')}/api/public/otel/v1/traces`,
        {
          method: 'POST',
          body: req.body,
          headers,
          redirect: 'error',
          signal: AbortSignal.timeout(4000),
        },
      );
      await upstream.body?.cancel();
      if (!upstream.ok) {
        logger.warn('Vector Langfuse trace export rejected', { status: upstream.status });
        return res.sendStatus(502);
      }
      return res.sendStatus(204);
    } catch (error) {
      logger.warn('Vector Langfuse trace export failed', { name: error?.name });
      return res.sendStatus(502);
    }
  },
);

module.exports = router;
