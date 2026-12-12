import { Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useSetAtom } from 'jotai';
import { useTranslation } from 'react-i18next';
import { SettingsTabValues } from 'librechat-data-provider';
import { Activity, FlaskConical, LayoutGrid, Loader2, PanelRight, Scale } from 'lucide-react';
import OpenSidebar from '~/components/Chat/Menus/OpenSidebar';
import { ComposerModelPicker } from '~/components/Chat/Input/Composer/VectorPermissionsAndEffort';
import { openSettingsAtom } from '~/components/Nav/Settings';
import useVectorModels from '~/components/Nav/SettingsTabs/Models/useVectorModels';
import useDrawerViewport from '~/hooks/Nav/useDrawerViewport';
import { useGetStartupConfig } from '~/data-provider';
import { lazyWithRecovery } from '~/lib/assets/lazy';
import { cn } from '~/utils';
import {
  applyPhoenixBrandingAndLocale,
  applyPhoenixTheme,
  ensurePhoenixAssistantModelHost,
  installPhoenixSettingsInterceptor,
  isPhoenixAssistantEnabled,
  isPhoenixAssistantSettingsChange,
  isPhoenixNativeAssistantOpen,
  localizeSubtree,
  preparePhoenixAssistantRouting,
  syncAssistantHeroCopy,
  syncPhoenixInnerTopbarDocking,
  togglePhoenixNativeAssistant,
} from './phoenixBridge';
import {
  EVAL_ASSISTANT_MODEL_STORAGE_KEY,
  installPhoenixAssistantAuth,
} from './phoenixAssistantAuth';

const PhoenixRegression = lazyWithRecovery(() => import('./PhoenixRegression'));

type EvalSectionId = 'dashboards' | 'tracing' | 'datasets' | 'evaluators';

interface EvalSectionTab {
  id: EvalSectionId;
  path: string;
  matchPrefix: string[];
  labelZh: string;
  labelEn: string;
  icon: typeof LayoutGrid;
}

const EVAL_SECTIONS: EvalSectionTab[] = [
  {
    id: 'dashboards',
    path: '/phoenix/dashboards',
    matchPrefix: ['/phoenix/dashboards'],
    labelZh: '指标大盘',
    labelEn: 'Dashboards',
    icon: LayoutGrid,
  },
  {
    id: 'tracing',
    path: '/phoenix/projects',
    matchPrefix: ['/phoenix/projects'],
    labelZh: '链路追踪',
    labelEn: 'Tracing',
    icon: Activity,
  },
  {
    id: 'datasets',
    path: '/phoenix/datasets',
    matchPrefix: ['/phoenix/datasets', '/phoenix/experiments'],
    labelZh: '评测集与实验',
    labelEn: 'Datasets & Experiments',
    icon: FlaskConical,
  },
  {
    id: 'evaluators',
    path: '/phoenix/evaluators',
    matchPrefix: ['/phoenix/evaluators'],
    labelZh: '评测器',
    labelEn: 'Evaluators',
    icon: Scale,
  },
];

function detectIsDark(): boolean {
  return document.documentElement.classList.contains('dark');
}

function resolveSectionFromPath(pathname: string): EvalSectionId {
  for (const tab of EVAL_SECTIONS) {
    if (tab.matchPrefix.some((p) => pathname.startsWith(p))) {
      return tab.id;
    }
  }
  return 'dashboards';
}

export interface EvalHubPageProps {
  /** Keep-alive visibility toggle controlled by RootLayout so leaving /evals never destroys the iframe. */
  visible?: boolean;
}

