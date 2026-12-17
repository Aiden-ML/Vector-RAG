import { memo, useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { Constants } from 'librechat-data-provider';
import { Folder, MessageCircle, Plus, X } from 'lucide-react';
import type { TConversation } from 'librechat-data-provider';
import { useConversationsInfiniteQuery, useProjectQuery } from '~/data-provider';
import { useTargetContext } from '~/Providers/TargetContext';
import { useVectorTabs } from '~/hooks/Chat/useVectorTabs';
import { useChatContext } from '~/Providers';
import { useNavigateToConvo, useNewConvo } from '~/hooks';
import { cn } from '~/utils';

interface ChatTabItem {
  conversationId: string;
  title: string;
  projectId?: string;
}

const TABS_STORAGE_KEY = 'vector_project_chat_tabs_v2';
const DEFAULT_SCOPE = '__default__';

function loadTabsMap(): Record<string, ChatTabItem[]> {
  try {
    const raw = localStorage.getItem(TABS_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function saveTabsMap(map: Record<string, ChatTabItem[]>) {
  try {
    localStorage.setItem(TABS_STORAGE_KEY, JSON.stringify(map));
  } catch {
    // ignore storage quota errors
  }
}

function normalizeScope(projectId?: string | null): string {
  const trimmed = projectId?.trim();
  return trimmed ? trimmed : DEFAULT_SCOPE;
}

const ConversationTabBar = memo(function ConversationTabBar() {
  const { vectorMessages } = useTargetContext();
  return vectorMessages ? <VectorTabBar /> : <NativeTabBar />;
});

function VectorTabBar() {
  const tabs = useVectorTabs();
  return <TabStrip {...tabs} />;
}

function NativeTabBar() {
  const navigate = useNavigate();
  const { conversationId: routeConvoId } = useParams();
  const [searchParams] = useSearchParams();
  const { conversation } = useChatContext();
  const { navigateToConvo } = useNavigateToConvo();
  const { newConversation } = useNewConvo();

  const activeConvoId =
    routeConvoId && routeConvoId !== Constants.NEW_CONVO
      ? routeConvoId
      : conversation?.conversationId || Constants.NEW_CONVO;

  const { data: allConvosData } = useConversationsInfiniteQuery({ isArchived: false });
  const allConvos = useMemo(
    () => (allConvosData?.pages ?? []).flatMap((p) => p.conversations ?? []),
    [allConvosData?.pages],
  );

  const matchedRouteConvo = useMemo(
    () =>
      activeConvoId !== Constants.NEW_CONVO
        ? allConvos.find((c) => c.conversationId === activeConvoId)
        : undefined,
    [allConvos, activeConvoId],
  );

  const activeProjectId =
    (conversation as (TConversation & { projectId?: string | null }) | null)?.projectId ??
    (matchedRouteConvo as (TConversation & { projectId?: string | null }) | undefined)?.projectId ??
    searchParams.get('projectId') ??
    undefined;
  const scopeKey = normalizeScope(activeProjectId);

  const { data: activeProject } = useProjectQuery(activeProjectId, {
    enabled: Boolean(activeProjectId),
  });
  const { data: projectConvosData } = useConversationsInfiniteQuery(
    {
      isArchived: false,
      ...(activeProjectId ? { projectId: activeProjectId } : {}),
    },
    { enabled: Boolean(activeProjectId) },
  );

  const activeProjectName = activeProjectId ? (activeProject?.name ?? null) : null;

  /** Strictly project-isolated conversations from the query cache. */
  const scopedConversations = useMemo(() => {
    const source = activeProjectId
      ? [...(projectConvosData?.pages ?? []).flatMap((p) => p.conversations ?? []), ...allConvos]
      : allConvos;
    const seen = new Set<string>();
    return source.filter((c) => {
      const id = c.conversationId ?? '';
      if (!id || seen.has(id)) return false;
      seen.add(id);
      const cProjectId = (c as TConversation & { projectId?: string | null }).projectId;
      if (activeProjectId) {
        return cProjectId === activeProjectId;
      }
      return !cProjectId;
    });
  }, [projectConvosData?.pages, allConvos, activeProjectId]);

  const [tabsByScope, setTabsByScope] = useState<Record<string, ChatTabItem[]>>(() =>
    loadTabsMap(),
  );

  // Sync active conversation & seed initial project-scoped tabs cleanly.
  useEffect(() => {
    // Wait until conversation list has hydrated when opening a concrete convo ID,
    // so a project-scoped conversation never leaks into __default__ before its projectId resolves.
    if (activeConvoId !== Constants.NEW_CONVO && !activeProjectId && !allConvosData) {
      return;
    }

    const convoProjectMap = new Map<string, string | undefined>();
    for (const c of allConvos) {
      if (c.conversationId) {
        convoProjectMap.set(
          c.conversationId,
          (c as TConversation & { projectId?: string | null }).projectId ?? undefined,
        );
      }
    }

    setTabsByScope((prev) => {
      const existing = prev[scopeKey] ?? [];
      // Remove any tabs known to belong to another project scope
      let next = existing.filter((tab) => {
        if (tab.conversationId === Constants.NEW_CONVO) return true;
        if (!convoProjectMap.has(tab.conversationId)) return true;
        return normalizeScope(convoProjectMap.get(tab.conversationId)) === scopeKey;
      });

      // Seed up to 3 recent conversations for this project scope when opening a scope for the first time
      if (next.length === 0 && scopedConversations.length > 0) {
        next = scopedConversations.slice(0, 3).map((c) => ({
          conversationId: c.conversationId ?? Constants.NEW_CONVO,
          title: c.title?.trim() || '新对话',
          projectId: activeProjectId,
        }));
      }

      // Sync latest titles from backend list
      if (scopedConversations.length > 0) {
        const titleMap = new Map(
          scopedConversations.map((c) => [c.conversationId, c.title?.trim() || '新对话']),
        );
        next = next.map((tab) => {
          const freshTitle = titleMap.get(tab.conversationId);
          return freshTitle && freshTitle !== tab.title ? { ...tab, title: freshTitle } : tab;
        });
      }

      // Ensure the currently active conversation/new-chat tab is present in this scope
      const activeTitle =
        activeConvoId === Constants.NEW_CONVO
          ? '新对话'
          : conversation?.title?.trim() ||
            scopedConversations.find((c) => c.conversationId === activeConvoId)?.title?.trim() ||
            '新对话';

      const existingIdx = next.findIndex((t) => t.conversationId === activeConvoId);
      if (existingIdx === -1) {
        next = [
          ...next,
          {
            conversationId: activeConvoId,
            title: activeTitle,
            projectId: activeProjectId,
          },
        ];
      } else if (next[existingIdx].title !== activeTitle) {
        next = next.map((t, idx) => (idx === existingIdx ? { ...t, title: activeTitle } : t));
      }

      // Avoid pointless state updates
      if (
        existing.length === next.length &&
        existing.every(
          (t, i) =>
            t.conversationId === next[i].conversationId &&
            t.title === next[i].title &&
            t.projectId === next[i].projectId,
        )
      ) {
        return prev;
      }

      const updated = { ...prev, [scopeKey]: next };
      saveTabsMap(updated);
      return updated;
    });
  }, [
    scopeKey,
    activeProjectId,
    activeConvoId,
    conversation?.title,
    scopedConversations,
    allConvos,
    allConvosData,
  ]);

  const currentTabs = useMemo(() => {
    const list = tabsByScope[scopeKey] ?? [];
    if (list.length > 0) return list;
    return [
      {
        conversationId: activeConvoId,
        title: activeConvoId === Constants.NEW_CONVO ? '新对话' : conversation?.title || '新对话',
        projectId: activeProjectId,
      },
    ];
  }, [tabsByScope, scopeKey, activeConvoId, conversation?.title, activeProjectId]);

  const handleSelectTab = useCallback(
    (tab: ChatTabItem) => {
      if (tab.conversationId === activeConvoId) {
        return;
      }
      if (tab.conversationId === Constants.NEW_CONVO) {
        newConversation({
          template: activeProjectId
            ? ({ projectId: activeProjectId } as Partial<TConversation>)
            : undefined,
        });
        navigate(
          activeProjectId ? `/c/new?projectId=${encodeURIComponent(activeProjectId)}` : '/c/new',
        );
        return;
      }
      const matched = scopedConversations.find((c) => c.conversationId === tab.conversationId);
      if (matched) {
        navigateToConvo(matched);
      } else {
        navigate(`/c/${tab.conversationId}`);
      }
    },
    [
      activeConvoId,
      activeProjectId,
      newConversation,
      navigate,
      scopedConversations,
      navigateToConvo,
    ],
  );

  const handleCloseTab = useCallback(
    (e: React.MouseEvent, tabId: string) => {
      e.stopPropagation();
      setTabsByScope((prev) => {
        const list = prev[scopeKey] ?? [];
        if (list.length <= 1) {
          return prev;
        }
        const idx = list.findIndex((t) => t.conversationId === tabId);
        const nextList = list.filter((t) => t.conversationId !== tabId);
        const updated = { ...prev, [scopeKey]: nextList };
        saveTabsMap(updated);

        if (tabId === activeConvoId && nextList.length > 0) {
          const fallback = nextList[Math.max(0, idx - 1)] ?? nextList[0];
          requestAnimationFrame(() => handleSelectTab(fallback));
        }
        return updated;
      });
    },
    [scopeKey, activeConvoId, handleSelectTab],
  );

  const handleNewTab = useCallback(() => {
    newConversation({
      template: activeProjectId
        ? ({ projectId: activeProjectId } as Partial<TConversation>)
        : undefined,
    });
    navigate(
      activeProjectId ? `/c/new?projectId=${encodeURIComponent(activeProjectId)}` : '/c/new',
    );
  }, [activeProjectId, newConversation, navigate]);

  return (
    <TabStrip
      scopeKey={scopeKey}
      activeProjectName={activeProjectName}
      activeConvoId={activeConvoId}
      currentTabs={currentTabs}
      handleSelectTab={handleSelectTab}
      handleCloseTab={handleCloseTab}
      handleNewTab={handleNewTab}
    />
  );
}

/** 两种会话共用标签外观，各自管理历史和导航。 */
function TabStrip({
  scopeKey,
  activeProjectName,
  activeConvoId,
  currentTabs,
  handleSelectTab,
  handleCloseTab,
  handleNewTab,
  busy = false,
}: {
  scopeKey: string;
  activeProjectName: string | null;
  activeConvoId: string;
  currentTabs: ChatTabItem[];
  handleSelectTab: (tab: ChatTabItem) => void;
  handleCloseTab: (event: React.MouseEvent, id: string) => void;
  handleNewTab: () => void;
  busy?: boolean;
}) {
  return (
    <div
      data-testid="conversation-tab-bar"
      data-project-scope={scopeKey}
      className="flex min-w-0 flex-1 [scrollbar-width:none] items-center gap-1 overflow-x-auto py-0.5 [&::-webkit-scrollbar]:hidden"
      role="tablist"
      aria-label="项目对话标签页"
    >
      {activeProjectName && (
        <span
          data-testid="tab-bar-project-badge"
          title={`当前项目：${activeProjectName}`}
          className="text-text-tertiary border-border-light bg-surface-secondary/60 mr-1 inline-flex h-7 shrink-0 items-center gap-1.5 rounded-lg border px-2 text-xs font-medium"
        >
          <Folder className="h-3.5 w-3.5 shrink-0 opacity-80" aria-hidden="true" />
          <span className="max-w-[7.5rem] truncate">{activeProjectName}</span>
        </span>
      )}

      {currentTabs.map((tab) => {
        const isActive = tab.conversationId === activeConvoId;
        const canClose = currentTabs.length > 1;
        return (
          <div
            key={tab.conversationId}
            role="tab"
            aria-selected={isActive}
            data-testid={`chat-tab-${tab.conversationId}`}
            aria-disabled={busy && !isActive}
            onClick={() => !busy && handleSelectTab(tab)}
            onKeyDown={(e) => {
              if (!busy && e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
                e.preventDefault();
                handleSelectTab(tab);
              }
            }}
            tabIndex={0}
            title={tab.title}
            className={cn(
              'group/tab text-1xs relative flex h-8 max-w-[13.5rem] shrink-0 cursor-pointer items-center gap-1.5 rounded-lg px-2.5 font-normal transition-colors select-none',
              isActive
                ? 'bg-surface-secondary text-text-primary border-border-light border shadow-xs'
                : 'text-text-secondary hover:bg-surface-hover/70 hover:text-text-primary border border-transparent',
            )}
          >
            <MessageCircle
              className={cn(
                'h-3.5 w-3.5 shrink-0 transition-opacity',
                isActive ? 'text-text-primary opacity-90' : 'opacity-65 group-hover/tab:opacity-90',
              )}
              aria-hidden="true"
            />
            <span className="truncate">{tab.title}</span>
            {canClose && (
              <button
                type="button"
                aria-label={`关闭标签 ${tab.title}`}
                disabled={busy && isActive}
                onClick={(e) => handleCloseTab(e, tab.conversationId)}
                className={cn(
                  'hover:bg-surface-tertiary text-text-tertiary hover:text-text-primary -mr-1 ml-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded transition-opacity',
                  isActive
                    ? 'opacity-70 hover:opacity-100'
                    : 'opacity-0 group-hover/tab:opacity-75',
                )}
              >
                <X className="h-3 w-3" aria-hidden="true" />
              </button>
            )}
          </div>
        );
      })}

      <button
        type="button"
        disabled={busy}
        onClick={handleNewTab}
        data-testid="chat-tab-new-button"
        title="新建对话标签页"
        aria-label="新建对话标签页"
        className="text-text-secondary hover:bg-surface-hover hover:text-text-primary ml-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg transition-colors"
      >
        <Plus className="h-4 w-4" aria-hidden="true" />
      </button>
    </div>
  );
}

ConversationTabBar.displayName = 'ConversationTabBar';

export default ConversationTabBar;
