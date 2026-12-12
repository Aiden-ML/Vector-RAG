import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Label,
  OGDialog,
  OGDialogTemplate,
  OGDialogTrigger,
  SecretInput,
  Spinner,
  useToastContext,
} from '@librechat/client';
import { request } from 'librechat-data-provider';
import { useAuthContext } from '~/hooks';
import { getVectorJwtToken, vectorApi } from '~/services/vectorApi';

const MIN_PASSWORD_LEN = 8;

/**
 * Password update action in Account -> Profile.
 */
export default function ChangePassword() {
  const { i18n } = useTranslation();
  const isZh = (i18n.resolvedLanguage || i18n.language || 'zh').toLowerCase().startsWith('zh');
  const { user } = useAuthContext();
  const { showToast } = useToastContext();

  const [open, setOpen] = useState(false);
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [nodeUpdated, setNodeUpdated] = useState(false);

  const tooShort = newPassword.length > 0 && newPassword.length < MIN_PASSWORD_LEN;
  const mismatch = confirmPassword.length > 0 && confirmPassword !== newPassword;
  const canSave =
    Boolean(user) &&
    currentPassword.length > 0 &&
    newPassword.length >= MIN_PASSWORD_LEN &&
    confirmPassword === newPassword &&
    !saving;

  const resetForm = () => {
    setCurrentPassword('');
    setNewPassword('');
    setConfirmPassword('');
    setErrorMsg('');
    setNodeUpdated(false);
  };

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSave) return;
    setSaving(true);
    setErrorMsg('');
    try {
      if (!nodeUpdated) {
        await request.post('/api/user/password', {
          currentPassword,
          newPassword,
        });
        setNodeUpdated(true);
      }
      if (getVectorJwtToken()) {
        try {
          await vectorApi.authChangePassword({
            current_password: currentPassword,
            new_password: newPassword,
          });
        } catch (vecErr) {
          const vecMsg = vecErr instanceof Error ? vecErr.message : String(vecErr);
          throw new Error(
            isZh
              ? `主账号密码已更新，但 Vector API 密码同步失败（${vecMsg}）。请确认 Vector 后端可用后再次点击确认以完成同步。`
              : `Account password updated, but Vector API sync failed (${vecMsg}). Please retry once Vector API is available.`,
          );
        }
      }
      resetForm();
      setOpen(false);
      showToast({
        message: isZh ? '登录密码已更新' : 'Password updated successfully',
        status: 'success',
      });
    } catch (err) {
      const msg =
        err instanceof Error
          ? err.message
          : isZh
            ? '修改密码失败'
            : 'Failed to change password';
      setErrorMsg(msg);
      showToast({ message: msg, status: 'error' });
    } finally {
      setSaving(false);
    }
  };

  return (
    <OGDialog
      open={open}
      onOpenChange={(next) => {
        if (saving) return;
        if (!next) {
          resetForm();
        }
        setOpen(next);
      }}
    >
      <div
        className="flex items-center justify-between gap-4"
        data-testid="account-change-password-row"
      >
        <div className="min-w-0">
          <span>{isZh ? '登录密码' : 'Password'}</span>
          <p className="text-text-secondary truncate text-xs">
            {isZh ? '用于账号密码登录验证' : 'Used to sign in to your account'}
          </p>
        </div>
        <OGDialogTrigger asChild>
          <Button
            variant="outline"
            data-testid="account-change-password-trigger"
            aria-label={isZh ? '更改密码' : 'Change password'}
            disabled={!user}
          >
            {isZh ? '更改密码' : 'Change Password'}
          </Button>
        </OGDialogTrigger>
      </div>

      <OGDialogTemplate
        title={isZh ? '更改登录密码' : 'Change Password'}
        className="max-w-md"
        cancelDisabled={saving}
        main={
          <form id="account-change-password-form" className="space-y-4" onSubmit={handleSubmit}>
            <div className="space-y-1.5">
              <Label htmlFor="account-current-password">
                {isZh ? '当前密码' : 'Current Password'}
              </Label>
              <SecretInput
                id="account-current-password"
                autoComplete="current-password"
                value={currentPassword}
                disabled={saving}
                onChange={(e) => {
                  setCurrentPassword(e.target.value);
                  setErrorMsg('');
                }}
                placeholder={isZh ? '请输入当前密码' : 'Enter current password'}
                required
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="account-new-password">{isZh ? '新密码' : 'New Password'}</Label>
              <SecretInput
                id="account-new-password"
                autoComplete="new-password"
                value={newPassword}
                disabled={saving}
                onChange={(e) => {
                  setNewPassword(e.target.value);
                  setErrorMsg('');
                }}
                placeholder={
                  isZh ? `请输入至少 ${MIN_PASSWORD_LEN} 位新密码` : `At least ${MIN_PASSWORD_LEN} characters`
                }
                aria-invalid={tooShort}
                required
              />
              {tooShort && (
                <p className="text-text-destructive text-xs" role="alert">
                  {isZh
                    ? `新密码长度不能少于 ${MIN_PASSWORD_LEN} 位`
                    : `Password must be at least ${MIN_PASSWORD_LEN} characters.`}
                </p>
              )}
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="account-confirm-password">
                {isZh ? '确认新密码' : 'Confirm New Password'}
              </Label>
              <SecretInput
                id="account-confirm-password"
                autoComplete="new-password"
                value={confirmPassword}
                disabled={saving}
                onChange={(e) => {
                  setConfirmPassword(e.target.value);
                  setErrorMsg('');
                }}
                placeholder={isZh ? '请再次输入新密码' : 'Re-enter new password'}
                aria-invalid={mismatch}
                required
              />
              {mismatch && (
                <p className="text-text-destructive text-xs" role="alert">
                  {isZh ? '两次输入的新密码不一致' : 'Passwords do not match.'}
                </p>
              )}
            </div>

            {errorMsg && (
              <p className="text-text-destructive text-xs" role="alert">
                {errorMsg}
              </p>
            )}
          </form>
        }
        selection={
          <Button
            type="submit"
            form="account-change-password-form"
            variant="submit"
            data-testid="account-change-password-save"
            disabled={!canSave}
          >
            {saving && <Spinner className="size-4" aria-hidden="true" />}
            {isZh ? '确认修改' : 'Update Password'}
          </Button>
        }
      />
    </OGDialog>
  );
}
