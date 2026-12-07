import { useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useAuthContext } from '~/hooks/AuthContext';
import { fetchServerModels } from './providers';

/** 设置页和模型选择器共用同一个已鉴权模型目录及其缓存。 */
export default function useVectorModels() {
  const { isAuthenticated, user } = useAuthContext();
  const queryClient = useQueryClient();
  const catalog = useQuery({
    queryKey: ['vector-user-models', user?.id],
    queryFn: fetchServerModels,
    enabled: isAuthenticated && !!user?.id,
    retry: false,
    staleTime: 60_000,
  });
  useEffect(() => {
    if (!isAuthenticated || !user?.id) return;
    const refreshForIdentity = () => {
      void queryClient.invalidateQueries({ queryKey: ['vector-user-models', user.id] });
    };
    window.addEventListener('vector-auth-changed', refreshForIdentity);
    return () => window.removeEventListener('vector-auth-changed', refreshForIdentity);
  }, [isAuthenticated, user?.id, queryClient]);
  return {
    ...catalog,
    refreshAfterChange: async () => {
      await catalog.refetch();
      window.dispatchEvent(new Event('vector-models-updated'));
    },
  };
}
