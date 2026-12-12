import { useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useAuthContext } from '~/hooks/AuthContext';
import { fetchServerModels } from './providers';

/** Settings and pickers share the authenticated catalog and its cache. */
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
