import { useId, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import { Link, Navigate, useLocation, useNavigate, useOutletContext } from 'react-router-dom';
import {
  apiBaseUrl,
  CREDENTIAL_RETIREMENT_INCOMPLETE_CODE,
  request,
} from 'librechat-data-provider';
import type { TLoginLayoutContext } from '~/common';
import { useLocalize } from '~/hooks';

type RecoveryGrant = { email: string; grant: string; expiresAt: number };

/** Sets a new password using the short-lived credential issued by the identity screen. */
export default function RecoveryNewPassword() {
  const localize = useLocalize();
  const navigate = useNavigate();
  const { state } = useLocation();
  const { startupConfig, setHeaderText } = useOutletContext<TLoginLayoutContext>();
  const grant = state as RecoveryGrant | null;
  const passwordId = useId();
  const confirmId = useId();
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [error, setError] = useState<'mismatch' | 'invalid' | 'expired' | 'retry'>();
  const [outcome, setOutcome] = useState<'success' | 'partial'>();
  const minLength = Math.max(8, startupConfig?.minPasswordLength ?? 8);

  const reset = useMutation(
    () =>
      request.post(`${apiBaseUrl()}/api/auth/recovery/reset`, {
        email: grant?.email,
        grant: grant?.grant,
        password,
      }),
    {
      onSuccess: () => complete('success'),
      onError: (failure) => {
        const response = isAxiosError<{ code?: string }>(failure) ? failure.response : undefined;
        if (response?.data?.code === CREDENTIAL_RETIREMENT_INCOMPLETE_CODE) {
          complete('partial');
        } else if (response?.data?.code === 'RECOVERY_PASSWORD_INVALID') {
          setError('invalid');
        } else if (response?.status === 400) {
          setError('expired');
        } else {
          setError('retry');
        }
      },
    },
  );

  function complete(result: 'success' | 'partial') {
    setOutcome(result);
    setPassword('');
    setConfirmation('');
    setHeaderText('com_auth_reset_password_success');
    navigate('/forgot-password/new-password', { replace: true, state: null });
  }

  const linkClass =
    'text-sm font-medium text-white underline underline-offset-4 hover:text-white/75';
  if (outcome) {
    return (
      <div className="mt-4 space-y-3 text-sm text-white/80" role="status">
        <p>
          {localize(
            outcome === 'partial'
              ? 'com_auth_reset_password_incomplete'
              : 'com_auth_login_with_new_password',
          )}
        </p>
        <Link to="/login" className={linkClass}>
          {localize('com_auth_back_to_login')}
        </Link>
      </div>
    );
  }
  if (
    typeof grant?.email !== 'string' ||
    typeof grant.grant !== 'string' ||
    typeof grant.expiresAt !== 'number'
  ) {
    return <Navigate to="/forgot-password" replace />;
  }
  if (error === 'expired' || (!reset.isLoading && grant.expiresAt <= Date.now())) {
    return (
      <div className="mt-4 space-y-3 text-sm text-white/80" role="alert">
        <p>{localize('com_auth_recovery_verification_expired')}</p>
        <Link to="/forgot-password" replace className={linkClass}>
          {localize('com_auth_recovery_verify_again')}
        </Link>
      </div>
    );
  }

  const errorMessage = {
    mismatch: 'com_auth_password_not_match',
    invalid: 'com_auth_recovery_invalid_password',
    retry: 'com_auth_recovery_retry_password',
  } as const;
  // Reuse the Vector sign-in form styles defined in VectorAuthPage.css.
  // eslint-disable-next-line shadcn/no-unknown-classes
  const fieldClass = 'halo-input w-full rounded-lg px-3 py-2.5 text-sm text-white';
  const submitClass =
    // eslint-disable-next-line shadcn/no-unknown-classes
    'shimmer-button w-full rounded-lg px-4 py-2.5 text-sm font-semibold text-white';
  return (
    <form
      className="mt-4 space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        if (grant.expiresAt <= Date.now()) {
          setError('expired');
          return;
        }
        if (password !== confirmation) {
          setError('mismatch');
          return;
        }
        setError(undefined);
        reset.mutate();
      }}
    >
      <p className="text-sm text-white/80">{localize('com_auth_recovery_verified')}</p>
      <fieldset disabled={reset.isLoading} className="space-y-3">
        <label htmlFor={passwordId} className="block space-y-1 text-sm text-white/80">
          <span>{localize('com_auth_recovery_new_password')}</span>
          <input
            id={passwordId}
            className={fieldClass}
            type="password"
            autoComplete="new-password"
            minLength={minLength}
            maxLength={128}
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        <label htmlFor={confirmId} className="block space-y-1 text-sm text-white/80">
          <span>{localize('com_auth_password_confirm')}</span>
          <input
            id={confirmId}
            className={fieldClass}
            type="password"
            autoComplete="new-password"
            minLength={minLength}
            maxLength={128}
            required
            value={confirmation}
            onChange={(event) => setConfirmation(event.target.value)}
          />
        </label>
      </fieldset>
      {error && (
        <p className="text-text-destructive text-sm" role="alert">
          {localize(errorMessage[error])}
        </p>
      )}
      <button className={submitClass} type="submit" disabled={reset.isLoading}>
        {localize(
          reset.isLoading ? 'com_auth_recovery_saving_password' : 'com_auth_reset_password',
        )}
      </button>
      <Link to="/forgot-password" replace className={linkClass}>
        {localize('com_auth_recovery_verify_again')}
      </Link>
    </form>
  );
}
