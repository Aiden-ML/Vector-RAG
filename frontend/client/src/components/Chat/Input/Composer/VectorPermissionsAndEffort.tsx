import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useSetAtom } from 'jotai';
import { useToastContext } from '@librechat/client';
import { useTranslation } from 'react-i18next';
import { Check, ChevronDown, Eye, Info, Lock, Plus, Shield, ShieldAlert } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { openSettingsAtom } from '~/components/Nav/Settings';
import { ProviderIcon } from '~/components/Nav/SettingsTabs/Models/ProviderIcon';
import useVectorModels from '~/components/Nav/SettingsTabs/Models/useVectorModels';
import { vectorApi } from '~/services/vectorApi';
import { cn } from '~/utils';

export type LocalPermissionMode = 'review' | 'default' | 'auto' | 'full_auto';

const PERMISSION_STORAGE_KEY = 'vector_local_permission_mode_v1';
const ACTIVE_MODEL_STORAGE_KEY = 'vector_active_custom_model_v1';

interface PermissionOption {
  id: LocalPermissionMode;
  icon: LucideIcon;
  label: string;
  description: string;
  isRecommendedDefault?: boolean;
}

const PERMISSION_OPTIONS: PermissionOption[] = [
  {
    id: 'review',
    icon: Eye,
    label: '请求审核',
    description: '每条命令都需要批准。',
  },
  {
    id: 'default',
    icon: Lock,
    label: '默认',
    description: '敏感操作前征求同意。',
  },
  {
    id: 'auto',
    icon: Shield,
    label: '自动',
    description: '自动决定是否运行命令。',
    isRecommendedDefault: true,
  },
  {
    id: 'full_auto',
    icon: ShieldAlert,
    label: '全自动模式',
    description: '所有命令均可直接运行。',
  },
];

/** Symmetrical brain / neural-tree icon matching the user's reference mark. */
function BrainModelIcon({ className, style }: { className?: string; style?: React.CSSProperties }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
      style={style}
    >
      {/* Left hemisphere */}
      <path d="M12 18.5a2.8 2.8 0 0 1-5.1 1.1A3.1 3.1 0 0 1 4.2 15a3.3 3.3 0 0 1-.4-6.1A3.2 3.2 0 0 1 7.2 4.3a2.9 2.9 0 0 1 4.8 1.4" />
      {/* Right hemisphere */}
      <path d="M12 18.5a2.8 2.8 0 0 0 5.1 1.1A3.1 3.1 0 0 0 19.8 15a3.3 3.3 0 0 0 .4-6.1A3.2 3.2 0 0 0 16.8 4.3a2.9 2.9 0 0 0-4.8 1.4" />
      {/* Central vertical trunk */}
      <path d="M12 5.7V18.5" />
      {/* Upper Y-branch curves */}
      <path d="M9.3 10.2c1.6 0 2.7-1.1 2.7-2.6" />
      <path d="M14.7 10.2c-1.6 0-2.7-1.1-2.7-2.6" />
      {/* Lower inward curls */}
      <path d="M5.4 14.3a2.2 2.2 0 0 1 2.4-.7" />
      <path d="M18.6 14.3a2.2 2.2 0 0 0-2.4-.7" />
    </svg>
  );
}

export function readStoredPermission(): LocalPermissionMode {
  try {
    const raw = localStorage.getItem(PERMISSION_STORAGE_KEY) as LocalPermissionMode | null;
    if (raw && PERMISSION_OPTIONS.some((o) => o.id === raw)) return raw;
  } catch {
    // ignore storage errors
  }
  return 'auto';
}

function readStoredModelId(): string {
  try {
    return localStorage.getItem(ACTIVE_MODEL_STORAGE_KEY) ?? '';
  } catch {
    return '';
  }
}

