import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useQuery } from '@tanstack/react-query';
import { BookOpen, Bot, Database, Plug, Sparkles } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { vectorApi } from '~/services/vectorApi';
import { cn } from '~/utils';

export type AtCategory = 'all' | 'subagent' | 'kb' | 'db';
export type SlashCategory = 'all' | 'mcp' | 'skill';

export interface CommandItem {
  id: string;
  category: 'subagent' | 'kb' | 'db' | 'mcp' | 'skill' | 'prompt';
  categoryLabel: string;
  name: string;
  insertToken: string;
  /** When present (e.g. saved slash prompt), replaces the trigger directly with expanded text instead of `/token `. */
  expandText?: string;
  description: string;
  icon: LucideIcon;
}

interface VectorResourcesResponse {
  subagents?: Array<{ id?: string; name?: string; description?: string }>;
  knowledgeBases?: Array<{ id?: string; name?: string; description?: string }>;
  databases?: Array<{ id?: string; name?: string; description?: string }>;
  mcpServers?: Array<{ name?: string; title?: string; description?: string }>;
  skills?: Array<{ _id?: string; name?: string; displayTitle?: string; description?: string }>;
  prompts?: Array<{ id?: string; command?: string; name?: string; prompt?: string; description?: string }>;
}

const EMPTY_RESOURCES: VectorResourcesResponse = {
  subagents: [],
  knowledgeBases: [],
  databases: [],
  mcpServers: [],
  skills: [],
  prompts: [],
};

function useVectorResources(enabled: boolean) {
  return useQuery<VectorResourcesResponse>(
    ['vector-command-resources'],
    async () => {
      const [inv, skillsRes, promptsRes] = await Promise.all([
        vectorApi.getAgentInvocations().catch(() => null),
        fetch('/api/skills?pageSize=100', { credentials: 'include' })
          .then((r) => (r.ok ? r.json() : null))
          .catch(() => null),
        fetch('/api/prompts/groups?pageSize=100', { credentials: 'include' })
          .then((r) => (r.ok ? r.json() : null))
          .catch(() => null),
      ]);

      // Merge Vector built-in skills + user-enabled LibreChat skills (TOOL-04)
      const builtInSkills = (inv?.commands?.skills || inv?.commands?.skill || []).map((item) => ({
        _id: item.id,
        name: item.id,
        displayTitle: item.label,
        description: item.description || '',
      }));
      const rawUserSkills = Array.isArray(skillsRes?.data)
        ? skillsRes.data
        : Array.isArray(skillsRes?.skills)
          ? skillsRes.skills
          : Array.isArray(skillsRes)
            ? skillsRes
            : [];
      const seenSkillNames = new Set(builtInSkills.map((s) => s.name));
      const userSkills = rawUserSkills
        .filter((s: Record<string, unknown>) => s && s.enabled !== false && s.disabled !== true)
        .map((s: Record<string, unknown>) => ({
          _id: String(s._id || s.id || s.name || ''),
          name: String(s.name || s.slug || s._id || ''),
          displayTitle: String(s.displayTitle || s.title || s.name || ''),
          description: String(s.description || ''),
        }))
        .filter((s: { name: string }) => s.name && !seenSkillNames.has(s.name));

      // Saved LibreChat slash prompts (TOOL-02)
      const rawGroups = Array.isArray(promptsRes?.promptGroups)
        ? promptsRes.promptGroups
        : Array.isArray(promptsRes?.data)
          ? promptsRes.data
          : [];
      const prompts = rawGroups
        .filter(
          (g: Record<string, unknown>) =>
            g &&
            typeof g.command === 'string' &&
            g.command.trim().length > 0 &&
            (g.productionPrompt as { prompt?: string } | undefined)?.prompt,
        )
        .map((g: Record<string, unknown>) => ({
          id: String(g._id || g.id || g.command),
          command: String(g.command).trim().replace(/^\/+/, ''),
          name: String(g.name || g.command),
          prompt: String((g.productionPrompt as { prompt?: string })?.prompt || ''),
          description: String(g.oneliner || (g.productionPrompt as { prompt?: string })?.prompt || '').slice(0, 80),
        }));

      return {
        subagents: (inv?.mentions?.subagents || inv?.mentions?.subagent || []).map((item) => ({
          id: item.id,
          name: item.label,
          description: item.description || '',
        })),
        knowledgeBases: (inv?.mentions?.knowledge_bases || inv?.mentions?.knowledge_base || []).map((item) => ({
          id: item.id,
          name: item.label,
          description: item.description || '',
        })),
        databases: (inv?.mentions?.databases || inv?.mentions?.database || []).map((item) => ({
          id: item.id,
          name: item.label,
          description: item.description || '',
        })),
        mcpServers: (inv?.commands?.mcp_servers || inv?.commands?.mcp || []).map((item) => ({
          name: item.id,
          title: item.label,
          description: item.description || '',
        })),
        skills: [...userSkills, ...builtInSkills],
        prompts,
      };
    },
    {
      enabled,
      staleTime: 15_000,
      placeholderData: EMPTY_RESOURCES,
    },
  );
}

