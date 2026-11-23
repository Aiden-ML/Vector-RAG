import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useNavigate, useOutletContext } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import { apiBaseUrl, request } from 'librechat-data-provider';
import type { TLoginLayoutContext } from '~/common';
import { useLocalize } from '~/hooks';
import RecoveryQuestionFields, { emptyRecoveryAnswers } from './RecoveryQuestionFields';
import RequestPasswordReset from './RequestPasswordReset';

type Method = 'authenticator' | 'questions' | 'email';

// eslint-disable-next-line shadcn/no-unknown-classes -- Reuses VectorAuthPage.css from the Vector auth shell.
const fieldClass = 'halo-input w-full rounded-lg px-3 py-2.5 text-sm text-white';
// eslint-disable-next-line shadcn/no-unknown-classes -- Reuses the Vector sign-in button animation.
const submitClass = 'shimmer-button w-full rounded-lg px-4 py-2.5 text-sm font-semibold text-white';
const linkClass =
  'text-sm font-medium text-white underline underline-offset-4 transition-colors hover:text-white/75';

/** Offers offline password recovery and keeps email recovery available when the server enables it. */
export default function ForgotPassword() {
  const { i18n } = useTranslation();
  const isZh = i18n.language.startsWith('zh');
  const localize = useLocalize();
  const { state } = useLocation();
  const navigate = useNavigate();
  const { startupConfig, setHeaderText } = useOutletContext<TLoginLayoutContext>();
  const [method, setMethod] = useState<Method>('authenticator');
  const [email, setEmail] = useState(typeof state?.email === 'string' ? state.email : '');
  const [otp, setOtp] = useState('');
  const [answers, setAnswers] = useState(() => emptyRecoveryAnswers(2));
  const [error, setError] = useState('');
  const emailEnabled = startupConfig?.emailEnabled && startupConfig.passwordResetEnabled;
  const methodHints = isZh
    ? {
        authenticator: '输入此前绑定的身份验证器生成的六位验证码。',
        questions: '从之前设置的三道题里选两道，填写对应答案。',
      }
    : {
        authenticator: 'Enter the six-digit code from your enrolled authenticator app.',
        questions: 'Choose two of the three questions you set up and enter their answers.',
      };
  const verifyLabel = isZh ? '验证并继续' : 'Verify and continue';
  const pendingLabel = isZh ? '正在验证…' : 'Verifying…';

  const verify = useMutation(
    () =>
      request.post(`${apiBaseUrl()}/api/auth/recovery/verify`, {
        email,
        method,
        ...(method === 'authenticator' ? { otp } : { answers }),
      }),
    {
      onSuccess: ({ grant, expiresAt }: { grant: string; expiresAt: number }) => {
        navigate('/forgot-password/new-password', {
          replace: true,
          state: { email, grant, expiresAt },
        });
      },
      onError: (failure) => {
        if (isAxiosError(failure) && failure.response?.status === 429) {
          setError(isZh ? '尝试次数过多，请稍后重试。' : 'Too many attempts. Try again later.');
          return;
        }
        setError(
          isZh
            ? '验证未通过。请检查邮箱和验证信息，或使用另一种已设置的恢复方式。'
            : 'Verification failed. Check your email and verification details, or try another enrolled method.',
        );
      },
    },
  );

  return (
    <div className="mt-4 space-y-4">
      <label className="block space-y-1 text-sm text-white/80">
        <span>{isZh ? '验证方式' : 'Recovery method'}</span>
        <select
          className={fieldClass}
          value={method}
          disabled={verify.isLoading}
          onChange={(event) => {
            setMethod(event.target.value as Method);
            setHeaderText('com_auth_recovery_verify_identity');
            setOtp('');
            setAnswers(emptyRecoveryAnswers(2));
            setError('');
          }}
        >
          <option value="authenticator">{isZh ? '身份验证器' : 'Authenticator app'}</option>
          <option value="questions">{isZh ? '密保问题' : 'Recovery questions'}</option>
          {emailEnabled && <option value="email">{isZh ? '恢复邮箱' : 'Recovery email'}</option>}
        </select>
      </label>
      {method === 'email' ? (
        <RequestPasswordReset />
      ) : (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            setError('');
            verify.mutate();
          }}
        >
          <p className="text-sm leading-relaxed text-white/65">{methodHints[method]}</p>
          <fieldset className="space-y-3" disabled={verify.isLoading}>
            <label className="block space-y-1 text-sm text-white/80">
              <span>{localize('com_auth_email_address')}</span>
              <input
                type="email"
                autoComplete="email"
                maxLength={254}
                required
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                className={fieldClass}
              />
            </label>
            {method === 'authenticator' ? (
              <label className="block space-y-1 text-sm text-white/80">
                <span>{isZh ? '六位验证码' : 'Six-digit code'}</span>
                <input
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  pattern="[0-9]{6}"
                  required
                  maxLength={6}
                  value={otp}
                  onChange={(event) => setOtp(event.target.value)}
                  className={fieldClass}
                />
              </label>
            ) : (
              <RecoveryQuestionFields
                answers={answers}
                onChange={setAnswers}
                fieldClass={fieldClass}
              />
            )}
          </fieldset>
          {error && (
            <p role="alert" className="text-text-destructive text-sm">
              {error}
            </p>
          )}
          <button type="submit" disabled={verify.isLoading} className={submitClass}>
            {verify.isLoading ? pendingLabel : verifyLabel}
          </button>
          <Link to="/login" className={linkClass}>
            {localize('com_auth_back_to_login')}
          </Link>
        </form>
      )}
    </div>
  );
}
