import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { isAxiosError } from 'axios';
import { request } from 'librechat-data-provider';
import { Button, Input } from '@librechat/client';
import RecoveryQuestionFields, {
  emptyRecoveryAnswers,
} from '~/components/Auth/RecoveryQuestionFields';
import useRecoverySettings, { recoverySettingsEndpoint } from '~/hooks/useRecoverySettings';

/** Allows a signed-in user to choose or replace three preset recovery questions. */
export default function RecoveryQuestions() {
  const { i18n } = useTranslation();
  const isZh = i18n.language.startsWith('zh');
  const { data, refetch } = useRecoverySettings();
  const [isEditing, setIsEditing] = useState(false);
  const [answers, setAnswers] = useState(() => emptyRecoveryAnswers(3));
  const [password, setPassword] = useState('');
  const [otp, setOtp] = useState('');
  const [error, setError] = useState('');
  const isConfigured = data?.questionIds.length === 3;
  const fieldClass =
    'border-border-medium bg-surface-primary text-text-primary w-full rounded-md border px-3 py-2 text-sm';

  function closeForm() {
    setIsEditing(false);
    setAnswers(emptyRecoveryAnswers(3));
    setPassword('');
    setOtp('');
    setError('');
  }

  const save = useMutation(
    () => request.put(recoverySettingsEndpoint(), { answers, password, otp }),
    {
      onSuccess: () => {
        closeForm();
        void refetch();
      },
      onError: (failure) => {
        if (isAxiosError(failure) && failure.response?.status === 429) {
          setError(isZh ? '尝试次数过多，请稍后重试。' : 'Too many attempts. Try again later.');
          return;
        }
        setError(
          isZh
            ? '保存失败。请确认当前密码、验证码和三个不同的答案。'
            : 'Could not save. Check your password, verification code, and three distinct answers.',
        );
      },
    },
  );

  if (!data?.eligible) {
    return null;
  }
  const copy = isZh
    ? {
        configured: '已设置三道密保题',
        empty: '尚未设置',
        edit: '更改密保问题',
        setup: '设置密保问题',
      }
    : {
        configured: 'Three recovery questions configured',
        empty: 'Not configured',
        edit: 'Change questions',
        setup: 'Set up questions',
      };

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <div>
          <div className="text-sm font-medium">
            {isZh ? '密码恢复问题' : 'Password recovery questions'}
          </div>
          <div className="text-text-secondary text-sm">
            {isConfigured ? copy.configured : copy.empty}
          </div>
        </div>
        {!isEditing && (
          <Button
            variant="outline"
            onClick={() => {
              setAnswers(
                emptyRecoveryAnswers(3).map((entry, index) => ({
                  ...entry,
                  questionId: data.questionIds[index] ?? '',
                })),
              );
              setIsEditing(true);
            }}
          >
            {isConfigured ? copy.edit : copy.setup}
          </Button>
        )}
      </div>
      {isEditing && (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            setError('');
            save.mutate();
          }}
        >
          <p className="text-text-secondary text-sm">
            {isZh
              ? '从预选题中选三道，填写三个不同的私密答案，每个至少 12 个字符。忘记密码时任选其中两道作答。'
              : 'Choose three preset questions and use a different private answer of at least 12 characters for each. You will need any two to reset your password.'}
          </p>
          <fieldset className="space-y-3" disabled={save.isLoading}>
            <RecoveryQuestionFields
              answers={answers}
              onChange={setAnswers}
              fieldClass={fieldClass}
            />
            <label className="block space-y-1 text-sm">
              <span>{isZh ? '当前密码' : 'Current password'}</span>
              <Input
                type="password"
                autoComplete="current-password"
                maxLength={128}
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </label>
            {data.authenticatorEnabled && (
              <label className="block space-y-1 text-sm">
                <span>{isZh ? '身份验证器验证码' : 'Authenticator code'}</span>
                <Input
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  pattern="[0-9]{6}"
                  maxLength={6}
                  required
                  value={otp}
                  onChange={(event) => setOtp(event.target.value)}
                />
              </label>
            )}
          </fieldset>
          {error && (
            <p role="alert" className="text-text-destructive text-sm">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" disabled={save.isLoading} onClick={closeForm}>
              {isZh ? '取消' : 'Cancel'}
            </Button>
            <Button type="submit" disabled={save.isLoading}>
              {isZh ? '保存' : 'Save'}
            </Button>
          </div>
        </form>
      )}
    </div>
  );
}
