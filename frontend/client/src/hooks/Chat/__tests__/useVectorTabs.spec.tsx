import { act, renderHook } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import type { ReactNode } from 'react';
import { useVectorTabs } from '../useVectorTabs';

jest.mock('~/hooks', () => ({ useAuthContext: () => ({ user: { id: 'viewer' } }) }));
jest.mock('~/data-provider', () => ({ useProjectQuery: () => ({ data: { name: 'A' } }) }));
jest.mock('~/Providers/TargetContext', () => ({
  useTargetContext: () => ({ vectorMessages: [] }),
}));
jest.mock('../useVectorHistory', () => () => ({
  isSuccess: true,
  data: [
    { conversationId: 'first', title: 'First', chatProjectId: 'a' },
    { conversationId: 'second', title: 'Second', chatProjectId: 'a' },
    { conversationId: 'other', title: 'Other', chatProjectId: 'b' },
  ],
}));

test('opens independent project drafts, switches sessions and closes only the chosen tab', () => {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <MemoryRouter initialEntries={['/chat?projectId=a&vectorSession=first']}>
      {children}
    </MemoryRouter>
  );
  const { result } = renderHook(() => ({ ...useVectorTabs(), search: useLocation().search }), {
    wrapper,
  });
  const ids = () => result.current.currentTabs.map((tab) => tab.conversationId);
  expect(ids()).toEqual(['first', 'second']);
  act(() => result.current.handleNewTab());
  const firstDraft = result.current.activeConvoId;
  act(() => result.current.handleNewTab());
  const secondDraft = result.current.activeConvoId;
  expect(secondDraft).not.toBe(firstDraft);
  expect(ids()).toEqual(['first', 'second', firstDraft, secondDraft]);
  act(() => result.current.handleSelectTab({ conversationId: 'second' }));
  expect(result.current.search).toBe('?vectorSession=second&projectId=a');
  act(() => {
    result.current.handleCloseTab(
      { stopPropagation: jest.fn() } as unknown as React.MouseEvent,
      'second',
    );
  });
  expect(result.current.activeConvoId).toBe(firstDraft);
  expect(ids()).toEqual(['first', firstDraft, secondDraft]);
});
