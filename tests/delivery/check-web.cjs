const { chromium } = require('../../frontend/node_modules/playwright');
const { expect: playwrightExpect } = require('../../frontend/node_modules/@playwright/test');
const { randomBytes } = require('node:crypto');
const gateway = new URL(process.argv[2] ?? 'http://127.0.0.1:3080');
if (
  gateway.protocol !== 'http:' ||
  !['127.0.0.1', 'localhost', '[::1]'].includes(gateway.hostname)
) {
  throw new Error('Use an isolated gateway on loopback.');
}
const base = gateway.origin;
const expect = playwrightExpect.configure({ timeout: 20000 });

/** Add the local demo model to the test account and verify the browser's chat path. */
async function checkChat(page, fixtureUrl) {
  const token = await page.evaluate(() => localStorage.getItem('vector_jwt_token'));
  expect(token !== null).toBe(true);
  const model = await page.request.post('/v1/models', {
    headers: { Authorization: `Bearer ${token}` },
    data: {
      name: 'Demo fixture',
      provider_id: 'openai',
      model_id: 'vector-demo-chat',
      protocol: 'openai',
      base_url: fixtureUrl,
      api_key: 'vector-demo-model',
      is_default: false,
    },
  });
  expect(model.status()).toBe(201);

  await page.reload();
  const picker = page.getByRole('button', { name: /选择模型|Select model/i });
  await picker.click();
  await page.getByRole('menu').getByText('vector-demo-chat', { exact: true }).click();
  await expect(picker).toContainText('vector-demo-chat');
  const question = 'Say a short hello to the delivery checker.';
  const answer = 'Completed Vector Agent turn cleanly.';
  const conversation = page.getByRole('main');
  await page.getByRole('textbox', { name: /消息输入|Message input/i }).fill(question);
  const streamPromise = page.waitForResponse((response) =>
    response.url().endsWith('/v1/agent/chat/stream'),
  );
  await page.getByRole('button', { name: /发送消息|Send message/i }).click();
  const stream = await streamPromise;
  expect(stream.status()).toBe(200);
  expect(stream.headers()['content-type']).toContain('text/event-stream');
  const events = await stream.text();
  expect(events).toMatch(/^event: delta/m);
  expect(events).toMatch(/^event: final/m);
  await expect(conversation.getByText(answer, { exact: true })).toBeVisible();
  await expect(page).toHaveURL(/vectorSession=/);

  await page.reload();
  // The sidebar keeps a short title while the transcript retains the complete message.
  const sessionId = new URL(page.url()).searchParams.get('vectorSession');
  expect(sessionId).toBeTruthy();
  const historyLink = page.getByRole('link', { name: question.slice(0, 32), exact: true }).first();
  await expect(historyLink).toBeVisible();
  await expect(historyLink).toHaveAttribute('href', new RegExp('vectorSession=' + sessionId));
  await expect(conversation.getByText(question, { exact: true })).toBeVisible();
  await expect(conversation.getByText(answer, { exact: true })).toBeVisible();
  console.log('PASS browser model selection, answer streaming and chat history after reload');
}

/** Run the actual Agent tool against a public reference page when outbound access is available. */
async function checkPublicWebTool(page) {
  const referenceUrl = 'https://www.iana.org/help/example-domains';
  const token = await page.evaluate(() => localStorage.getItem('vector_jwt_token'));
  expect(token !== null).toBe(true);
  const response = await page.request.post('/v1/agent/chat', {
    headers: { Authorization: `Bearer ${token}` },
    data: { message: `Read ${referenceUrl}`, enable_memory: false },
    timeout: 45000,
  });
  expect(response.status()).toBe(200);
  const { steps } = await response.json();
  const step = steps.find((entry) => entry.tool_name === 'vector_fetch_webpage');
  expect(step).toMatchObject({ arguments: { url: referenceUrl }, status: 'succeeded' });
  expect(step.summary).toMatch(/^HTTP 200 \([1-9]\d* chars\)$/);
  console.log('PASS Agent reads the public IANA reference page: ' + step.summary);
}

