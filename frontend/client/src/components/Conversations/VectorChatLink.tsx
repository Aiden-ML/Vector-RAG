import { useId, useState } from 'react';
import * as Ariakit from '@ariakit/react';
import { useQueryClient } from '@tanstack/react-query';
import { Archive, ArchiveRestore, Ellipsis, Pencil, Pin, PinOff, Trash2 } from 'lucide-react';
import { DropdownPopup } from '@librechat/client';
import { useLocalize } from '~/hooks';
import { vectorApi } from '~/services/vectorApi';
import RenameForm from './RenameForm';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import type { HistoryRow } from '~/hooks/Chat/useVectorHistory';
import { cn } from '~/utils';

/** Reopen the original Vector session with its project scope, including on mobile. */
export default function VectorChatLink({
  row,
  toggleNav,
}: {
  row: HistoryRow;
  toggleNav?: (afterSlide?: () => void) => void;
}) {
  const navigate = useNavigate();
  const menuId = useId();
  const localize = useLocalize();
  const cache = useQueryClient();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState(false);
  const { search } = useLocation();
  const selected = new URLSearchParams(search).get('vectorSession') === row.conversationId;
  const href = row.vectorHref;
  const id = row.conversationId;
  const pinned = row.vectorPinned;
  const archived = row.vectorArchived;
  if (!href || !id) return null;

  async function save(changes: Parameters<typeof vectorApi.updateAgentSession>[1] | 'delete') {
    if (busy || !id) return;
    setBusy(true);
    try {
      if (changes === 'delete') await vectorApi.deleteAgentSession(id);
      else await vectorApi.updateAgentSession(id, changes);
      setEditing(false);
      if (
        (changes === 'delete' || changes.archived) &&
        new URLSearchParams(window.location.search).get('vectorSession') === id
      ) {
        const params = new URLSearchParams({ vectorDraft: crypto.randomUUID() });
        if (row.chatProjectId) params.set('projectId', row.chatProjectId);
        navigate('/chat?' + params, { replace: true });
      }
      await cache.invalidateQueries({ queryKey: ['vector-agent-chat-history'] });
    } catch {
      window.alert('对话操作失败，请稍后重试');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className={cn(
        'hover:bg-surface-hover relative flex items-center rounded-lg',
        (selected || open) && 'bg-surface-hover',
      )}
    >
      {pinned && !archived && <Pin className="ms-2 size-3 shrink-0" aria-hidden />}
      <Link
        to={href}
        aria-current={selected ? 'page' : undefined}
        title={row.title ?? undefined}
        className="min-w-0 flex-1 truncate px-2.5 py-1.5 text-sm font-normal text-inherit! no-underline"
        onClick={(event) => {
          if (
            !toggleNav ||
            event.button !== 0 ||
            event.ctrlKey ||
            event.metaKey ||
            event.shiftKey ||
            event.altKey
          )
            return;
          event.preventDefault();
          toggleNav(() => navigate(href));
        }}
      >
        {row.title}
      </Link>
      <DropdownPopup
        portal
        focusLoop
        unmountOnHide
        menuId={menuId}
        isOpen={open}
        setIsOpen={setOpen}
        className="z-[125]"
        minWidth="10rem"
        iconClassName="me-2"
        trigger={
          <Ariakit.MenuButton
            disabled={busy}
            aria-label={`对话操作：${row.title}`}
            className="text-text-secondary hover:bg-surface-active me-1 rounded-md p-1.5"
          >
            <Ellipsis className="size-4" aria-hidden />
          </Ariakit.MenuButton>
        }
        items={[
          ...(archived
            ? []
            : [
                {
                  id: menuId + '-pin',
                  label: pinned ? '取消置顶' : '置顶',
                  icon: pinned ? <PinOff size={16} /> : <Pin size={16} />,
                  onClick: () => {
                    void save({ pinned: !pinned });
                  },
                },
              ]),
          {
            id: menuId + '-rename',
            label: '重命名',
            icon: <Pencil size={16} />,
            onClick: () => {
              setTitle(row.title ?? '');
              setEditing(true);
            },
          },
          {
            id: menuId + '-archive',
            label: archived ? '取消归档' : '归档',
            icon: archived ? <ArchiveRestore size={16} /> : <Archive size={16} />,
            onClick: () => {
              void save({ archived: !archived });
            },
          },
          {
            id: menuId + '-delete',
            label: '删除',
            icon: <Trash2 size={16} />,
            onClick: () => {
              if (window.confirm(`确定删除“${row.title}”吗？此操作无法撤销。`)) void save('delete');
            },
          },
        ]}
      />
      {editing && (
        <RenameForm
          titleInput={title}
          setTitleInput={setTitle}
          localize={localize}
          onCancel={() => setEditing(false)}
          onSubmit={(name) => {
            if (name.trim()) void save({ title: name.trim() });
          }}
        />
      )}
    </div>
  );
}
