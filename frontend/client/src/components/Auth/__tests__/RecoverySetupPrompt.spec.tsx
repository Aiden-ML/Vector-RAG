import { render, screen } from '@testing-library/react';
import RecoverySetupPrompt from '~/components/Auth/RecoverySetupPrompt';
import useRecoverySettings from '~/hooks/useRecoverySettings';

jest.mock('react-i18next', () => ({ useTranslation: () => ({ i18n: { language: 'zh-CN' } }) }));
jest.mock('~/components/Nav/Settings', () => ({ openSettingsAtom: Symbol('openSettings') }));
jest.mock('jotai', () => ({ useSetAtom: () => jest.fn() }));
jest.mock('~/hooks/useRecoverySettings', () => ({ __esModule: true, default: jest.fn() }));

const mockUseRecoverySettings = jest.mocked(useRecoverySettings);

function renderReminder(authenticatorEnabled: boolean, questionIds: string[], isVisible = true) {
  mockUseRecoverySettings.mockReturnValue({
    data: { eligible: true, authenticatorEnabled, questionIds },
  } as ReturnType<typeof useRecoverySettings>);
  return render(<RecoverySetupPrompt isVisible={isVisible} />);
}

describe('RecoverySetupPrompt', () => {
  it('offers either method when no recovery method has been set up', () => {
    renderReminder(false, []);
    expect(screen.getByText('设置身份验证器或三道密保题，以便之后找回密码。')).toBeInTheDocument();
  });

  it('hides the reminder for an account with only the authenticator', () => {
    renderReminder(true, []);
    expect(screen.queryByLabelText('账号恢复设置提醒')).not.toBeInTheDocument();
  });

  it('hides the reminder for an account with only recovery questions', () => {
    renderReminder(false, ['1', '2', '3']);
    expect(screen.queryByLabelText('账号恢复设置提醒')).not.toBeInTheDocument();
  });

  it('keeps the reminder off the workspace pages', () => {
    renderReminder(false, [], false);
    expect(screen.queryByLabelText('账号恢复设置提醒')).not.toBeInTheDocument();
  });
});
