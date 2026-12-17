import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import useVectorChat from '../useVectorChat';
import { vectorApi } from '~/services/vectorApi';

jest.mock('~/components/Chat/Input/Composer/VectorPermissionsAndEffort', () => ({
  readStoredPermission: () => 'auto',
}));

test('feeds Vector responses into native message rows and restores the linked session', async () => {
  const previousUrl = window.location.href;
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  let finish!: () => void;
  const pending = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const ask = jest
    .spyOn(vectorApi, 'agentChatStream')
    .mockImplementation(async (request, handlers) => {
      handlers.onEvent('step', {
        tool_name: 'vector_query_database',
        status: 'succeeded',
        duration_ms: 12,
      });
      handlers.onEvent('delta', { text: 'hello' });
      await pending;
      handlers.onEvent('delta', { text: ' from Vector' });
      handlers.onEvent('final', {
        session_id: request.session_id,
        run_id: 'run-1',
        answer: 'hello from Vector',
        pending_approvals: [],
      });
    });
  const restore = jest.spyOn(vectorApi, 'getAgentSession').mockImplementation(async (id) => ({
    session_id: id,
    title: 'Hi',
    parent_session_id: null,
    branched_from_run_id: null,
    branched_from_run_index: null,
    created_at: null,
    updated_at: null,
    run_count: 1,
    messages: [
      { role: 'user', content: 'Hi' },
      { role: 'assistant', content: 'hello from Vector' },
    ],
  }));
  try {
    const projectId = 'a'.repeat(24);
    const first = renderHook(() => useVectorChat('deepseek-flash', projectId), { wrapper });
    act(() => {
      first.result.current.send('Hi');
    });
    expect(ask.mock.calls[0][0].project_id).toBe(projectId);
    expect(ask.mock.calls[0][0].stream_plain_text).toBe(true);
    expect(first.result.current.running).toBe(true);
    expect(first.result.current.messages[1].text).toBe('hello');
    expect(first.result.current.messages[1].content?.[0]).toMatchObject({
      think: expect.stringContaining('执行只读查询 · 完成'),
    });
    await act(async () => finish());
    await waitFor(() => expect(first.result.current.running).toBe(false));
    const [question, reply] = first.result.current.messages;
    expect(reply).toMatchObject({ parentMessageId: question.messageId, text: 'hello from Vector' });
    const sessionId = new URL(window.location.href).searchParams.get('vectorSession');
    expect(sessionId).toBe(question.conversationId);
    first.unmount();

    const reopened = renderHook(() => useVectorChat('deepseek-flash'), { wrapper });
    await waitFor(() => expect(reopened.result.current.messages).toHaveLength(2));
    expect(restore).toHaveBeenCalledWith(sessionId);
  } finally {
    window.history.replaceState(null, '', previousUrl);
    ask.mockRestore();
    restore.mockRestore();
    client.clear();
  }
});

test('streams a labeled draft and replaces it with only the verified result', async () => {
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  let finish!: () => void;
  const pending = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const ask = jest
    .spyOn(vectorApi, 'agentChatStream')
    .mockImplementation(async (body, handlers) => {
      handlers.onEvent('draft', { text: '草稿' });
      handlers.onEvent('draft', { text: '内容' });
      handlers.onEvent('verifying', {});
      await pending;
      handlers.onEvent('final', {
        session_id: body.session_id,
        answer: '终稿',
        pending_approvals: [],
      });
    });
  const url = window.location.href;
  try {
    const { result } = renderHook(() => useVectorChat('deepseek-flash'), { wrapper });
    act(() => {
      result.current.send('问题');
    });
    expect(ask.mock.calls[0][0].stream_draft).toBe(true);
    expect(result.current.messages[1].text).toMatch(/正在核验引用.*待核验[\s\S]*草稿内容/);
    await act(async () => finish());
    expect(result.current.messages[1].text).toBe('终稿');
  } finally {
    window.history.replaceState(null, '', url);
    ask.mockRestore();
    client.clear();
  }
});

test('reruns an edited turn from the preceding run without rewriting the source session', async () => {
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const project = 'a'.repeat(24);
  const url = window.location.href;
  const branchId = 'b'.repeat(32);
  const branch = jest.spyOn(vectorApi, 'branchAgentSession').mockResolvedValue({
    session_id: branchId,
    title: 'branch',
    messages: [],
    parent_session_id: null,
    branched_from_run_index: 0,
    branched_from_run_id: null,
    run_count: 1,
    created_at: null,
    updated_at: null,
  });
  const ask = jest
    .spyOn(vectorApi, 'agentChatStream')
    .mockImplementation(async (body, handlers) => {
      handlers.onEvent('final', {
        session_id: body.session_id,
        answer: 'response',
        pending_approvals: [],
      });
    });
  try {
    const { result } = renderHook(() => useVectorChat('deepseek-flash', project), { wrapper });
    await act(async () => {
      result.current.send('first');
    });
    await act(async () => {
      result.current.send('second');
    });
    const source = result.current.messages[0].conversationId;
    await act(async () => {
      result.current.rerun(result.current.messages[2].messageId, 'changed');
    });
    expect(branch).toHaveBeenCalledWith(source, expect.objectContaining({ from_run_index: 0 }));
    expect(ask.mock.calls[2][0]).toMatchObject({
      session_id: branchId,
      project_id: project,
      message: 'changed',
    });
    expect(result.current.messages.map((row) => row.text)).toEqual([
      'first',
      'response',
      'changed',
      'response',
    ]);
    await act(async () => {
      result.current.rerun(result.current.messages[1].messageId);
    });
    expect(ask.mock.calls[3][0].message).toBe('first');
    expect(ask.mock.calls[3][0].session_id).not.toBe(source);
    expect(result.current.messages).toHaveLength(2);
  } finally {
    window.history.replaceState(null, '', url);
    branch.mockRestore();
    ask.mockRestore();
    client.clear();
  }
});
