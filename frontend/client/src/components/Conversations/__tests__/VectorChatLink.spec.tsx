import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { HistoryRow } from '~/hooks/Chat/useVectorHistory';
import { vectorApi } from '~/services/vectorApi';
import VectorChatLink from '../VectorChatLink';

jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/services/vectorApi', () => ({
  vectorApi: { updateAgentSession: jest.fn(), deleteAgentSession: jest.fn() },
}));

function openMenu(archived = false) {
  const row = {
    conversationId: 'demo',
    title: '审批',
    vectorHref: '/chat?vectorSession=demo',
    vectorArchived: archived,
  } as HistoryRow;
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient()}>
        <VectorChatLink row={row} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  expect(screen.getByRole('link')).toHaveClass('no-underline', 'font-normal');
  fireEvent.click(screen.getByRole('button', { name: '对话操作：审批' }));
}

beforeEach(() => jest.clearAllMocks());

test.each([
  ['置顶', { pinned: true }],
  ['归档', { archived: true }],
  ['取消归档', { archived: false }],
] as const)('updates %s without navigating', async (label, changes) => {
  openMenu(label === '取消归档');
  fireEvent.click(await screen.findByText(label));
  await waitFor(() => expect(vectorApi.updateAgentSession).toHaveBeenCalledWith('demo', changes));
});

test('renames from the menu', async () => {
  openMenu();
  fireEvent.click(await screen.findByText('重命名'));
  const input = await screen.findByRole('textbox');
  fireEvent.change(input, { target: { value: '新名称' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() =>
    expect(vectorApi.updateAgentSession).toHaveBeenCalledWith('demo', { title: '新名称' }),
  );
});

test('keeps a session when deletion is cancelled', async () => {
  const confirm = jest.spyOn(window, 'confirm').mockReturnValue(false);
  openMenu();
  fireEvent.click(await screen.findByText('删除'));
  expect(confirm).toHaveBeenCalled();
  expect(vectorApi.deleteAgentSession).not.toHaveBeenCalled();
  confirm.mockRestore();
});
