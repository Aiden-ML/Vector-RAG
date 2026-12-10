import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Loader2 } from 'lucide-react';
import { ComposerModelPicker } from '~/components/Chat/Input/Composer/VectorPermissionsAndEffort';
import {
  applyPhoenixBrandingAndLocale,
  applyPhoenixTheme,
  ensurePhoenixModelPortalHost,
  localizeSubtree,
} from '~/components/EvalHub/phoenixBridge';
import { cn } from '~/utils';

export interface EvalAssistantSettingsState {
  enabled: boolean;
  defaultModelId: string;
}

const STORAGE_KEY = 'vector_eval_assistant_settings_v1';

const DEFAULT_SETTINGS: EvalAssistantSettingsState = {
  enabled: true,
  defaultModelId: '',
};

export function loadEvalAssistantSettings(): EvalAssistantSettingsState {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      return { ...DEFAULT_SETTINGS, ...(JSON.parse(raw) as Partial<EvalAssistantSettingsState>) };
    }
  } catch {
    // ignore storage errors
  }
  return DEFAULT_SETTINGS;
}

/**
 * Seamlessly embeds Phoenix's native `/phoenix/settings/agents` (General / Tools / Permissions /
 * Tracing & privacy / Chats & data) directly inside our main Settings modal with zero extra chrome,
 * unified colors, and full zh/en localization synced to system language.
 */
export default function EvalAssistantPanel() {
  const { i18n } = useTranslation();
  const isZh = (i18n.resolvedLanguage || i18n.language || 'zh').toLowerCase().startsWith('zh');

  const [isDark, setIsDark] = useState<boolean>(() =>
    document.documentElement.classList.contains('dark'),
  );
  const [frameReady, setFrameReady] = useState(false);
  const [settingsModelHost, setSettingsModelHost] = useState<HTMLElement | null>(null);

  const iframeRef = useRef<HTMLIFrameElement>(null);
  const observerRef = useRef<MutationObserver | null>(null);
  const isMutatingRef = useRef(false);
  const isZhRef = useRef(isZh);
  const isDarkRef = useRef(isDark);
  isZhRef.current = isZh;
  isDarkRef.current = isDark;

  const syncSettingsModelHost = useCallback(() => {
    const host = ensurePhoenixModelPortalHost(iframeRef.current, '[data-testid="content"]');
    setSettingsModelHost((prev) => {
      if (prev && prev.isConnected && prev === host) return prev;
      return host;
    });
  }, []);

  useEffect(() => {
    if (!frameReady) return;
    syncSettingsModelHost();
  }, [frameReady, syncSettingsModelHost]);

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
    syncSettingsModelHost();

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
      syncSettingsModelHost();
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
  }, [syncSettingsModelHost]);

  useEffect(() => {
    return () => {
      observerRef.current?.disconnect();
    };
  }, []);

  return (
    <div
      data-testid="eval-assistant-settings-panel"
      className="relative -mx-1 h-[540px] w-full overflow-hidden"
    >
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
          'h-full w-full border-0 bg-transparent transition-opacity duration-150',
          frameReady ? 'opacity-100' : 'opacity-0',
        )}
      />

      {/* Portal our main ComposerModelPicker directly into Phoenix's General -> Model slot */}
      {frameReady && settingsModelHost?.isConnected && (
        <ComposerModelPicker
          compact
          storageKey="vector_eval_assistant_active_model_v1"
          fallbackStorageKey="vector_active_custom_model_v1"
          testId="eval-settings-model-trigger"
          align="right"
          portalHost={settingsModelHost}
          portalIframe={iframeRef.current}
        />
      )}
    </div>
  );
}
