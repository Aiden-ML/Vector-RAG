import { Suspense } from 'react';
import { importWithRecovery, lazyWithRecovery } from '~/lib/assets/lazy';

interface QueryDevtoolsConfig {
  enableQueryDevtools?: boolean;
}

interface QueryDevtoolsGateProps {
  config?: QueryDevtoolsConfig;
}

const LazyReactQueryDevtools = lazyWithRecovery(() =>
  importWithRecovery(() => import('@tanstack/react-query-devtools/production')).then(
    ({ ReactQueryDevtools }) => ({ default: ReactQueryDevtools }),
  ),
);

export const shouldEnableQueryDevtools = ({
  config = typeof window === 'undefined' ? undefined : window.__LIBRECHAT_CONFIG__,
}: QueryDevtoolsGateProps = {}) => config?.enableQueryDevtools === true;

export default function QueryDevtoolsGate({ config }: QueryDevtoolsGateProps = {}) {
  if (!shouldEnableQueryDevtools({ config })) {
    return null;
  }

  return (
    <Suspense fallback={null}>
      <LazyReactQueryDevtools initialIsOpen={false} position="bottom-right" />
    </Suspense>
  );
}
