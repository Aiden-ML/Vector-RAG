import { useState } from 'react';
import { useAtomValue, useSetAtom } from 'jotai';
import { useTranslation } from 'react-i18next';
import { SettingsTabValues } from 'librechat-data-provider';
import OpenSidebar from '~/components/Chat/Menus/OpenSidebar';
import { openSettingsAtom } from '~/components/Nav/Settings';
import { useGetStartupConfig } from '~/data-provider';
import { cn } from '~/utils';
import {
  NativeEvalComparePanel,
  NativeEvalRunsPanel,
  NativeTelemetryPanel,
  NativeVersionGatePanel,
} from './NativeEvalPanels';
import EvalAssistant, { evalAssistantEnabledAtom } from './EvalAssistant';

const tabs = [
  { id: 'dashboards', zh: '指标与轨迹', en: 'Metrics & traces', Component: NativeTelemetryPanel },
  {
    id: 'datasets',
    zh: '数据集与实验',
    en: 'Datasets & experiments',
    Component: NativeEvalRunsPanel,
  },
  { id: 'compare', zh: '实验对比', en: 'Compare runs', Component: NativeEvalComparePanel },
  { id: 'evaluators', zh: '发布评测', en: 'Release evaluation', Component: NativeVersionGatePanel },
];

export interface EvalHubPageProps {
  /** 路由隐藏后保留当前页状态。 */
  visible?: boolean;
}

export default function EvalHubPage({ visible = true }: EvalHubPageProps) {
  const { i18n } = useTranslation();
  const isZh = (i18n.resolvedLanguage || i18n.language || 'zh').startsWith('zh');
  const [active, setActive] = useState(tabs[0]);
  const [isAssistantOpen, setIsAssistantOpen] = useState(false);
  const isAssistantEnabled = useAtomValue(evalAssistantEnabledAtom);
  const openSettings = useSetAtom(openSettingsAtom);
  const { data: startupConfig } = useGetStartupConfig();

  return (
    <div
      data-testid="eval-hub-page"
      className={cn(
        'bg-surface-canvas text-text-primary h-full w-full flex-col overflow-hidden',
        visible ? 'flex' : 'hidden',
      )}
    >
      <header
        data-testid="eval-hub-topbar"
        className="border-border-light flex shrink-0 items-center gap-3 overflow-x-auto border-b px-3 py-2"
      >
        <OpenSidebar testId="eval-open-sidebar" />
        <nav className="flex flex-1 items-center gap-1" aria-label={isZh ? '评测' : 'Evaluation'}>
          {tabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              data-testid={`eval-nav-${tab.id}`}
              aria-pressed={active.id === tab.id}
              onClick={() => setActive(tab)}
              className={cn(
                'hover:bg-surface-secondary rounded-lg px-3 py-1.5 text-sm whitespace-nowrap',
                active.id === tab.id && 'bg-surface-secondary',
              )}
            >
              {isZh ? tab.zh : tab.en}
            </button>
          ))}
        </nav>
        {startupConfig?.langfuseConnectionAccess === true && (
          <button
            type="button"
            className="hover:bg-surface-secondary rounded-lg px-3 py-1.5 text-sm"
            onClick={() => openSettings({ tab: SettingsTabValues.LANGFUSE })}
          >
            Langfuse
          </button>
        )}
        {isAssistantEnabled && (
          <button
            type="button"
            aria-expanded={isAssistantOpen}
            data-testid="eval-assistant-toggle"
            className="hover:bg-surface-secondary rounded-lg px-3 py-1.5 text-sm whitespace-nowrap"
            onClick={() => setIsAssistantOpen(!isAssistantOpen)}
          >
            {isZh ? '评测助手' : 'Evaluation assistant'}
          </button>
        )}
      </header>
      <div className="relative flex min-h-0 flex-1">
        <main className="min-w-0 flex-1 overflow-auto">
          <active.Component />
        </main>
        {isAssistantEnabled && isAssistantOpen && <EvalAssistant isZh={isZh} />}
      </div>
    </div>
  );
}
