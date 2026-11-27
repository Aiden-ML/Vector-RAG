import { useState } from 'react';
import { useSetAtom } from 'jotai';
import { useTranslation } from 'react-i18next';
import { SettingsTabValues } from 'librechat-data-provider';
import { openSettingsAtom } from '~/components/Nav/Settings';
import useRecoverySettings from '~/hooks/useRecoverySettings';

/** Offers recovery setup on chat pages when the local account has no recovery method. */
export default function RecoverySetupPrompt({ isVisible }: { isVisible: boolean }) {
  const { i18n } = useTranslation();
  const isZh = i18n.language.startsWith('zh');
  const { data } = useRecoverySettings();
  const openSettings = useSetAtom(openSettingsAtom);
  const [isDismissed, setIsDismissed] = useState(false);
  if (
    !isVisible ||
    isDismissed ||
    !data?.eligible ||
    data.authenticatorEnabled ||
    data.questionIds.length === 3
  ) {
    return null;
  }
  return (
    <aside
      className="bg-surface-primary border-border-medium fixed inset-x-3 top-3 z-30 mx-auto flex max-w-xl flex-wrap items-center gap-3 rounded-lg border px-4 py-3 shadow-lg sm:inset-x-10"
      aria-label={isZh ? '账号恢复设置提醒' : 'Account recovery setup reminder'}
    >
      <p className="text-text-primary flex-1 text-sm">
        {isZh
          ? '设置身份验证器或三道密保题，以便之后找回密码。'
          : 'Set up an authenticator or three recovery questions to reset your password later.'}
      </p>
      <button
        type="button"
        className="text-accent-primary text-sm font-medium"
        onClick={() => {
          openSettings({ tab: SettingsTabValues.ACCOUNT, section: 'security' });
          setIsDismissed(true);
        }}
      >
        {isZh ? '去设置' : 'Set up'}
      </button>
      <button
        type="button"
        className="text-text-secondary text-sm"
        onClick={() => setIsDismissed(true)}
      >
        {isZh ? '稍后' : 'Later'}
      </button>
    </aside>
  );
}
