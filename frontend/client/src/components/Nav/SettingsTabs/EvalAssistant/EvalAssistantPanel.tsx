import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Loader2 } from 'lucide-react';
import { useSetAtom } from 'jotai';
import { openSettingsAtom } from '~/components/Nav/Settings';
import {
  applyPhoenixBrandingAndLocale,
  applyPhoenixTheme,
  localizeSubtree,
  preparePhoenixAssistantRouting,
} from '~/components/EvalHub/phoenixBridge';
import { cn } from '~/utils';
import useVectorModels from '../Models/useVectorModels';

/**
 * Seamlessly embeds Phoenix's native `/phoenix/settings/agents` (General / Tools / Permissions /
 * Tracing & privacy / Chats & data) directly inside our main Settings modal with zero extra chrome,
 * unified colors, and full zh/en localization synced to system language.
 */
export default function EvalAssistantPanel() {
  const { i18n } = useTranslation();
  const isZh = (i18n.resolvedLanguage || i18n.language || 'zh').toLowerCase().startsWith('zh');
  const openSettings = useSetAtom(openSettingsAtom);
  const { data: models, isLoading: isLoadingModels, isError: hasModelError } = useVectorModels();
  const defaultModel = models?.find((model) => model.isDefault);

  const [isDark, setIsDark] = useState<boolean>(() =>
    document.documentElement.classList.contains('dark'),
  );
  const [frameReady, setFrameReady] = useState(false);
  const [phoenixStatus, setPhoenixStatus] = useState<'checking' | 'online' | 'unavailable'>(
    'checking',
  );
  const [phoenixError, setPhoenixError] = useState<string | null>(null);

  const checkPhoenix = useCallback(async (signal?: AbortSignal) => {
    setPhoenixStatus('checking');
    setPhoenixError(null);
    try {
      const response = await fetch('/phoenix/healthz', { signal, cache: 'no-store' });
      if (response.ok) {
        preparePhoenixAssistantRouting();
        setPhoenixStatus('online');
        return;
      }
      setPhoenixError(`HTTP ${response.status}`);
    } catch {
      if (signal?.aborted) return;
    }
    setPhoenixStatus('unavailable');
    setFrameReady(false);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void checkPhoenix(controller.signal);
    return () => controller.abort();
  }, [checkPhoenix]);

  const iframeRef = useRef<HTMLIFrameElement>(null);
  const observerRef = useRef<MutationObserver | null>(null);
  const isMutatingRef = useRef(false);
  const isZhRef = useRef(isZh);
  const isDarkRef = useRef(isDark);
  isZhRef.current = isZh;
  isDarkRef.current = isDark;

  useEffect(() => {
    const syncDark = () => setIsDark(document.documentElement.classList.contains('dark'));
    const obs = new MutationObserver(syncDark);
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    return () => obs.disconnect();
  }, []);

  useEffect(() => {
    const doc = iframeRef.current?.contentDocument;
    if (doc) {
      applyPhoenixTheme(doc, isDark, { settingsEmbedMode: true });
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
    const doc = iframeRef.current?.contentDocument;
    if (!doc) return;

    applyPhoenixTheme(doc, isDarkRef.current, { settingsEmbedMode: true });
    isMutatingRef.current = true;
    try {
      applyPhoenixBrandingAndLocale(doc, isZhRef.current);
    } finally {
      isMutatingRef.current = false;
    }
    setFrameReady(true);

    if (!doc.body) return;
    const pendingNodes = new Set<Node>();
    let timerId: number | null = null;

    const flush = () => {
      timerId = null;
      if (!doc.body) return;
      isMutatingRef.current = true;
      try {
        pendingNodes.forEach((n) => {
          if (n.isConnected) localizeSubtree(n, isZhRef.current);
        });
        pendingNodes.clear();
      } finally {
        isMutatingRef.current = false;
      }
    };

    const obs = new MutationObserver((mutations) => {
      if (isMutatingRef.current) return;
      for (const m of mutations) {
        m.addedNodes.forEach((n) => pendingNodes.add(n));
      }
      if (pendingNodes.size > 0 && timerId === null) {
        timerId = window.setTimeout(flush, 80);
      }
    });
    obs.observe(doc.body, { childList: true, subtree: true });
    observerRef.current = obs;
  }, []);

  useEffect(() => {
    return () => {
      observerRef.current?.disconnect();
    };
  }, []);

  return (
    <div
      data-testid="eval-assistant-settings-panel"
      className="relative -mx-1 flex h-[540px] w-full flex-col overflow-hidden"
    >
      <div className="border-border-light text-text-secondary flex items-center justify-between gap-4 border-b px-3 py-2 text-xs">
        <span>
          {isZh ? '主对话默认模型' : 'Main chat default model'}
          <span className="text-text-primary ml-2">
            {hasModelError
              ? isZh
                ? '暂时无法读取'
                : 'Unavailable'
              : (defaultModel?.modelName ??
                (isLoadingModels
                  ? isZh
                    ? '读取中…'
                    : 'Loading…'
                  : isZh
                    ? '未配置'
                    : 'Unconfigured'))}
          </span>
        </span>
        <button
          type="button"
          className="shrink-0 underline"
          onClick={() => openSettings({ tab: 'models' })}
        >
          {isZh ? '前往模型设置' : 'Open model settings'}
        </button>
      </div>
      {phoenixStatus === 'unavailable' ? (
        <div className="text-text-secondary flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
          <div className="text-text-primary text-sm font-medium">
            {isZh ? '评测助手设置暂不可用' : 'Evaluation assistant settings are unavailable'}
          </div>
          <p className="max-w-md text-xs">
            {isZh
              ? '请在项目的评测服务就绪后重试。'
              : 'Retry after the project’s evaluation service is ready.'}
          </p>
          {phoenixError && (
            <div
              role="alert"
              data-testid="eval-assistant-phoenix-error"
              className="max-w-md rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-300"
            >
              {phoenixError}
            </div>
          )}
          <button
            type="button"
            data-testid="eval-assistant-retry-btn"
            onClick={() => void checkPhoenix()}
            className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-500"
          >
            {isZh ? '重试' : 'Retry'}
          </button>
        </div>
      ) : phoenixStatus === 'checking' ? (
        <div className="text-text-secondary flex h-full items-center justify-center gap-2 text-xs">
          <Loader2 className="h-4 w-4 animate-spin text-[#6EEDDE]" />
          <span>{isZh ? '正在连接评测服务…' : 'Connecting to evaluation service…'}</span>
        </div>
      ) : (
        <>
          {!frameReady && (
            <div className="text-text-secondary absolute inset-0 z-10 flex items-center justify-center gap-2 text-xs">
              <Loader2 className="h-4 w-4 animate-spin text-[#6EEDDE]" />
              <span>{isZh ? '正在加载评测助手设置…' : 'Loading Assistant Settings…'}</span>
            </div>
          )}
          <iframe
            ref={iframeRef}
            data-testid="eval-native-settings-iframe"
            title="VectorRAG Assistant Settings"
            src="/phoenix/settings/agents"
            onLoad={handleIframeLoad}
            className={cn(
              'min-h-0 w-full flex-1 border-0 bg-transparent transition-opacity duration-150',
              frameReady ? 'opacity-100' : 'opacity-0',
            )}
          />
        </>
      )}
    </div>
  );
}