/** Extracts the active trigger token (`@query` or `/query`) immediately before the caret. */
export function extractActiveTrigger(
  text: string,
  caretPos: number,
  triggerChar: '@' | '/',
): { start: number; end: number; query: string } | null {
  const before = text.slice(0, caretPos);
  const pattern = triggerChar === '@' ? /(?:^|[\s\n])@([^\s@]*)$/ : /(?:^|[\s\n])\/([^\s/]*)$/;
  const match = before.match(pattern);
  if (!match) return null;
  const query = match[1] ?? '';
  const triggerIndex = before.lastIndexOf(triggerChar);
  if (triggerIndex < 0) return null;
  return { start: triggerIndex, end: caretPos, query };
}

/** Replaces the active `@query` or `/query` in a controlled React textarea cleanly. */
function replaceTriggerInTextarea(
  textarea: HTMLTextAreaElement,
  triggerChar: '@' | '/',
  token: string,
  expandText?: string,
) {
  const value = textarea.value;
  const caret = textarea.selectionStart ?? value.length;
  const found = extractActiveTrigger(value, caret, triggerChar);
  const start = found ? found.start : Math.max(0, caret - 1);
  const end = found ? found.end : caret;
  const inserted = expandText != null ? expandText : `${triggerChar}${token} `;
  const nextValue = value.slice(0, start) + inserted + value.slice(end);
  const nextCaret = start + inserted.length;

  const nativeSetter = Object.getOwnPropertyDescriptor(
    window.HTMLTextAreaElement.prototype,
    'value',
  )?.set;
  if (nativeSetter) {
    nativeSetter.call(textarea, nextValue);
  } else {
    textarea.value = nextValue;
  }
  textarea.dispatchEvent(new Event('input', { bubbles: true }));
  requestAnimationFrame(() => {
    textarea.focus();
    textarea.setSelectionRange(nextCaret, nextCaret);
  });
}

const POPOVER_CLASS =
  'z-[135] w-[min(24rem,calc(100vw-2rem))] overflow-hidden rounded-[var(--theme-menu-radius,0.75rem)] border border-[rgb(var(--border-menu)/var(--border-menu-alpha,var(--border-light-alpha,1)))] bg-[rgb(var(--surface-popover))] p-1.5 text-text-primary shadow-[var(--theme-menu-shadow,0_12px_28px_-4px_rgb(var(--black)/0.32),0_4px_10px_-4px_rgb(var(--black)/0.16))]';

interface VectorCommandMenuProps {
  mode: 'at' | 'slash';
  textAreaRef: React.MutableRefObject<HTMLTextAreaElement | null>;
  onClose: () => void;
}