/** Create and publish a document through the authenticated browser. */
async function checkKnowledgeBase(page) {
  const name = 'QA order policy library';
  await page.getByTestId('header-create-kb').click();
  await page.getByTestId('create-kb-name').fill(name);
  const sourcePending = waitForPost(page, '/v1/data/sources');
  await page.getByTestId('create-kb-submit').click();
  const source = await sourcePending;
  expect(source.status()).toBe(201);
  const { id: sourceId } = await source.json();

  const library = page.getByTestId('kb-management-view');
  await expect(library.getByText(name, { exact: true })).toBeVisible();
  await page.getByTestId('kb-upload-btn').click();
  await page.getByTestId('upload-doc-file-input').setInputFiles({
    name: 'qa-policy.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from('# Order approvals\n\nOrders above 1,000 USD need finance approval.'),
  });
  const uploadPending = waitForPost(page, `/v1/data/sources/${sourceId}/documents`);
  await page.getByTestId('upload-doc-submit').click();
  const upload = await uploadPending;
  expect(upload.status()).toBe(202);
  const document = await upload.json();
  const token = await page.evaluate(() => localStorage.getItem('vector_jwt_token'));
  expect(token !== null).toBe(true);
  await expect
    .poll(
      async () => {
        const response = await page.request.get(`/v1/data/documents/${document.doc_id}/versions`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (!response.ok()) return response.status();
        const versions = await response.json();
        return versions.find((entry) => entry.version === document.version)?.status;
      },
      { timeout: 45000 },
    )
    .toBe('published');
  await expect(library.getByText('qa-policy.md', { exact: true })).toBeVisible();
  await page.getByTestId('assets-back-dashboard').click();
  await expect(page.getByTestId('data-cockpit-grid')).toBeVisible();
  console.log('PASS browser creates a knowledge base and publishes a document');
}

function waitForPost(page, path) {
  return page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && new URL(response.url()).pathname === path,
  );
}

