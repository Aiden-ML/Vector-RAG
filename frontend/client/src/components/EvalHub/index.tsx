import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useSetAtom } from 'jotai';
import { useTranslation } from 'react-i18next';
import {
  Activity,
  FlaskConical,
  GitCompare,
  LayoutGrid,
  Loader2,
  PanelRight,
  Scale,
  ShieldCheck,
} from 'lucide-react';
import OpenSidebar from '~/components/Chat/Menus/OpenSidebar';
import { ComposerModelPicker } from '~/components/Chat/Input/Composer/VectorPermissionsAndEffort';
import { openSettingsAtom } from '~/components/Nav/Settings';
import {
  loadEvalAssistantSettings,
  type EvalAssistantSettingsState,
} from '~/components/Nav/SettingsTabs/EvalAssistant/EvalAssistantPanel';
import useDrawerViewport from '~/hooks/Nav/useDrawerViewport';
import { cn } from '~/utils';
import {
  NativeEvalComparePanel,
  NativeEvalRunsPanel,
  NativeTelemetryPanel,
  NativeVersionGatePanel,
  type NativeEvalTab,
} from './NativeEvalPanels';
import {
  applyPhoenixBrandingAndLocale,
  applyPhoenixTheme,
  ensurePhoenixModelPortalHost,
  installPhoenixSettingsInterceptor,
  isPhoenixNativeAssistantOpen,
  localizeSubtree,
  syncAssistantHeroCopy,
  syncPhoenixInnerTopbarDocking,
  togglePhoenixNativeAssistant,
} from './phoenixBridge';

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

  const [isDark, setIsDark] = useState<boolean>(() => detectIsDark());
  const [evalViewMode, setEvalViewMode] = useState<'native' | 'phoenix'>('native');
  const [nativeTab, setNativeTab] = useState<NativeEvalTab>('telemetry');
  const [activeSection, setActiveSection] = useState<EvalSectionId>('dashboards');
  const [iframeSrc, setIframeSrc] = useState<string>('/phoenix/dashboards');
  const [frameReady, setFrameReady] = useState<boolean>(false);
  const [phoenixReachable, setPhoenixReachable] = useState<'checking' | 'online' | 'sleeping'>(
    'checking',
  );
  const [phoenixError, setPhoenixError] = useState<string | null>(null);
  const [nativeAssistantOpen, setNativeAssistantOpen] = useState<boolean>(false);
  const [assistantModelHost, setAssistantModelHost] = useState<HTMLElement | null>(null);
  const [assistantEnabled, setAssistantEnabled] = useState<boolean>(
    () => loadEvalAssistantSettings().enabled,
  );

  const checkAndWakePhoenix = useCallback(async (triggerWake = false) => {
    setPhoenixReachable('checking');
    setPhoenixError(null);
    try {
      if (triggerWake) {
        const wakeRes = await fetch('/api/services/phoenix/wake', { method: 'POST' });
        const wakeBody = (await wakeRes.json().catch(() => ({}))) as {
          lastError?: string;
          message?: string;
          status?: string;
        };
        if (!wakeRes.ok || wakeBody.status !== 'awake') {
          setPhoenixError(
            wakeBody.lastError ||
              wakeBody.message ||
              `Phoenix 服务当前未启动或未配置自动唤醒命令（HTTP ${wakeRes.status}）`,
          );
          setPhoenixReachable('sleeping');
          setFrameReady(false);
          return;
        }
      }
      const res = await fetch('/phoenix/dashboards', { method: 'HEAD' });
      if (res.ok) {
        setPhoenixReachable('online');
        return;
      }
      setPhoenixError(`Phoenix 仪表盘未就绪（HTTP ${res.status}）`);
    } catch (err) {
      setPhoenixError(err instanceof Error ? err.message : '无法连接 Phoenix 服务');
    }
    setPhoenixReachable('sleeping');
    setFrameReady(false);
  }, []);

  useEffect(() => {
    if (evalViewMode === 'phoenix') {
      void checkAndWakePhoenix(true);
    }
  }, [evalViewMode, checkAndWakePhoenix]);

  // Sync live when user toggles assistant enabled in main Settings -> Eval Assistant
  useEffect(() => {
    const onSettingsUpdate = (ev: Event) => {
      const detail = (ev as CustomEvent<EvalAssistantSettingsState>).detail;
      if (detail && typeof detail.enabled === 'boolean') {
        setAssistantEnabled(detail.enabled);
      } else {
        setAssistantEnabled(loadEvalAssistantSettings().enabled);
      }
    };
    window.addEventListener('vector-eval-assistant-settings-updated', onSettingsUpdate);
    return () =>
      window.removeEventListener('vector-eval-assistant-settings-updated', onSettingsUpdate);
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

  const iframeRef = useRef<HTMLIFrameElement>(null);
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

  const syncAssistantModelHost = useCallback(() => {
    const doc = iframeRef.current?.contentDocument;
    if (doc) {
      syncAssistantHeroCopy(doc, isZhRef.current);
    }
    const host = ensurePhoenixModelPortalHost(iframeRef.current, '.chat__input');
    setAssistantModelHost((prev) => {
      if (prev && prev.isConnected && prev === host) return prev;
      return host;
    });
  }, []);

  useEffect(() => {
    if (!visible) return;
    window.addEventListener('resize', measureSlidingPill);
    return () => window.removeEventListener('resize', measureSlidingPill);
  }, [visible, measureSlidingPill]);

  useEffect(() => {
    if (!visible || !frameReady) return;
    syncAssistantModelHost();
  }, [visible, frameReady, nativeAssistantOpen, syncAssistantModelHost]);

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
    if (!doc || !win) return;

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
    syncAssistantModelHost();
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
        syncAssistantModelHost();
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
  }, [handleOpenEvalAssistantSettings, syncAssistantModelHost]);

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
      syncAssistantModelHost();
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
      {/* Responsive Centered Sliding-Pill Top Bar */}
      <header
        data-testid="eval-hub-topbar"
        className="border-border-light bg-surface-canvas flex min-h-12 shrink-0 flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5 sm:px-4"
      >
        <div className="flex items-center gap-2">
          {isSmallScreen && <OpenSidebar />}
          <div className="border-border-light bg-surface-primary/80 inline-flex shrink-0 items-center rounded-lg border p-0.5 text-xs">
            <button
              type="button"
              data-testid="eval-mode-native"
              onClick={() => setEvalViewMode('native')}
              className={cn(
                'shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 font-medium transition-colors',
                evalViewMode === 'native'
                  ? 'bg-surface-hover text-[#6EEDDE]'
                  : 'text-text-secondary hover:text-text-primary',
              )}
            >
              {isZh ? '原生评测' : 'Native Eval'}
            </button>
            <button
              type="button"
              data-testid="eval-mode-phoenix"
              onClick={() => setEvalViewMode('phoenix')}
              className={cn(
                'shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 font-medium transition-colors',
                evalViewMode === 'phoenix'
                  ? 'bg-surface-hover text-[#6EEDDE]'
                  : 'text-text-secondary hover:text-text-primary',
              )}
            >
              Phoenix
            </button>
          </div>
        </div>

        {evalViewMode === 'native' ? (
          <div
            role="tablist"
            aria-label={isZh ? '原生评测导航' : 'Native Evaluation Modules'}
            className="border-border-light bg-surface-primary/85 inline-flex max-w-full items-center gap-1 overflow-x-auto rounded-xl border p-1"
          >
            {(
              [
                { id: 'telemetry', labelZh: '遥测与 Trace', labelEn: 'Telemetry', icon: Activity },
                { id: 'eval_runs', labelZh: 'Ragas 评测', labelEn: 'Eval Runs', icon: FlaskConical },
                { id: 'compare', labelZh: 'A/B 对比', labelEn: 'A/B Compare', icon: GitCompare },
                { id: 'version_gate', labelZh: '版本门禁', labelEn: 'Version Gate', icon: ShieldCheck },
              ] as const
            ).map((tab) => {
              const Icon = tab.icon;
              const active = nativeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  data-testid={`eval-native-${tab.id}`}
                  onClick={() => setNativeTab(tab.id)}
                  className={cn(
                    'inline-flex h-7 shrink-0 items-center gap-1.5 rounded-lg px-3 text-xs font-medium transition-colors',
                    active
                      ? 'bg-surface-hover text-[#6EEDDE]'
                      : 'text-text-secondary hover:text-text-primary',
                  )}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{isZh ? tab.labelZh : tab.labelEn}</span>
                </button>
              );
            })}
          </div>
        ) : (
          /* Center: overlapping segmented capsule with smooth sliding indicator */
          <div
            ref={navContainerRef}
            role="tablist"
            aria-label={isZh ? '评测模块导航' : 'Evaluation Modules'}
            className="border-border-light bg-surface-primary/85 relative inline-flex items-center rounded-xl border p-1"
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
        )}

        {/* Right: restrained trigger for Phoenix's REAL native interactive AI Assistant */}
        <div className="flex items-center justify-end">
          {evalViewMode === 'phoenix' && assistantEnabled && (
            <button
              type="button"
              data-testid="eval-assistant-toggle"
              aria-pressed={nativeAssistantOpen}
              onClick={handleToggleNativeAssistant}
              className={cn(
                'inline-flex h-8 shrink-0 whitespace-nowrap items-center gap-1.5 rounded-xl border px-3 text-xs font-medium transition-colors',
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

      {/* Native Backend /v1/eval/* Views */}
      {evalViewMode === 'native' && (
        <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
          {nativeTab === 'telemetry' && <NativeTelemetryPanel />}
          {nativeTab === 'eval_runs' && <NativeEvalRunsPanel />}
          {nativeTab === 'compare' && <NativeEvalComparePanel />}
          {nativeTab === 'version_gate' && <NativeVersionGatePanel />}
        </div>
      )}

      {/* Keep-alive Arize Phoenix Frontend with On-Demand Wake / Standby */}
      <div
        className={cn(
          'relative min-h-0 flex-1 overflow-hidden',
          evalViewMode === 'phoenix' ? 'flex' : 'hidden',
        )}
      >
        {phoenixReachable === 'sleeping' ? (
          <div className="bg-surface-canvas text-text-secondary flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
            <div className="text-text-primary text-sm font-medium">
              {isZh ? 'Phoenix 深度评测引擎当前处于休眠待命状态' : 'Phoenix Engine is in Standby Mode'}
            </div>
            <p className="max-w-md text-xs">
              {isZh
                ? '为节约内存与 CPU 开销，重型观测引擎在空闲时会自动休眠释放资源；点击下方按钮可按需唤醒，或直接切回原生评测模块。'
                : 'To conserve memory and CPU, the heavy Phoenix observability engine sleeps while idle. Wake it on demand or use Native Eval.'}
            </p>
            {phoenixError && (
              <div
                role="alert"
                data-testid="eval-phoenix-error"
                className="max-w-md rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-300"
              >
                {phoenixError}
              </div>
            )}
            <div className="flex items-center gap-2">
              <button
                type="button"
                data-testid="eval-phoenix-wake-btn"
                onClick={() => void checkAndWakePhoenix(true)}
                className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-500"
              >
                {isZh ? '唤醒 Phoenix 服务' : 'Wake Phoenix'}
              </button>
              <button
                type="button"
                onClick={() => setEvalViewMode('native')}
                className="border-border-medium hover:bg-surface-hover rounded-lg border px-3.5 py-1.5 text-xs font-medium"
              >
                {isZh ? '返回原生评测' : 'Back to Native Eval'}
              </button>
            </div>
          </div>
        ) : phoenixReachable === 'checking' ? (
          <div className="bg-surface-canvas text-text-secondary flex flex-1 items-center justify-center gap-2 text-xs">
            <Loader2 className="h-4 w-4 animate-spin text-[#6EEDDE]" />
            <span>{isZh ? '正在检测并唤醒 Phoenix 评测引擎…' : 'Waking Evaluation Engine…'}</span>
          </div>
        ) : (
          <>
            {!frameReady && (
              <div className="bg-surface-canvas text-text-secondary absolute inset-0 z-10 flex items-center justify-center gap-2 text-xs">
                <Loader2 className="h-4 w-4 animate-spin text-[#6EEDDE]" />
                <span>{isZh ? '正在加载 Phoenix 评测引擎…' : 'Loading Evaluation Engine…'}</span>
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

        {/* Portal our main ComposerModelPicker directly into Phoenix's in-flow toolbar slot so
            Phoenix's permission popover naturally renders on top of it with zero flicker */}
        {frameReady && assistantModelHost?.isConnected && (
          <ComposerModelPicker
            compact
            storageKey="vector_eval_assistant_active_model_v1"
            fallbackStorageKey="vector_active_custom_model_v1"
            testId="eval-assistant-model-trigger"
            align="left"
            portalHost={assistantModelHost}
            portalIframe={iframeRef.current}
          />
        )}
      </div>
    </div>
  );
}
