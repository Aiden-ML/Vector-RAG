import { useQuery } from '@tanstack/react-query';
import type { TConversation } from 'librechat-data-provider';
import { vectorApi } from '~/services/vectorApi';
import { useAuthContext } from '~/hooks';

export type HistoryRow = TConversation & {
  vectorHref?: string;
  vectorPinned?: boolean;
  vectorArchived?: boolean;
};

/** Read the account's chat summaries once for the sidebar and project views. */
async function loadHistory({ signal }: { signal?: AbortSignal }) {
  const rows = new Map<string, HistoryRow>();
  const limit = 100;
  for (let page = 1; page <= 1000; page++) {
    signal?.throwIfAborted();
    const sessions = await vectorApi.listAgentSessions(limit, page);
    for (const session of sessions) {
      const id = session.session_id;
      if (!/^(?:[a-f0-9]{32}|[a-f0-9-]{36})$/.test(id)) continue;
      const params = new URLSearchParams({ vectorSession: id });
      if (session.project_id) params.set('projectId', session.project_id);
      rows.set(id, {
        conversationId: id,
        title: session.title || 'Vector Agent 对话',
        endpoint: null,
        vectorPinned: !!session.pinned,
        vectorArchived: !!session.archived,
        chatProjectId: session.project_id,
        createdAt: new Date(Number(session.created_at) * 1000).toISOString(),
        updatedAt: new Date(Number(session.updated_at ?? session.created_at) * 1000).toISOString(),
        vectorHref: `/chat?${params}`,
      });
    }
    if (sessions.length < limit) break;
  }
  return [...rows.values()];
}

/** Disabling a collapsed view must not clear the history shared with other views. */
function visibleHistory(rows: HistoryRow[]) {
  return rows.filter((row) => !row.vectorArchived).sort(comparePinned);
}

function archivedHistory(rows: HistoryRow[]) {
  return rows.filter((row) => row.vectorArchived);
}

function comparePinned(left: HistoryRow, right: HistoryRow) {
  return Number(!!right.vectorPinned) - Number(!!left.vectorPinned);
}

export default function useVectorHistory(enabled = true, archived = false) {
  const { isAuthenticated, user } = useAuthContext();
  return useQuery({
    queryKey: ['vector-agent-chat-history', user?.id],
    queryFn: loadHistory,
    select: archived ? archivedHistory : visibleHistory,
    enabled: enabled && isAuthenticated && !!user?.id,
    staleTime: 30_000,
    retry: false,
  });
}

/** Keep the native conversation actions separate from Vector's session links. */
export function projectHistory(
  native: TConversation[],
  history: HistoryRow[] | undefined,
  projectId: string | undefined,
  sortBy: 'updatedAt' | 'createdAt' = 'updatedAt',
): HistoryRow[] {
  const matches = history?.filter((row) => projectId && row.chatProjectId === projectId);
  if (!matches?.length) return native;
  return [...native, ...matches].sort(
    (left, right) =>
      comparePinned(left, right) || Date.parse(right[sortBy]) - Date.parse(left[sortBy]),
  );
}