function useFloatingMenuPosition(
  open: boolean,
  triggerRef: React.RefObject<HTMLButtonElement | null>,
  align: 'left' | 'right',
  portalIframe?: HTMLIFrameElement | null,
) {
  const [coords, setCoords] = useState<{
    top?: number;
    bottom?: number;
    left?: number;
    right?: number;
  } | null>(null);

  const update = useCallback(() => {
    const el = triggerRef.current;
    if (!el) return;
    const raw = el.getBoundingClientRect();
    const frameRect = portalIframe ? portalIframe.getBoundingClientRect() : null;
    const rectTop = frameRect ? frameRect.top + raw.top : raw.top;
    const rectBottom = frameRect ? frameRect.top + raw.bottom : raw.bottom;
    const rectLeft = frameRect ? frameRect.left + raw.left : raw.left;
    const rectRight = frameRect ? frameRect.left + raw.right : raw.right;

    // Open downwards if the trigger sits near the top of the viewport (e.g. Settings modal), else upwards
    const vertical =
      rectTop < 220
        ? { top: Math.max(8, rectBottom + 8) }
        : { bottom: Math.max(8, window.innerHeight - rectTop + 8) };

    if (align === 'left') {
      setCoords({ ...vertical, left: Math.max(8, rectLeft) });
    } else {
      setCoords({ ...vertical, right: Math.max(8, window.innerWidth - rectRight) });
    }
  }, [triggerRef, align, portalIframe]);

  useLayoutEffect(() => {
    if (!open) {
      setCoords(null);
      return;
    }
    update();
    window.addEventListener('resize', update);
    window.addEventListener('scroll', update, true);
    const frameWin = portalIframe?.contentWindow;
    frameWin?.addEventListener('resize', update);
    frameWin?.addEventListener('scroll', update, true);
    return () => {
      window.removeEventListener('resize', update);
      window.removeEventListener('scroll', update, true);
      frameWin?.removeEventListener('resize', update);
      frameWin?.removeEventListener('scroll', update, true);
    };
  }, [open, update, portalIframe]);

  return coords;
}

const POPOVER_SURFACE_CLASS =
  'z-[130] w-[15.5rem] overflow-hidden rounded-[var(--theme-menu-radius,0.75rem)] border border-[rgb(var(--border-menu)/var(--border-menu-alpha,var(--border-light-alpha,1)))] bg-[rgb(var(--surface-popover))] p-1.5 text-text-primary shadow-[var(--theme-menu-shadow,0_10px_24px_-4px_rgb(var(--black)/0.28),0_4px_10px_-4px_rgb(var(--black)/0.14))]';

export function LocalPermissionsPicker({ disabled = false }: { disabled?: boolean }) {
  const [mode, setMode] = useState<LocalPermissionMode>(() => readStoredPermission());
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const coords = useFloatingMenuPosition(open, triggerRef, 'right');

  useEffect(() => {
    if (!open) return;
    const onOutside = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        triggerRef.current &&
        !triggerRef.current.contains(target) &&
        menuRef.current &&
        !menuRef.current.contains(target)
      ) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onOutside);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onOutside);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const current = PERMISSION_OPTIONS.find((o) => o.id === mode) ?? PERMISSION_OPTIONS[2];
  const CurrentIcon = current.icon;

  const handleSelect = (next: LocalPermissionMode) => {
    setMode(next);
    try {
      localStorage.setItem(PERMISSION_STORAGE_KEY, next);
    } catch {
      // ignore
    }
    setOpen(false);
  };

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
        data-testid="composer-permissions-trigger"
        aria-expanded={open}
        aria-label="执行权限设置"
        className={cn(
          'text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex h-8 items-center gap-1.5 rounded-full px-2.5 text-[13px] font-normal transition-colors disabled:opacity-50',
          open && 'bg-surface-hover text-text-primary',
        )}
      >
        <CurrentIcon className="h-3.5 w-3.5 shrink-0 opacity-85" aria-hidden="true" />
        <span className="whitespace-nowrap">{current.label}</span>
        <ChevronDown
          className={cn(
            'h-3.5 w-3.5 shrink-0 opacity-65 transition-transform duration-150',
            open && 'rotate-180',
          )}
          aria-hidden="true"
        />
      </button>

      {open &&
        coords != null &&
        createPortal(
          <div
            ref={menuRef}
            data-testid="composer-permissions-menu"
            role="menu"
            style={{ position: 'fixed', bottom: coords.bottom, right: coords.right }}
            className={POPOVER_SURFACE_CLASS}
          >
            <div className="text-text-tertiary px-2.5 py-1 text-[11px] font-medium tracking-wide">
              执行权限
            </div>
            <div className="flex flex-col gap-0.5">
              {PERMISSION_OPTIONS.map((opt) => {
                const Icon = opt.icon;
                const selected = opt.id === mode;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    role="menuitemradio"
                    aria-checked={selected}
                    data-testid={`permission-option-${opt.id}`}
                    onClick={() => handleSelect(opt.id)}
                    className={cn(
                      'hover:bg-surface-hover flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors',
                      selected && 'bg-surface-hover/80',
                    )}
                  >
                    <Icon
                      className={cn(
                        'h-4 w-4 shrink-0',
                        selected ? 'text-text-primary' : 'text-text-secondary',
                      )}
                      aria-hidden="true"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="text-text-primary text-[13px] leading-snug font-medium">
                          {opt.label}
                        </span>
                        {opt.isRecommendedDefault && (
                          <span className="bg-surface-tertiary/80 text-text-secondary inline-flex items-center gap-0.5 rounded-full px-1.5 py-px text-[10px] leading-tight">
                            默认
                            <Info className="h-2.5 w-2.5 opacity-70" aria-hidden="true" />
                          </span>
                        )}
                      </div>
                      <p className="text-text-tertiary mt-0.5 text-[11px] leading-snug">
                        {opt.description}
                      </p>
                    </div>
                    {selected && (
                      <Check
                        className="text-text-primary h-3.5 w-3.5 shrink-0"
                        aria-hidden="true"
                      />
                    )}
                  </button>
                );
              })}
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}

