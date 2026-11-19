import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { QueryKeys } from 'librechat-data-provider';
import {
  Button,
  Input,
  Label,
  OGDialog,
  OGDialogTemplate,
  OGDialogTrigger,
  Spinner,
  useToastContext,
} from '@librechat/client';
import type { TUser } from 'librechat-data-provider';
import { useGetUserQuery } from '~/data-provider';
import { useAuthContext } from '~/hooks';

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/**
 * Displays the user's bound email in Account -> Profile and lets them update it
 * directly without triggering an email verification flow.
 */
export default function BoundEmail() {
  const { i18n } = useTranslation();
  const isZh = (i18n.resolvedLanguage || i18n.language || 'zh').toLowerCase().startsWith('zh');
  const client = useQueryClient();
  const { showToast } = useToastContext();
  const { user: authUser } = useAuthContext();
  const { data: queryUser } = useGetUserQuery();
  const user = queryUser ?? authUser;

  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState('');
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');

  const currentEmail = user?.email?.trim() ?? '';
  const trimmedDraft = draft.trim();
  const isValidEmail = EMAIL_RE.test(trimmedDraft);
  const canSave =
    Boolean(user) &&
    isValidEmail &&
    trimmedDraft.toLowerCase() !== currentEmail.toLowerCase() &&
    !saving;

  const handleSave = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSave) return;
    setSaving(true);
    setErrorMsg('');
    try {
      const res = await fetch('/api/user/email', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ email: trimmedDraft }),
      });
      if (!res.ok) {
        const errData = (await res.json().catch(() => ({}))) as { message?: string };
        throw new Error(errData.message || (isZh ? '更新邮箱失败' : 'Failed to update email'));
      }
      await client.cancelQueries([QueryKeys.user]);
      client.setQueryData<TUser>([QueryKeys.user], (current) =>
        current ? { ...current, email: trimmedDraft } : current,
      );
      void client.invalidateQueries([QueryKeys.user]);
      setOpen(false);
      showToast({
        message: isZh ? '绑定邮箱已更新' : 'Bound email updated',
        status: 'success',
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : isZh ? '更新邮箱失败' : 'Failed to update email';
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
        if (next) {
          setDraft(currentEmail);
          setErrorMsg('');
        }
        setOpen(next);
      }}
    >
      <div className="flex items-center justify-between gap-4" data-testid="account-bound-email-row">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span>{isZh ? '绑定邮箱' : 'Bound Email'}</span>
            {currentEmail && (
              <span className="border-border-light bg-surface-tertiary text-text-secondary rounded-full border px-1.5 py-0.5 text-[10px] leading-none font-medium">
                {isZh ? '已绑定' : 'Bound'}
              </span>
            )}
          </div>
          <p
            data-testid="account-bound-email-value"
            className="text-text-secondary truncate text-xs"
          >
            {currentEmail || (isZh ? '暂未绑定邮箱' : 'No email bound')}
          </p>
        </div>
        <OGDialogTrigger asChild>
          <Button
            variant="outline"
            data-testid="account-bound-email-trigger"
            aria-label={isZh ? '修改绑定邮箱' : 'Edit bound email'}
            disabled={!user}
          >
            {currentEmail ? (isZh ? '修改' : 'Edit') : isZh ? '绑定' : 'Bind'}
          </Button>
        </OGDialogTrigger>
      </div>

      <OGDialogTemplate
        title={isZh ? '修改绑定邮箱' : 'Update Bound Email'}
        className="max-w-md"
        cancelDisabled={saving}
        main={
          <form id="account-bound-email-form" className="space-y-3" onSubmit={handleSave}>
            <div className="space-y-1.5">
              <Label htmlFor="account-bound-email-input">
                {isZh ? '邮箱地址' : 'Email Address'}
              </Label>
              <Input
                id="account-bound-email-input"
                type="email"
                autoComplete="email"
                placeholder="name@example.com"
                value={draft}
                disabled={saving}
                onChange={(event) => {
                  setDraft(event.target.value);
                  setErrorMsg('');
                }}
                aria-invalid={trimmedDraft.length > 0 && !isValidEmail}
              />
            </div>
            {trimmedDraft.length > 0 && !isValidEmail && (
              <p className="text-text-destructive text-xs" role="alert">
                {isZh ? '请输入有效的邮箱地址格式' : 'Please enter a valid email address.'}
              </p>
            )}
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
            form="account-bound-email-form"
            variant="submit"
            data-testid="account-bound-email-save"
            disabled={!canSave}
          >
            {saving && <Spinner className="size-4" aria-hidden="true" />}
            {isZh ? '保存' : 'Save'}
          </Button>
        }
      />
    </OGDialog>
  );
}