export default function EvalHubPage({ visible = true }: EvalHubPageProps) {
  const isSmallScreen = useDrawerViewport();
  const { i18n } = useTranslation();
  const isZh = (i18n.resolvedLanguage || i18n.language || 'zh').toLowerCase().startsWith('zh');
  const openSettings = useSetAtom(openSettingsAtom);
  const { data: startupConfig } = useGetStartupConfig();
  const { data: models } = useVectorModels();
  const modelCatalogRef = useRef(models);
  modelCatalogRef.current = models;

  const [isDark, setIsDark] = useState<boolean>(() => detectIsDark());
  const [activeSection, setActiveSection] = useState<EvalSectionId>('dashboards');
  const [iframeSrc, setIframeSrc] = useState<string>('/phoenix/dashboards');
  const [frameReady, setFrameReady] = useState<boolean>(false);
  const [phoenixReachable, setPhoenixReachable] = useState<'checking' | 'online' | 'unavailable'>(
    'checking',
  );
  const [phoenixError, setPhoenixError] = useState<string | null>(null);
  const [nativeAssistantOpen, setNativeAssistantOpen] = useState<boolean>(false);
  const [assistantModelHost, setAssistantModelHost] = useState<HTMLElement | null>(null);
  const [assistantEnabled, setAssistantEnabled] = useState(isPhoenixAssistantEnabled);
  const iframeRef = useRef<HTMLIFrameElement>(null);

  const checkPhoenix = useCallback(async (signal?: AbortSignal) => {
    setPhoenixReachable('checking');
    setPhoenixError(null);
    try {
      const response = await fetch('/phoenix/healthz', { signal, cache: 'no-store' });
      if (response.ok) {
        preparePhoenixAssistantRouting();
        setPhoenixReachable('online');
        return;
      }
      setPhoenixError(String(response.status));
    } catch {
      if (signal?.aborted) return;
    }
    setPhoenixReachable('unavailable');
    setFrameReady(false);
  }, []);

  useEffect(() => {
    // Root keeps the dashboard mounted across route changes, including the ready iframe.
    const controller = new AbortController();
    void checkPhoenix(controller.signal);
    return () => controller.abort();
  }, [checkPhoenix]);

  useEffect(() => {
    const onSettingsUpdate = (event: StorageEvent) => {
      if (isPhoenixAssistantSettingsChange(event)) {
        setAssistantEnabled(isPhoenixAssistantEnabled());
        // Phoenix loads browser preferences when its frame starts. Keep the current route.
        iframeRef.current?.contentWindow?.location.reload();
      }
    };
    window.addEventListener('storage', onSettingsUpdate);
    return () => window.removeEventListener('storage', onSettingsUpdate);
  }, []);

  const handleOpenEvalAssistantSettings = useCallback(() => {
    openSettings({ tab: 'evalAssistant' });
  }, [openSettings]);

  // Sliding pill indicator measurement
  const navContainerRef = useRef<HTMLDivElement>(null);
  const tabButtonRefs = useRef<Record<EvalSectionId, HTMLButtonElement | null>>({
    dashboards: null,
    tracing: null,
    datasets: null,
    evaluators: null,
  });
  const [pillRect, setPillRect] = useState<{ left: number; width: number }>({ left: 0, width: 0 });

  const observerRef = useRef<MutationObserver | null>(null);
  const isMutatingRef = useRef(false);
  const isZhRef = useRef(isZh);
  const isDarkRef = useRef(isDark);
  isZhRef.current = isZh;
  isDarkRef.current = isDark;

  const measureSlidingPill = useCallback(() => {
    const btn = tabButtonRefs.current[activeSection];
    if (!btn) return;
    setPillRect({
      left: btn.offsetLeft,
      width: btn.offsetWidth,
    });
  }, [activeSection]);

  useLayoutEffect(() => {
    if (!visible) return;
    measureSlidingPill();
  }, [visible, activeSection, isZh, measureSlidingPill]);

  const syncAssistant = useCallback(() => {
    const doc = iframeRef.current?.contentDocument;
    if (doc) {
      syncAssistantHeroCopy(doc, isZhRef.current);
    }
    setAssistantModelHost(doc ? ensurePhoenixAssistantModelHost(doc) : null);
  }, []);

  useEffect(() => {
    if (!visible) return;
    window.addEventListener('resize', measureSlidingPill);
    return () => window.removeEventListener('resize', measureSlidingPill);
  }, [visible, measureSlidingPill]);

  useEffect(() => {
    if (!visible || !frameReady) return;
    syncAssistant();
  }, [visible, frameReady, nativeAssistantOpen, syncAssistant]);

  useEffect(() => {
    const sync = () => setIsDark(detectIsDark());
    const obs = new MutationObserver(sync);
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    return () => obs.disconnect();
  }, []);

  useEffect(() => {
    const doc = iframeRef.current?.contentDocument;
    if (doc) {
      applyPhoenixTheme(doc, isDark);
    }
  }, [isDark]);

  useEffect(() => {
    const doc = iframeRef.current?.contentDocument;
    if (!doc) return;
    isMutatingRef.current = true;
    try {
      applyPhoenixBrandingAndLocale(doc, isZh);
    } finally {
      isMutatingRef.current = false;
    }
  }, [isZh]);

  const handleIframeLoad = useCallback(() => {
    observerRef.current?.disconnect();

    const iframe = iframeRef.current;
    const doc = iframe?.contentDocument;
    const win = iframe?.contentWindow;
    if (!iframe || !doc || !win) return;

    installPhoenixAssistantAuth(iframe, () => {
      try {
        const selectedId = window.localStorage.getItem(EVAL_ASSISTANT_MODEL_STORAGE_KEY);
        return modelCatalogRef.current?.find((model) => model.id === selectedId)?.id;
      } catch {
        return undefined;
      }
    });
    applyPhoenixTheme(doc, isDarkRef.current);
    installPhoenixSettingsInterceptor(doc, handleOpenEvalAssistantSettings);
    isMutatingRef.current = true;
    try {
      applyPhoenixBrandingAndLocale(doc, isZhRef.current);
    } finally {
      isMutatingRef.current = false;
    }

    const path = win.location.pathname || '/phoenix/dashboards';
    // Guard: if Phoenix ever lands on /phoenix/settings/*, redirect back and open our main Settings
    if (path.startsWith('/phoenix/settings')) {
      win.history.replaceState({}, '', '/phoenix/dashboards');
      win.dispatchEvent(new (win as Window & typeof globalThis).PopStateEvent('popstate'));
      handleOpenEvalAssistantSettings();
    } else {
      setActiveSection(resolveSectionFromPath(path));
    }
    setNativeAssistantOpen(isPhoenixNativeAssistantOpen(doc));
    syncAssistant();
    setFrameReady(true);

    if (!doc.body) return;

    const pendingNodes = new Set<Node>();
    let timerId: number | null = null;

    const flushPending = () => {
      timerId = null;
      if (!doc.body) return;
      isMutatingRef.current = true;
      try {
        pendingNodes.forEach((node) => {
          if (node.isConnected) {
            localizeSubtree(node, isZhRef.current);
          }
        });
        pendingNodes.clear();
        syncPhoenixInnerTopbarDocking(doc);
      } finally {
        isMutatingRef.current = false;
      }

      try {
        setNativeAssistantOpen(isPhoenixNativeAssistantOpen(doc));
        syncAssistant();
        const nextPath = win.location.pathname;
        if (nextPath && nextPath.startsWith('/phoenix/settings')) {
          win.history.replaceState({}, '', '/phoenix/dashboards');
          win.dispatchEvent(new (win as Window & typeof globalThis).PopStateEvent('popstate'));
          handleOpenEvalAssistantSettings();
        } else if (nextPath) {
          setActiveSection(resolveSectionFromPath(nextPath));
        }
      } catch {
        // ignore
      }
    };

    const obs = new MutationObserver((mutations) => {
      if (isMutatingRef.current) return;
      for (const m of mutations) {
        m.addedNodes.forEach((n) => pendingNodes.add(n));
      }
      if (pendingNodes.size > 0 && timerId === null) {
        timerId = window.setTimeout(flushPending, 90);
      }
    });

    obs.observe(doc.body, { childList: true, subtree: true });
    observerRef.current = obs;
  }, [handleOpenEvalAssistantSettings, syncAssistant]);

  useEffect(() => {
    return () => {
      observerRef.current?.disconnect();
    };
  }, []);

  const handleSelectSection = (tab: EvalSectionTab) => {
    setActiveSection(tab.id);

    try {
      const iframe = iframeRef.current;
      const win = iframe?.contentWindow;
      const doc = iframe?.contentDocument;
      if (win && doc && frameReady) {
        if (win.location.pathname !== tab.path) {
          win.history.pushState({}, '', tab.path);
          win.dispatchEvent(new (win as Window & typeof globalThis).PopStateEvent('popstate'));
        }
        window.setTimeout(() => {
          if (doc.body) {
            syncPhoenixInnerTopbarDocking(doc);
          }
        }, 120);
        return;
      }
    } catch {
      // fallback
    }

    setFrameReady(false);
    setIframeSrc(tab.path);
  };

  const handleToggleNativeAssistant = () => {
    const iframe = iframeRef.current;
    const win = iframe?.contentWindow;
    const doc = iframe?.contentDocument;
    if (!win || !doc) return;
    togglePhoenixNativeAssistant(win, doc);
    window.setTimeout(() => {
      setNativeAssistantOpen(isPhoenixNativeAssistantOpen(doc));
      syncPhoenixInnerTopbarDocking(doc);
      syncAssistant();
    }, 150);
  };

  return (
    <div
      data-testid="eval-hub-page"
      className={cn(
        'bg-surface-canvas text-text-primary h-full w-full flex-col overflow-hidden',
        visible ? 'flex' : 'hidden',
      )}
    >
      {/* Clean Centered Sliding-Pill Top Bar */}
      <header
        data-testid="eval-hub-topbar"
        className="border-border-light bg-surface-canvas grid h-12 shrink-0 grid-cols-[1fr_auto_1fr] items-center gap-2 border-b px-4"
      >
        <div className="flex items-center">{isSmallScreen && <OpenSidebar />}</div>

        {/* Center: overlapping segmented capsule with smooth sliding indicator */}
        <div
          ref={navContainerRef}
          role="tablist"
          aria-label={isZh ? '评测模块导航' : 'Evaluation Modules'}
          className="border-border-light bg-surface-primary/85 relative inline-flex max-w-full items-center overflow-x-auto rounded-xl border p-1"
        >
          {pillRect.width > 0 && (
            <div
              data-testid="eval-nav-sliding-pill"
              aria-hidden="true"
              className="border-border-medium/70 bg-surface-hover pointer-events-none absolute top-1 bottom-1 left-0 rounded-lg border shadow-sm transition-all duration-200 ease-out"
              style={{
                width: `${pillRect.width}px`,
                transform: `translateX(${pillRect.left}px)`,
              }}
            />
          )}

          {EVAL_SECTIONS.map((tab) => {
            const Icon = tab.icon;
            const active = activeSection === tab.id;
            return (
              <button
                key={tab.id}
                ref={(el) => {
                  tabButtonRefs.current[tab.id] = el;
                }}
                type="button"
                role="tab"
                aria-selected={active}
                data-testid={`eval-nav-${tab.id}`}
                onClick={() => handleSelectSection(tab)}
                className={cn(
                  'relative z-10 inline-flex h-7 shrink-0 items-center gap-1.5 rounded-lg px-3.5 text-xs font-medium transition-colors duration-150',
                  active ? 'text-[#6EEDDE]' : 'text-text-secondary hover:text-text-primary',
                )}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{isZh ? tab.labelZh : tab.labelEn}</span>
              </button>
            );
          })}
        </div>

        {/* Right: restrained trigger for native interactive AI Assistant */}
        <div className="flex items-center justify-end gap-2">
          {startupConfig?.langfuseConnectionAccess === true && (
            <button
              type="button"
              className="border-border-light hover:bg-surface-hover rounded-xl border px-3 py-1.5 text-xs"
              onClick={() => openSettings({ tab: SettingsTabValues.LANGFUSE })}
            >
              Langfuse
            </button>
          )}
          {assistantEnabled && (
            <button
              type="button"
              data-testid="eval-assistant-toggle"
              aria-pressed={nativeAssistantOpen}
              onClick={handleToggleNativeAssistant}
              className={cn(
                'inline-flex h-8 shrink-0 items-center gap-1.5 rounded-xl border px-3 text-xs font-medium whitespace-nowrap transition-colors',
                nativeAssistantOpen
                  ? 'border-border-medium bg-surface-hover text-[#6EEDDE]'
                  : 'border-border-light bg-surface-primary/80 text-text-secondary hover:bg-surface-hover hover:text-text-primary',
              )}
            >
              <PanelRight className="h-3.5 w-3.5" />
              <span>{isZh ? '评测助手' : 'Assistant'}</span>
            </button>
          )}
        </div>
      </header>
      {visible && activeSection === 'datasets' && (
        <Suspense fallback={null}>
          <PhoenixRegression />
        </Suspense>
      )}

      {/* Keep the ready frame mounted when switching to other Vector pages. */}
      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        {phoenixReachable === 'unavailable' ? (
          <div
            role="alert"
            className="bg-surface-canvas text-text-secondary flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center text-xs"
          >
            <span>
              {isZh ? '评测服务暂不可用' : 'Evaluation service is unavailable'}
              {phoenixError ? ` (HTTP ${phoenixError})` : ''}
            </span>
            <button
              type="button"
              className="text-text-primary underline"
              onClick={() => void checkPhoenix()}
            >
              {isZh ? '重试' : 'Retry'}
            </button>
          </div>
        ) : phoenixReachable === 'checking' ? (
          <div className="bg-surface-canvas text-text-secondary flex flex-1 items-center justify-center gap-2 text-xs">
            <Loader2 className="h-4 w-4 animate-spin text-[#6EEDDE]" />
            <span>{isZh ? '正在连接评测服务…' : 'Connecting to evaluation service…'}</span>
          </div>
        ) : (
          <>
            {!frameReady && (
              <div className="bg-surface-canvas text-text-secondary absolute inset-0 z-10 flex items-center justify-center gap-2 text-xs">
                <Loader2 className="h-4 w-4 animate-spin text-[#6EEDDE]" />
                <span>{isZh ? '正在加载评测引擎…' : 'Loading Evaluation Engine…'}</span>
              </div>
            )}
            <iframe
              ref={iframeRef}
              data-testid="eval-phoenix-iframe"
              title="VectorRAG Evaluation Engine"
              src={iframeSrc}
              onLoad={handleIframeLoad}
              className={cn(
                'h-full w-full border-0 transition-opacity duration-150',
                frameReady ? 'opacity-100' : 'opacity-0',
              )}
            />
          </>
        )}
      </div>
      {visible && frameReady && assistantModelHost?.isConnected && (
        <ComposerModelPicker
          storageKey={EVAL_ASSISTANT_MODEL_STORAGE_KEY}
          fallbackStorageKey={EVAL_ASSISTANT_MODEL_STORAGE_KEY}
          testId="eval-assistant-model-trigger"
          portalHost={assistantModelHost}
          portalIframe={iframeRef.current}
          allowDefault
        />
      )}
    </div>
  );
}