const VectorCommandMenu = memo(function VectorCommandMenu({
  mode,
  textAreaRef,
  onClose,
}: VectorCommandMenuProps) {
  const triggerChar: '@' | '/' = mode === 'at' ? '@' : '/';
  const menuRef = useRef<HTMLDivElement>(null);
  const [coords, setCoords] = useState<{ bottom: number; left: number } | null>(null);
  const [query, setQuery] = useState('');
  const [activeCategory, setActiveCategory] = useState<string>('all');
  const [activeIndex, setActiveIndex] = useState(0);

  const { data: resources } = useVectorResources(true);

  const allItems = useMemo<CommandItem[]>(() => {
    const src = resources ?? EMPTY_RESOURCES;
    if (mode === 'at') {
      const subagents: CommandItem[] = (src.subagents ?? []).map((a, idx) => ({
        id: `subagent-${a.id ?? idx}`,
        category: 'subagent',
        categoryLabel: 'SubAgent',
        name: a.name ?? 'SubAgent',
        insertToken: a.name ?? a.id ?? 'SubAgent',
        description: a.description ?? '专职子智能体协同执行',
        icon: Bot,
      }));
      const kbs: CommandItem[] = (src.knowledgeBases ?? []).map((kb, idx) => ({
        id: `kb-${kb.id ?? idx}`,
        category: 'kb',
        categoryLabel: '知识库',
        name: kb.name ?? '知识库',
        insertToken: kb.name ?? kb.id ?? '知识库',
        description: kb.description ?? 'RAG 向量与全文知识库检索',
        icon: BookOpen,
      }));
      const dbs: CommandItem[] = (src.databases ?? []).map((db, idx) => ({
        id: `db-${db.id ?? idx}`,
        category: 'db',
        categoryLabel: '数据库',
        name: db.name ?? '数据库',
        insertToken: db.name ?? db.id ?? '数据库',
        description: db.description ?? '结构化只读数据库查询源',
        icon: Database,
      }));
      return [...subagents, ...kbs, ...dbs];
    }

    const prompts: CommandItem[] = (src.prompts ?? []).map((p, idx) => ({
      id: `prompt-${p.id ?? idx}`,
      category: 'prompt',
      categoryLabel: '提示词',
      name: p.name ? `${p.command} · ${p.name}` : (p.command ?? '提示词'),
      insertToken: p.command ?? p.name ?? 'prompt',
      expandText: p.prompt ?? '',
      description: p.description ?? '已保存的斜杠提示词模板',
      icon: BookOpen,
    }));
    const mcps: CommandItem[] = (src.mcpServers ?? []).map((m, idx) => ({
      id: `mcp-${m.name ?? idx}`,
      category: 'mcp',
      categoryLabel: 'MCP',
      name: m.title ? `${m.name} · ${m.title}` : (m.name ?? 'MCP'),
      insertToken: m.name ?? m.title ?? 'mcp',
      description: m.description ?? 'MCP 外部工具协议服务',
      icon: Plug,
    }));
    const skills: CommandItem[] = (src.skills ?? []).map((s, idx) => ({
      id: `skill-${s._id ?? s.name ?? idx}`,
      category: 'skill',
      categoryLabel: 'Skill',
      name: s.displayTitle ? `${s.name} · ${s.displayTitle}` : (s.name ?? 'Skill'),
      insertToken: s.name ?? s.displayTitle ?? 'skill',
      description: s.description ?? '可复用的专职技能工作流',
      icon: Sparkles,
    }));
    return [...prompts, ...mcps, ...skills];
  }, [mode, resources]);

  const tabs = useMemo(
    () =>
      mode === 'at'
        ? [
            { id: 'all', label: '全部' },
            { id: 'subagent', label: 'SubAgent' },
            { id: 'kb', label: '知识库' },
            { id: 'db', label: '数据库' },
          ]
        : [
            { id: 'all', label: '全部' },
            { id: 'prompt', label: '提示词' },
            { id: 'mcp', label: 'MCP' },
            { id: 'skill', label: 'Skill' },
          ],
    [mode],
  );

  const filteredItems = useMemo(() => {
    const q = query.trim().toLowerCase();
    return allItems.filter((item) => {
      if (activeCategory !== 'all' && item.category !== activeCategory) {
        return false;
      }
      if (!q) return true;
      return (
        item.name.toLowerCase().includes(q) ||
        item.insertToken.toLowerCase().includes(q) ||
        item.description.toLowerCase().includes(q) ||
        item.categoryLabel.toLowerCase().includes(q)
      );
    });
  }, [allItems, activeCategory, query]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query, activeCategory, filteredItems.length]);

  const handleSelect = useCallback(
    (item: CommandItem) => {
      const textarea = textAreaRef.current;
      if (textarea) {
        replaceTriggerInTextarea(textarea, triggerChar, item.insertToken, item.expandText);
      }
      onClose();
    },
    [textAreaRef, triggerChar, onClose],
  );

  // Position anchored cleanly above the composer textarea
  const updatePosition = useCallback(() => {
    const ta = textAreaRef.current;
    if (!ta) return;
    const container = ta.closest('form') ?? ta;
    const rect = container.getBoundingClientRect();
    setCoords({
      bottom: Math.max(12, window.innerHeight - rect.top + 8),
      left: Math.max(12, Math.min(rect.left, window.innerWidth - 400)),
    });
  }, [textAreaRef]);

  useLayoutEffect(() => {
    updatePosition();
    window.addEventListener('resize', updatePosition);
    window.addEventListener('scroll', updatePosition, true);
    return () => {
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', updatePosition, true);
    };
  }, [updatePosition]);

  // Sync query as the user keeps typing in the textarea, and auto-close if trigger is deleted
  useEffect(() => {
    const ta = textAreaRef.current;
    if (!ta) return;

    const syncFromTextarea = () => {
      const found = extractActiveTrigger(ta.value, ta.selectionStart ?? ta.value.length, triggerChar);
      if (!found) {
        onClose();
        return;
      }
      setQuery(found.query);
    };

    syncFromTextarea();
    ta.addEventListener('input', syncFromTextarea);
    ta.addEventListener('click', syncFromTextarea);
    return () => {
      ta.removeEventListener('input', syncFromTextarea);
      ta.removeEventListener('click', syncFromTextarea);
    };
  }, [textAreaRef, triggerChar, onClose]);

  // Keyboard navigation while focus remains in the textarea
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onClose();
        return;
      }
      if (filteredItems.length === 0) return;

      if (e.key === 'ArrowDown') {
        e.preventDefault();
        e.stopPropagation();
        setActiveIndex((prev) => (prev + 1) % filteredItems.length);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        e.stopPropagation();
        setActiveIndex((prev) => (prev - 1 + filteredItems.length) % filteredItems.length);
      } else if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault();
        e.stopPropagation();
        const item = filteredItems[activeIndex] ?? filteredItems[0];
        if (item) {
          handleSelect(item);
        }
      }
    };

    const onOutsideClick = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        menuRef.current &&
        !menuRef.current.contains(target) &&
        textAreaRef.current &&
        !textAreaRef.current.contains(target)
      ) {
        onClose();
      }
    };

    document.addEventListener('keydown', onKeyDown, true);
    document.addEventListener('mousedown', onOutsideClick);
    return () => {
      document.removeEventListener('keydown', onKeyDown, true);
      document.removeEventListener('mousedown', onOutsideClick);
    };
  }, [filteredItems, activeIndex, handleSelect, onClose, textAreaRef]);

  if (!coords) {
    return null;
  }

  return createPortal(
    <div
      ref={menuRef}
      role="listbox"
      data-testid={mode === 'at' ? 'vector-at-popover' : 'vector-slash-popover'}
      style={{ position: 'fixed', bottom: coords.bottom, left: coords.left }}
      className={POPOVER_CLASS}
    >
      <div className="mb-1 flex items-center justify-between gap-2 px-2 py-1">
        <span className="text-text-tertiary text-[11px] font-medium">
          {mode === 'at' ? '@ 引用 SubAgent、知识库或数据库' : '/ 调用 MCP 服务或 Skill 技能'}
        </span>
        {query && (
          <span className="bg-surface-tertiary text-text-secondary rounded px-1.5 py-0.5 text-[10px]">
            {triggerChar}
            {query}
          </span>
        )}
      </div>

      <div className="mb-1.5 flex items-center gap-1 px-1.5">
        {tabs.map((tab) => {
          const isSelected = activeCategory === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              data-testid={`command-tab-${tab.id}`}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => setActiveCategory(tab.id)}
              className={cn(
                'rounded-md px-2 py-1 text-[11px] font-medium transition-colors',
                isSelected
                  ? 'bg-surface-hover text-text-primary'
                  : 'text-text-tertiary hover:bg-surface-hover/60 hover:text-text-secondary',
              )}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {filteredItems.length === 0 ? (
        <div className="text-text-tertiary px-3 py-4 text-center text-xs">未找到匹配项</div>
      ) : (
        <div className="flex max-h-64 flex-col gap-0.5 overflow-y-auto">
          {filteredItems.map((item, idx) => {
            const Icon = item.icon;
            const isHighlighted = idx === activeIndex;
            return (
              <button
                key={item.id}
                type="button"
                role="option"
                aria-selected={isHighlighted}
                data-testid={`command-item-${item.id}`}
                onMouseDown={(e) => e.preventDefault()}
                onMouseEnter={() => setActiveIndex(idx)}
                onClick={() => handleSelect(item)}
                className={cn(
                  'flex w-full items-start gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors',
                  isHighlighted ? 'bg-surface-hover' : 'hover:bg-surface-hover/60',
                )}
              >
                <Icon
                  className={cn(
                    'mt-0.5 h-4 w-4 shrink-0',
                    item.category === 'subagent' && 'text-emerald-400',
                    item.category === 'kb' && 'text-sky-400',
                    item.category === 'db' && 'text-amber-400',
                    item.category === 'mcp' && 'text-violet-400',
                    item.category === 'skill' && 'text-cyan-400',
                  )}
                  aria-hidden="true"
                />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className="text-text-primary truncate text-[13px] font-medium">
                      {item.name}
                    </span>
                    <span className="bg-surface-tertiary/80 text-text-tertiary shrink-0 rounded px-1.5 py-px text-[10px]">
                      {item.categoryLabel}
                    </span>
                  </div>
                  <p className="text-text-tertiary mt-0.5 truncate text-[11px]">
                    {item.description}
                  </p>
                </div>
              </button>
            );
          })}
        </div>
      )}
    </div>,
    document.body,
  );
});

VectorCommandMenu.displayName = 'VectorCommandMenu';

export default VectorCommandMenu;
