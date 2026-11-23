import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import useVectorModels from './useVectorModels';

let mockUserId = 'first-account';
const mockFetchServerModels = jest.fn();

jest.mock('~/hooks/AuthContext', () => ({
  useAuthContext: () => ({ isAuthenticated: !!mockUserId, user: { id: mockUserId } }),
}));

jest.mock('./providers', () => ({ fetchServerModels: () => mockFetchServerModels() }));

it('shares one request between pickers and settings, with separate account caches', async () => {
  const queryClient = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  mockFetchServerModels.mockResolvedValueOnce([{ id: 'first-model' }]);
  const catalog = renderHook(() => [useVectorModels(), useVectorModels()], { wrapper });
  await waitFor(() =>
    expect(catalog.result.current.every(({ isSuccess }) => isSuccess)).toBe(true),
  );
  expect(mockFetchServerModels).toHaveBeenCalledTimes(1);
  expect(catalog.result.current[1].data).toEqual([{ id: 'first-model' }]);

  mockUserId = 'second-account';
  mockFetchServerModels.mockResolvedValueOnce([]);
  catalog.rerender();
  await waitFor(() => expect(catalog.result.current[0].data).toEqual([]));
  expect(mockFetchServerModels).toHaveBeenCalledTimes(2);
  catalog.unmount();
  queryClient.clear();
});
