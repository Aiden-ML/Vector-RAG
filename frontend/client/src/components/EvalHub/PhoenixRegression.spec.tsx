import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import PhoenixRegression from './PhoenixRegression';

const mockDataset = jest.fn();
const mockListRuns = jest.fn();
const mockQueue = jest.fn();

jest.mock('~/hooks/AuthContext', () => ({ useAuthContext: () => ({ user: { id: 'operator' } }) }));
jest.mock('react-i18next', () => ({ useTranslation: () => ({ i18n: { language: 'en' } }) }));
jest.mock('~/services/vectorApi', () => ({
  VectorApiError: class extends Error {},
  vectorApi: {
    getPhoenixEvalDataset: () => mockDataset(),
    listEvalRuns: () => mockListRuns(),
    queuePhoenixEval: (version: string) => mockQueue(version),
  },
}));

it('queues the displayed dataset version and links a completed Phoenix result', async () => {
  const client = new QueryClient();
  mockDataset.mockResolvedValue({ name: 'Vector questions', version_id: 'version-1' });
  mockListRuns.mockResolvedValue([]);
  mockQueue.mockResolvedValue({
    status: 'succeeded',
    sample_count: 1,
    passed_count: 1,
    phoenix: { dataset_id: 'dataset-1', experiment_id: 'experiment-1' },
  });
  const rendered = render(
    <QueryClientProvider client={client}>
      <PhoenixRegression />
    </QueryClientProvider>,
  );
  const launch = screen.getByRole('button', { name: 'Run Vector regression' });
  await waitFor(() => expect(launch).toBeEnabled());
  fireEvent.click(launch);
  await waitFor(() => expect(mockQueue).toHaveBeenCalledWith('version-1'));
  expect(await screen.findByRole('link', { name: 'View Phoenix experiment' })).toHaveAttribute(
    'href',
    '/phoenix/datasets/dataset-1/compare?experimentId=experiment-1',
  );
  rendered.unmount();
  client.clear();
});