export function ComposerModelPicker({
  disabled = false,
  storageKey = ACTIVE_MODEL_STORAGE_KEY,
  fallbackStorageKey = ACTIVE_MODEL_STORAGE_KEY,
  testId = 'composer-model-trigger',
  align = 'left',
  compact = false,
  portalHost = null,
  portalIframe = null,
  allowDefault = false,
}: {
  disabled?: boolean;
  storageKey?: string;
  fallbackStorageKey?: string;
  testId?: string;
  align?: 'left' | 'right';
  compact?: boolean;
  /** Optional DOM node inside a same-origin iframe so the trigger lives in-flow & shares z-order with iframe popovers. */
  portalHost?: HTMLElement | null;
  portalIframe?: HTMLIFrameElement | null;
  allowDefault?: boolean;
}) {
  const { i18n } = useTranslation();
  const isZh = (i18n.resolvedLanguage || i18n.language || 'zh').toLowerCase().startsWith('zh');
  const openSettings = useSetAtom(openSettingsAtom);
  const { data: models = [], isLoading, isError, refreshAfterChange } = useVectorModels();
  const { showToast } = useToastContext();
  const [isSelecting, setIsSelecting] = useState(false);
  const isChatModelPicker = storageKey === ACTIVE_MODEL_STORAGE_KEY;
  const readActiveId = useCallback(() => {
    try {
      const own = localStorage.getItem(storageKey);
      if (own) return own;
      if (fallbackStorageKey && fallbackStorageKey !== storageKey) {
        return localStorage.getItem(fallbackStorageKey) || '';
      }
      return '';
    } catch {
      return '';
    }
  }, [storageKey, fallbackStorageKey]);
  const [activeModelId, setActiveModelId] = useState<string>(() => readActiveId());
  const [open, setOpen] = useState(false);
  const [hovered, setHovered] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const coords = useFloatingMenuPosition(open, triggerRef, align, portalIframe);

  useEffect(() => {
    const sync = () => setActiveModelId(readActiveId());
    window.addEventListener('vector-active-model-updated', sync);
    window.addEventListener('storage', sync);
    return () => {
      window.removeEventListener('vector-active-model-updated', sync);
      window.removeEventListener('storage', sync);
    };
  }, [readActiveId]);

  useEffect(() => {
    if (!open) return;
    const onOutside = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        triggerRef.current &&
        !triggerRef.current.contains(target) &&
        menuRef.current &&
        !menuRef.current.contains(target)
      ) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onOutside);
    document.addEventListener('keydown', onKey);
    const frameDoc = portalIframe?.contentDocument;
    frameDoc?.addEventListener('mousedown', onOutside);
    frameDoc?.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onOutside);
      document.removeEventListener('keydown', onKey);
      frameDoc?.removeEventListener('mousedown', onOutside);
      frameDoc?.removeEventListener('keydown', onKey);
    };
  }, [open, portalIframe]);

  const defaultModel = models.find((model) => model.isDefault);
  const activeModel = isChatModelPicker
    ? defaultModel
    : (models.find((model) => model.id === activeModelId) ?? defaultModel);

  const handleSelectModel = async (id: string) => {
    if (isChatModelPicker) {
      setIsSelecting(true);
      try {
        await vectorApi.updateUserModel(id, { is_default: true });
        await refreshAfterChange();
      } catch {
        showToast({
          message: isZh ? '设置模型失败，请重试。' : 'Could not select model.',
          status: 'error',
        });
        return;
      } finally {
        setIsSelecting(false);
      }
    }
    setActiveModelId(id);
    try {
      localStorage.setItem(storageKey, id);
      window.dispatchEvent(new CustomEvent('vector-active-model-updated'));
    } catch {
      // ignore
    }
    setOpen(false);
  };

  const [isDark, setIsDark] = useState<boolean>(
    () => typeof document !== 'undefined' && document.documentElement.classList.contains('dark'),
  );

  useEffect(() => {
    if (!portalHost) return;
    const sync = () => setIsDark(document.documentElement.classList.contains('dark'));
    sync();
    const obs = new MutationObserver(sync);
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    return () => obs.disconnect();
  }, [portalHost]);

  const inlinePortalTriggerStyle: React.CSSProperties | undefined = portalHost
    ? {
        display: 'inline-flex',
        alignItems: 'center',
        gap: '6px',
        height: '28px',
        maxWidth: '176px',
        padding: '0 10px',
        borderRadius: '9999px',
        border: isDark ? '1px solid rgba(255, 255, 255, 0.12)' : '1px solid rgba(15, 23, 42, 0.14)',
        backgroundColor:
          open || hovered
            ? isDark
              ? 'rgba(255, 255, 255, 0.12)'
              : 'rgba(15, 23, 42, 0.08)'
            : isDark
              ? 'rgba(255, 255, 255, 0.06)'
              : 'rgba(15, 23, 42, 0.04)',
        color: isDark ? '#e4e4e7' : '#0f172a',
        fontSize: '12px',
        fontWeight: 500,
        cursor: disabled ? 'not-allowed' : 'pointer',
        outline: 'none',
        fontFamily: 'inherit',
        transition: 'background-color 150ms ease, border-color 150ms ease',
        whiteSpace: 'nowrap',
      }
    : undefined;

  const triggerButton = (
    <button
      ref={triggerRef}
      type="button"
      disabled={disabled}
      onClick={() => setOpen((v) => !v)}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      data-testid={testId}
      data-vector-model-trigger="true"
      aria-expanded={open}
      aria-label={isZh ? '选择模型' : 'Select model'}
      style={inlinePortalTriggerStyle}
      className={
        portalHost
          ? undefined
          : cn(
              'text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex shrink-0 items-center gap-1.5 rounded-full font-normal transition-colors disabled:opacity-50',
              compact
                ? 'bg-surface-secondary/90 border-border-light h-7 max-w-[11rem] border px-2.5 text-xs'
                : 'h-8 max-w-[14rem] px-2.5 text-[13px]',
              open && 'bg-surface-hover text-text-primary',
            )
      }
    >
      <BrainModelIcon
        style={
          portalHost ? { width: '15px', height: '15px', flexShrink: 0, opacity: 0.85 } : undefined
        }
        className={portalHost ? undefined : 'h-[15px] w-[15px] shrink-0 opacity-85'}
      />
      <span
        style={
          portalHost
            ? { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }
            : undefined
        }
        className={portalHost ? undefined : 'truncate'}
      >
        {activeModel ? activeModel.modelName : isZh ? '选择模型' : 'Select model'}
      </span>
      <ChevronDown
        style={
          portalHost
            ? {
                width: '13px',
                height: '13px',
                flexShrink: 0,
                opacity: 0.7,
                transform: open ? 'rotate(180deg)' : 'none',
                transition: 'transform 150ms ease',
              }
            : undefined
        }
        className={
          portalHost
            ? undefined
            : cn(
                'h-3.5 w-3.5 shrink-0 opacity-65 transition-transform duration-150',
                open && 'rotate-180',
              )
        }
        aria-hidden="true"
      />
    </button>
  );

  return (
    <>
      {portalHost ? createPortal(triggerButton, portalHost) : triggerButton}

      {open &&
        coords != null &&
        createPortal(
          <div
            ref={menuRef}
            data-testid={`${testId}-menu`}
            role="menu"
            style={{
              position: 'fixed',
              ...(coords.top !== undefined ? { top: coords.top } : {}),
              ...(coords.bottom !== undefined ? { bottom: coords.bottom } : {}),
              ...(coords.left !== undefined ? { left: coords.left } : {}),
              ...(coords.right !== undefined ? { right: coords.right } : {}),
              zIndex: 100020,
            }}
            className={POPOVER_SURFACE_CLASS}
          >
            <div className="text-text-tertiary px-2.5 py-1 text-[11px] font-medium tracking-wide">
              {isZh ? '模型' : 'Models'}
            </div>
            {isLoading && (
              <div role="status" className="text-text-tertiary px-2.5 py-2.5 text-xs">
                {isZh ? '正在加载模型…' : 'Loading models…'}
              </div>
            )}
            {isError && (
              <div role="status" className="text-text-tertiary px-2.5 py-2.5 text-xs">
                {isZh
                  ? '模型列表加载失败，请在设置中重试。'
                  : 'Could not load models. Retry in Settings.'}
              </div>
            )}
            {!isLoading && !isError && models.length === 0 && (
              <div className="text-text-tertiary px-2.5 py-2.5 text-xs leading-relaxed">
                {isZh ? '尚未添加模型，点击下方前往配置。' : 'No models configured yet.'}
              </div>
            )}
            {models.length > 0 && (
              <div className="flex max-h-60 flex-col gap-0.5 overflow-y-auto">
                {allowDefault && defaultModel && (
                  <button
                    type="button"
                    role="menuitemradio"
                    aria-checked={!models.some((model) => model.id === activeModelId)}
                    onClick={() => void handleSelectModel('')}
                    className="text-text-secondary hover:bg-surface-hover rounded-lg px-2.5 py-1.5 text-left text-[13px]"
                  >
                    {isZh ? '跟随默认模型' : 'Use default model'}
                  </button>
                )}
                {models.map((item) => {
                  const selected = (allowDefault ? activeModelId : activeModel?.id) === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      role="menuitemradio"
                      aria-checked={selected}
                      disabled={isSelecting}
                      onClick={() => void handleSelectModel(item.id)}
                      className={cn(
                        'hover:bg-surface-hover flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] transition-colors',
                        selected && 'bg-surface-hover/80',
                      )}
                    >
                      <span className="flex min-w-0 items-center gap-2">
                        <ProviderIcon providerId={item.providerId} className="h-4 w-4 shrink-0" />
                        <span className="text-text-primary truncate font-normal">
                          {item.modelName}
                        </span>
                      </span>
                      {selected && (
                        <Check
                          className="text-text-primary h-3.5 w-3.5 shrink-0"
                          aria-hidden="true"
                        />
                      )}
                    </button>
                  );
                })}
              </div>
            )}
            <div className="bg-surface-hover -mx-1 my-1 h-px" />
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                openSettings({ tab: 'models' });
              }}
              className="text-text-secondary hover:bg-surface-hover hover:text-text-primary flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs font-normal transition-colors"
            >
              <Plus className="h-3.5 w-3.5 opacity-80" aria-hidden="true" />
              <span>{isZh ? '管理模型配置' : 'Manage Models'}</span>
            </button>
          </div>,
          document.body,
        )}
    </>
  );
}
