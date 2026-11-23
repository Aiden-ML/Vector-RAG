import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@librechat/client';
import { useTranslation } from 'react-i18next';
import { useAuthContext } from '~/hooks/AuthContext';
import { vectorApi, VectorApiError } from '~/services/vectorApi';

/** Queues an internal evaluation and links its results to the matching Phoenix experiment. */
export default function PhoenixRegression() {
  const { user } = useAuthContext();
  const { i18n } = useTranslation();
  const isZh = (i18n.resolvedLanguage || i18n.language).startsWith('zh');
  const queryClient = useQueryClient();
  const runsKey = ['vector-phoenix-runs', user?.id];
  const dataset = useQuery({
    queryKey: ['vector-phoenix-dataset', user?.id],
    queryFn: vectorApi.getPhoenixEvalDataset,
    enabled: !!user?.id,
    retry: false,
  });
  const latest = useQuery({
    queryKey: runsKey,
    queryFn: async () => (await vectorApi.listEvalRuns()).find((run) => run.phoenix) ?? null,
    enabled: dataset.isSuccess,
    refetchInterval: (run) =>
      run?.status === 'pending' || run?.status === 'running' ? 2000 : false,
  });
  const launch = useMutation({
    mutationFn: vectorApi.queuePhoenixEval,
    onSuccess: (run) => queryClient.setQueryData(runsKey, run),
  });
  const run = latest.data;
  const isActive = run?.status === 'pending' || run?.status === 'running';
  const experiment = run?.phoenix;
  const datasetId = experiment?.dataset_id;
  const experimentId = experiment?.experiment_id;
  const experimentUrl =
    datasetId && experimentId
      ? `/phoenix/datasets/${encodeURIComponent(datasetId)}/compare?${new URLSearchParams({ experimentId })}`
      : undefined;
  const statusLabels = {
    pending: isZh ? '已排队' : 'Queued',
    running: isZh ? '运行中' : 'Running',
    succeeded: isZh ? '运行完成' : 'Completed',
    failed: isZh ? '运行失败' : 'Failed',
  };

  if (dataset.error instanceof VectorApiError && dataset.error.status === 404) {
    return null;
  }

  return (
    <section className="border-border-light flex flex-wrap items-center gap-3 border-b px-4 py-2 text-xs">
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={!dataset.data || latest.isLoading || isActive || launch.isLoading}
        onClick={() => {
          if (dataset.data) launch.mutate(dataset.data.version_id);
        }}
      >
        {isZh ? '运行 Vector 回归' : 'Run Vector regression'}
      </Button>
      {dataset.data && <span>{dataset.data.name}</span>}
      {run && (
        <span role="status">
          {statusLabels[run.status]}
          {run.status === 'succeeded' && ` · ${run.passed_count}/${run.sample_count}`}
        </span>
      )}
      {experimentUrl && (
        <a href={experimentUrl} target="_blank" rel="noreferrer" className="underline">
          {isZh ? '查看 Phoenix 实验' : 'View Phoenix experiment'}
        </a>
      )}
      {(dataset.isError || latest.isError || launch.isError) && (
        <span role="alert">
          {isZh
            ? '无法读取或启动评测，请检查服务连接。'
            : 'Could not load or start the evaluation.'}
        </span>
      )}
      {run?.status === 'failed' && run.error_code && <span>{run.error_code}</span>}
    </section>
  );
}
