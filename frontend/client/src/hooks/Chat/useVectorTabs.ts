import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useTargetContext } from '~/Providers/TargetContext';
import { useProjectQuery } from '~/data-provider';
import { useAuthContext } from '~/hooks';
import useVectorHistory from './useVectorHistory';

type OpenTab = { id: string; draft: boolean };

function readTabs(key: string): OpenTab[] {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) ?? '[]');
    return Array.isArray(saved)
      ? saved.filter((tab) => typeof tab?.id === 'string' && typeof tab.draft === 'boolean')
      : [];
  } catch {
    return [];
  }
}

/** 标签只保存标识。会话标题和项目归属始终从当前账号的历史记录读取。 */
export function useVectorTabs() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const { user } = useAuthContext();
  const { vectorMessages, isVectorRunning } = useTargetContext();
  const history = useVectorHistory();
  const current = vectorMessages?.[0];
  const sessionId = current?.conversationId ?? params.get('vectorSession');
  const draftId = params.get('vectorDraft') ?? 'new';
  const activeConvoId = sessionId ?? draftId;
  const projectId =
    params.get('projectId') ??
    history.data?.find((row) => row.conversationId === sessionId)?.chatProjectId ??
    undefined;
  const { data: project } = useProjectQuery(projectId, { enabled: !!projectId });
  const scopeKey = projectId ?? '__default__';
  const storageKey = 'vector-tabs:' + user?.id + ':' + scopeKey;
  const rows = (history.data ?? []).filter((row) => (row.chatProjectId ?? undefined) === projectId);
  const byId = new Map(rows.map((row) => [row.conversationId, row]));
  const [stored, setStored] = useState(() => ({
    key: storageKey,
    tabs: readTabs(storageKey),
    closing: '',
  }));
  const saved = stored.key === storageKey ? stored.tabs : readTabs(storageKey);
  // 首次打开项目时展示最近三条。首次发送后原地把空白标签换成已保存的会话。
  const tabs = saved.length
    ? [...saved]
    : rows.slice(0, 3).map((row) => ({
        id: row.conversationId!,
        draft: false,
      }));
  const closing = stored.key === storageKey && stored.closing === activeConvoId;
  const active = { id: activeConvoId, draft: !sessionId };
  const index = tabs.findIndex((tab) => tab.id === activeConvoId);
  const blank = tabs.findIndex((tab) => tab.draft && tab.id === draftId);
  if (index >= 0) tabs[index] = active;
  else if (current && !params.has('vectorSession') && blank >= 0) tabs[blank] = active;
  // 路由切换可能晚于关闭事件一帧，避免把刚关闭的活动标签补回列表。
  else if (!closing) tabs.push(active);

  const snapshot = JSON.stringify(tabs);
  useEffect(() => {
    if (!user?.id || !history.isSuccess || closing) return;
    setStored({ key: storageKey, tabs: JSON.parse(snapshot), closing: '' });
    try {
      sessionStorage.setItem(storageKey, snapshot);
    } catch {
      // 浏览器禁用存储时仍允许在当前视图使用标签。
    }
  }, [storageKey, snapshot, user?.id, history.isSuccess, closing]);

  const currentTabs = tabs
    .filter((tab) => tab.draft || byId.has(tab.id) || tab.id === activeConvoId)
    .map(({ id }) => ({
      conversationId: id,
      title:
        byId.get(id)?.title || (id === activeConvoId && current?.text.slice(0, 45)) || '新对话',
    }));

  function open(tab: OpenTab) {
    const query = new URLSearchParams();
    query.set(tab.draft ? 'vectorDraft' : 'vectorSession', tab.id);
    if (projectId) query.set('projectId', projectId);
    navigate('/chat?' + query);
  }

  function handleSelectTab({ conversationId }: { conversationId: string }) {
    const next = tabs.find((tab) => tab.id === conversationId);
    if (next && conversationId !== activeConvoId) open(next);
  }

  function handleCloseTab(event: React.MouseEvent, id: string) {
    event.stopPropagation();
    const remaining = tabs.filter((tab) => tab.id !== id);
    setStored({ key: storageKey, tabs: remaining, closing: id === activeConvoId ? id : '' });
    if (id === activeConvoId) {
      const position = currentTabs.findIndex((tab) => tab.conversationId === id);
      const fallback = currentTabs[position + 1] ?? currentTabs[position - 1];
      if (fallback) {
        try {
          sessionStorage.setItem(storageKey, JSON.stringify(remaining));
        } catch {
          // 导航不依赖本地存储成功。
        }
        handleSelectTab(fallback);
      }
    }
  }

  return {
    currentTabs,
    activeConvoId,
    scopeKey,
    activeProjectName: project?.name ?? null,
    handleSelectTab,
    handleCloseTab,
    busy: isVectorRunning,
    handleNewTab: () => open({ id: crypto.randomUUID(), draft: true }),
  };
}
