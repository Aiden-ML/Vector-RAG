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
  const ask = jest
    .spyOn(vectorApi, 'agentChatStream')
    .mockImplementation(async (request, handlers) => {
      handlers.onEvent('delta', { text: 'hello' });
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
    const first = renderHook(() => useVectorChat('deepseek-flash'), { wrapper });
    act(() => {
      first.result.current.send('Hi');
    });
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
