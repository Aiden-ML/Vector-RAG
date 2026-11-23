import { isPhoenixAssistantEnabled, isPhoenixAssistantSettingsChange } from './phoenixBridge';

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
