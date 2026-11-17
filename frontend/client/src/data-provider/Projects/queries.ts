import { useContext } from 'react';
import { dataService, QueryKeys } from 'librechat-data-provider';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  ProjectAvailableFilesParams,
  ProjectAvailableFilesResponse,
  ProjectListParams,
  ProjectListResponse,
  TChatProject,
  TChatProjectFile,
} from 'librechat-data-provider';
import type {
  UseInfiniteQueryOptions,
  QueryObserverResult,
  UseQueryOptions,
} from '@tanstack/react-query';
import { ProjectNamesContext } from '~/Providers/ProjectNamesContext';
import useProjectsAccess from '~/hooks/Roles/useProjectsAccess';

export const useProjectsInfiniteQuery = (
  params: ProjectListParams = {},
  config?: UseInfiniteQueryOptions<ProjectListResponse, unknown>,
) => {
  const { sortBy, sortDirection, search, limit } = params;
  const { canUse } = useProjectsAccess();

  return useInfiniteQuery<ProjectListResponse>({
    queryKey: [QueryKeys.projects, { sortBy, sortDirection, search, limit }],
    queryFn: ({ pageParam }) =>
      dataService.listProjects({
        sortBy,
        sortDirection,
        search,
        limit,
        cursor: pageParam?.toString(),
      }),
    getNextPageParam: (lastPage) => lastPage?.nextCursor ?? undefined,
    keepPreviousData: true,
    staleTime: 5 * 60 * 1000,
    cacheTime: 30 * 60 * 1000,
    ...config,
    enabled: canUse && (config?.enabled ?? true),
  });
};

export const useProjectQuery = (
  projectId?: string | null,
  config?: UseQueryOptions<TChatProject>,
): QueryObserverResult<TChatProject, unknown> => {
  const { canUse } = useProjectsAccess();
  const queryClient = useQueryClient();
  return useQuery<TChatProject>(
    [QueryKeys.project, projectId],
    async () => {
      const id = projectId ?? '';
      const res = await dataService.getProjectById(id);
      if (res && (res._id || (res as unknown as { id?: string }).id)) {
        return {
          ...res,
          _id: res._id ?? (res as unknown as { id?: string }).id ?? id,
          id: (res as unknown as { id?: string }).id ?? res._id ?? id,
        } as TChatProject;
      }
      // Fallback when single-project endpoint returns empty stub {}: resolve from cached/listed projects
      const cachedLists = queryClient.getQueriesData<{ pages?: ProjectListResponse[] }>([
        QueryKeys.projects,
      ]);
      for (const [, cached] of cachedLists) {
        const pages = cached?.pages ?? [];
        for (const page of pages) {
          const hit = (page?.projects ?? []).find(
            (p) => p._id === id || (p as unknown as { id?: string }).id === id,
          );
          if (hit) {
            return {
              ...hit,
              _id: hit._id ?? (hit as unknown as { id?: string }).id ?? id,
              id: (hit as unknown as { id?: string }).id ?? hit._id ?? id,
            } as TChatProject;
          }
        }
      }
      const listed = await dataService.listProjects({ limit: 100 });
      const found = (listed?.projects ?? []).find(
        (p) => p._id === id || (p as unknown as { id?: string }).id === id,
      );
      if (found) {
        return {
          ...found,
          _id: found._id ?? (found as unknown as { id?: string }).id ?? id,
          id: (found as unknown as { id?: string }).id ?? found._id ?? id,
        } as TChatProject;
      }
      return res;
    },
    {
      refetchOnWindowFocus: false,
      refetchOnReconnect: false,
      refetchOnMount: false,
      ...config,
      enabled: canUse && Boolean(projectId) && (config?.enabled ?? true),
    },
  );
};
/**
 * A project's name for a row that only carries its id. The sidebar already holds the
 * recent projects, so a name found there costs no request; only a project past that
 * list is fetched, once per id. A record written by id (a rename) still wins.
 */
export const useProjectName = (projectId?: string | null): string | undefined => {
  const listed = useContext(ProjectNamesContext);
  const listedName = projectId ? listed?.names.get(projectId) : undefined;
  const { data: project } = useProjectQuery(projectId, {
    enabled: Boolean(projectId) && !listed?.isPending && listedName == null,
  });
  return project?.name ?? listedName;
};
export const useProjectFilesQuery = (
  projectId?: string | null,
  config?: UseQueryOptions<TChatProjectFile[]>,
): QueryObserverResult<TChatProjectFile[], unknown> => {
  const { canUse } = useProjectsAccess();
  return useQuery<TChatProjectFile[]>(
    [QueryKeys.projectFiles, projectId],
    async () => {
      const res = await dataService.getProjectFiles(projectId ?? '');
      if (Array.isArray(res)) {
        return res;
      }
      const maybeFiles = (res as unknown as { files?: TChatProjectFile[] })?.files;
      return Array.isArray(maybeFiles) ? maybeFiles : [];
    },
    {
      refetchOnWindowFocus: false,
      ...config,
      enabled: canUse && Boolean(projectId) && (config?.enabled ?? true),
    },
  );
};
export const useProjectAvailableFilesInfiniteQuery = (
  projectId?: string | null,
  params: ProjectAvailableFilesParams = {},
  config?: UseInfiniteQueryOptions<ProjectAvailableFilesResponse, unknown>,
) => {
  const queryParams = { limit: params.limit, search: params.search };
  const { canUse } = useProjectsAccess();

  return useInfiniteQuery<ProjectAvailableFilesResponse>({
    queryKey: [QueryKeys.projectAvailableFiles, projectId, queryParams],
    queryFn: async ({ pageParam }) => {
      const res = await dataService.getAvailableProjectFiles(projectId ?? '', {
        ...queryParams,
        cursor: pageParam?.toString(),
      });
      return {
        ...res,
        files: Array.isArray(res?.files) ? res.files : [],
      };
    },
    getNextPageParam: (lastPage) => lastPage?.nextCursor ?? undefined,
    refetchOnWindowFocus: false,
    ...config,
    enabled: canUse && Boolean(projectId) && (config?.enabled ?? true),
  });
};
