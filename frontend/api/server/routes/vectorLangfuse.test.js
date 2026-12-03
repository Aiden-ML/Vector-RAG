const { createHmac, randomBytes } = require('node:crypto');
const express = require('express');
const request = require('supertest');
const { buildLangfuseConfig, usesLangfuseMultiTenantRouting } = require('@librechat/api');
const { getAppConfig } = require('~/server/services/Config');
const router = require('./vectorLangfuse');

jest.mock('@librechat/api', () => ({
  buildLangfuseConfig: jest.fn(),
  getLangfuseSampleRate: () => 1,
  isEnabled: (value) => value === 'true',
  usesLangfuseMultiTenantRouting: jest.fn(),
}));
jest.mock('@librechat/data-schemas', () => ({ logger: { warn: jest.fn() } }));
jest.mock('~/server/services/Config', () => ({ getAppConfig: jest.fn(async () => ({})) }));

const app = express().use(router);
const relayPath = '/v1/traces';
const protobuf = Buffer.from([0x0a, 0x00]);
let authorization;

beforeEach(() => {
  const secret = randomBytes(32).toString('hex');
  jest.replaceProperty(process, 'env', { ...process.env, VRAG_JWT_SECRET: secret });
  const token = createHmac('sha256', secret).update('vector-langfuse-otlp-v1').digest('hex');
  authorization = `Bearer ${token}`;
  buildLangfuseConfig.mockReturnValue({
    publicKey: 'public-fixture',
    secretKey: 'secret-fixture',
    baseUrl: 'https://example.test',
  });
  usesLangfuseMultiTenantRouting.mockReturnValue(false);
  jest.spyOn(global, 'fetch').mockResolvedValue(new Response(null, { status: 200 }));
});

afterEach(() => {
  jest.restoreAllMocks();
  jest.clearAllMocks();
});

it('rejects an unsigned exporter before reading configuration', async () => {
  await request(app).post(relayPath).type('application/x-protobuf').send(protobuf).expect(401);
  expect(getAppConfig).not.toHaveBeenCalled();
});

it('does not use a deployment destination for tenant-scoped traffic', async () => {
  usesLangfuseMultiTenantRouting.mockReturnValue(true);
  await request(app).post(relayPath).set('Authorization', authorization).expect(204);
  expect(getAppConfig).not.toHaveBeenCalled();
});

it('forwards protobuf using the saved destination and its credentials', async () => {
  await request(app)
    .post(relayPath)
    .set('Authorization', authorization)
    .type('application/x-protobuf')
    .send(protobuf)
    .expect(204);
  expect(fetch).toHaveBeenCalledWith(
    'https://example.test/api/public/otel/v1/traces',
    expect.objectContaining({ body: protobuf, method: 'POST', redirect: 'error' }),
  );
  const headers = fetch.mock.calls[0][1].headers;
  expect(headers.get('authorization')).toBe(
    'Basic ' + Buffer.from('public-fixture:secret-fixture').toString('base64'),
  );
  expect(headers.get('x-langfuse-ingestion-version')).toBe('4');
});

it('acknowledges metrics locally when the saved connection is disabled', async () => {
  buildLangfuseConfig.mockReturnValue({ enabled: false });
  await request(app)
    .post(relayPath)
    .set('Authorization', authorization)
    .type('application/x-protobuf')
    .send(protobuf)
    .expect(204);
  expect(fetch).not.toHaveBeenCalled();
});
