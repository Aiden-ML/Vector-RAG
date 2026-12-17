import { syncDashboardPanels } from './dashboardPanels';
import {
  isPhoenixAssistantEnabled,
  isPhoenixAssistantSettingsChange,
  togglePhoenixNativeAssistant,
} from './phoenixBridge';

describe('Phoenix assistant settings bridge', () => {
  const preferencesKey = 'arize-phoenix-preferences';

  afterEach(() => window.localStorage.removeItem(preferencesKey));

  it('uses the setting persisted by the native assistant', () => {
    expect(isPhoenixAssistantEnabled()).toBe(true);
    window.localStorage.setItem(
      preferencesKey,
      JSON.stringify({ state: { isAssistantAgentEnabled: false } }),
    );
    expect(isPhoenixAssistantEnabled()).toBe(false);
  });

  it('refreshes the dashboard only for assistant preferences sent by its settings frame', () => {
    const origin = window.location.origin;
    const settingsUrl = `${origin}/phoenix/settings/agents`;
    const isChange = (key: string, url: string) =>
      isPhoenixAssistantSettingsChange(new StorageEvent('storage', { key, url }));

    expect(isChange(preferencesKey, settingsUrl)).toBe(true);
    expect(isChange('arize-phoenix-assistant:/phoenix', settingsUrl)).toBe(true);
    expect(isChange(preferencesKey, `${origin}/phoenix/evaluators`)).toBe(false);
    expect(isChange('unrelated-key', settingsUrl)).toBe(false);
  });
});

describe('Vector evaluation dashboard', () => {
  afterEach(() => {
    document.body.replaceChildren();
    window.history.replaceState({}, '', '/');
  });

  it('uses one native action per click, including a floating assistant', () => {
    document.body.innerHTML = '<div class="top-navbar__assistant-control"><button></button></div>';
    const open = jest.fn();
    document.querySelector('button')!.onclick = open;
    togglePhoenixNativeAssistant(document);
    const close = document.createElement('button');
    close.setAttribute('aria-label', '关闭评测助手');
    const onClose = jest.fn();
    close.onclick = onClose;
    document.body.append(close);
    togglePhoenixNativeAssistant(document);
    expect(open).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('collapses only confirmed empty panels and restores them for new data', () => {
    window.history.replaceState({}, '', '/phoenix/dashboards/projects/123?timeRangeKey=7d');
    document.body.innerHTML = `<main><div>
      <div class="deferred-chart-panel"><span role="status">所选时段暂无数据</span></div>
      <div class="deferred-chart-panel"><span role="status" aria-label="loading"></span></div>
    </div></main>`;
    syncDashboardPanels(document);
    expect(document.querySelectorAll('.vector-empty-chart')).toHaveLength(1);
    expect(document.querySelector('.vector-empty-row')).toBeNull();
    document.querySelector('[aria-label="loading"]')!.textContent = 'No data in this time range';
    syncDashboardPanels(document);
    expect(document.querySelector('.vector-empty-row')).not.toBeNull();
    document.querySelectorAll('[role="status"]').forEach((status) => status.remove());
    syncDashboardPanels(document);
    expect(document.querySelector('.vector-empty-row, .vector-empty-chart')).toBeNull();
  });
});
