import { useInfiniteQuery } from '@tanstack/react-query';
import { QueryKeys, dataService } from 'librechat-data-provider';

/** Share paged installation metadata without sharing cache entries between accounts/tenants. */
export function useSlackWorkspaces(principalKey: string, enabled = true) {
  return useInfiniteQuery(
    [QueryKeys.slackWorkspaces, principalKey],
    async ({ pageParam }: { pageParam?: string }) => {
      const res = await dataService.getSlackWorkspaces(pageParam);
      return {
        ...res,
        workspaces: Array.isArray(res?.workspaces) ? res.workspaces : [],
      };
    },
    { enabled, retry: false, cacheTime: 0, getNextPageParam: (page) => page?.next },
  );
}
