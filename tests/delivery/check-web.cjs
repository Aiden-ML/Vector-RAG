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
  await expect(page.getByRole('link', { name: question, exact: true })).toBeVisible();
  await expect(conversation.getByText(question, { exact: true })).toBeVisible();
  await expect(conversation.getByText(answer, { exact: true })).toBeVisible();
  console.log('PASS browser model selection, answer streaming and chat history after reload');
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
    const history = page.getByRole('button', {
      name: /对话历史|Conversation History/i,
    });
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
    await page.getByRole('button', { name: /资产管理|Data Assets/i }).click();
    await expect(page.getByTestId('data-cockpit-grid')).toBeVisible({
      timeout: 20000,
    });
    await expect(page.getByTestId('assets-backend-error')).toHaveCount(0);
    await page.getByTestId('header-create-kb').click();
    await expect(page.getByRole('dialog').last()).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog').last()).toBeHidden();
    await page.getByTestId('header-create-db').click();
    await expect(page.getByRole('dialog').last()).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog').last()).toBeHidden();
    console.log('PASS browser data dashboard and both create forms');
    await page.getByRole('button', { name: /评测看板|Evaluation Hub/i }).click();
    const iframe = page.getByTestId('eval-phoenix-iframe');
    const frame = page.frameLocator('[data-testid="eval-phoenix-iframe"]');
    await expect(iframe).toBeVisible({ timeout: 20000 });
    for (const [id, path] of [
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