/** Probe and save the read-only orders fixture in the test account's catalog. */
async function checkDatabase(page, ordersPort) {
  const name = 'QA read-only orders';
  const connectionFields = {
    name,
    host: '127.0.0.1',
    port: ordersPort,
    database: 'vector_orders',
    username: 'vector_example_read',
    password: 'vector-example-read',
  };
  for (const [field, value] of Object.entries(connectionFields)) {
    await page.getByTestId(`create-db-${field}`).fill(value);
  }
  const probePending = waitForPost(page, '/v1/data/db-connections/probe-preview');
  await page.getByTestId('create-db-test-btn').click();
  const probe = await probePending;
  expect(probe.status()).toBe(200);
  expect((await probe.json()).tables).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ schema_name: 'public', table_name: 'orders' }),
    ]),
  );

  const connectionPending = waitForPost(page, '/v1/data/db-connections');
  await page.getByTestId('create-db-submit').click();
  const connection = await connectionPending;
  expect(connection.status()).toBe(201);
  const { id } = await connection.json();
  await expect(
    page.getByTestId(`db-source-item-${id}`).getByRole('cell', { name }).first(),
  ).toBeVisible();
  console.log('PASS browser probes PostgreSQL and saves the read-only orders connection');
}

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({
    baseURL: base,
    viewport: { width: 1440, height: 900 },
  });
  page.setDefaultTimeout(18000);
  try {
    const username = 'browserqa' + randomBytes(4).toString('hex');
    const email = username + '@example.test';
    const password = 'Aa1!' + randomBytes(16).toString('hex');
    const data = {
      name: 'Browser QA',
      email,
      username,
      password,
      confirm_password: password,
    };
    const response = await page.request.post('/api/auth/register', {
      data,
      headers: { Origin: base },
    });
    expect(response.status()).toBe(200);
    await page.goto('/login');
    await page.locator('a[href="/forgot-password"]').click();
    await expect(page).toHaveURL(/\/forgot-password$/);
    await expect(page.locator('input[type="password"]')).toHaveCount(0);
    console.log('PASS browser forgot-password opens identity verification without password fields');
    await page.goto('/login');
    await page.locator('#email').fill(email);
    await page.locator('#password').fill(password);
    await page.locator('#remember-me').click();
    const loginPromise = page.waitForResponse(
      (r) => r.request().method() === 'POST' && r.url().endsWith('/api/auth/login'),
    );
    await page.getByTestId('login-button').click();
    const login = await loginPromise;
    expect(login.status()).toBe(200);
    expect(login.request().postDataJSON().rememberMe).toBe(true);
    await expect(page).toHaveURL(/\/chat(?:\/|$)/, { timeout: 20000 });
    console.log('PASS browser login reaches chat and sends Remember me');
    await expect(
      page.getByRole('complementary', {
        name: /账号恢复设置提醒|Account recovery setup reminder/i,
      }),
    ).toBeVisible();
    const history = page.getByRole('button', { name: /对话历史|Chat History/i });
    await expect(history).toHaveAttribute('aria-pressed', 'true');
    await history.click();
    await expect(history).toHaveAttribute('aria-pressed', 'false');
    await history.click();
    await expect(history).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByRole('button', { name: /发送消息|Send message/i })).toBeDisabled();
    console.log('PASS browser sidebar toggles and unconfigured composer disables send');
    const fixtureUrl = process.argv[3];
    if (fixtureUrl) {
      await checkChat(page, fixtureUrl);
    }
    if (process.env.VECTOR_DELIVERY_CHECK_PUBLIC_WEB === '1') {
      await checkPublicWebTool(page);
    }
    await page.getByRole('button', { name: /资产管理|Data Assets/i }).click();
    await expect(page.getByTestId('data-cockpit-grid')).toBeVisible({
      timeout: 20000,
    });
    await expect(page.getByTestId('assets-backend-error')).toHaveCount(0);
    await checkKnowledgeBase(page);
    await page.getByTestId('header-create-db').click();
    const ordersPort = process.argv[4];
    if (ordersPort) {
      await checkDatabase(page, ordersPort);
    } else {
      await expect(page.getByRole('dialog').last()).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(page.getByRole('dialog').last()).toBeHidden();
      console.log('PASS browser opens and dismisses the database connection form');
    }
    await page.getByRole('button', { name: /评测看板|Evaluation Hub/i }).click();
    const iframe = page.getByTestId('eval-phoenix-iframe');
    const frame = page.frameLocator('[data-testid="eval-phoenix-iframe"]');
    await expect(iframe).toBeVisible({ timeout: 20000 });
    const navigation = page.getByRole('tablist', { name: /评测模块导航|Evaluation Modules/ });
    await expect(navigation.getByRole('tab')).toHaveCount(4);
    for (const [id, path] of [
      ['dashboards', 'dashboards'],
      ['tracing', 'projects'],
      ['datasets', 'datasets'],
      ['evaluators', 'evaluators'],
    ]) {
      await page.getByTestId('eval-nav-' + id).click();
      await expect
        .poll(() => page.frames().some((f) => f.url().includes('/phoenix/' + path)), {
          timeout: 20000,
        })
        .toBe(true);
      await expect(frame.locator('[data-testid="content"]')).toBeVisible({
        timeout: 20000,
      });
      console.log('PASS browser native Phoenix ' + path);
    }
    await page.getByTestId('eval-assistant-toggle').click();
    await expect(page.getByTestId('eval-assistant-toggle')).toHaveAttribute('aria-pressed', 'true');
    const acknowledge = frame.getByRole('button', { name: /确认并开始使用|Acknowledge/ });
    const picker = frame.getByTestId('eval-assistant-model-trigger');
    await expect(acknowledge.or(picker).first()).toBeVisible();
    if (await acknowledge.isVisible()) await acknowledge.click();
    await expect(picker).toBeVisible();
    console.log('PASS browser evaluation assistant toggles');
  } catch (error) {
    console.error('Browser URL:', page.url());
    throw error;
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
