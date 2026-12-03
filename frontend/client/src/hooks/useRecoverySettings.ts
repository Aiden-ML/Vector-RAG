import { useQuery } from '@tanstack/react-query';
import { apiBaseUrl, request } from 'librechat-data-provider';
import { useAuthContext } from './AuthContext';

export const recoverySettingsEndpoint = () => `${apiBaseUrl()}/api/auth/recovery/settings`;

type RecoverySettings = {
  eligible: boolean;
  authenticatorEnabled: boolean;
  questionIds: string[];
};

/** Reports the enrolled recovery methods for the signed-in local account. */
export default function useRecoverySettings() {
  const { user, isAuthenticated } = useAuthContext();
  return useQuery(
    ['accountRecovery', user?.id, user?.twoFactorEnabled],
    () => request.get<RecoverySettings>(recoverySettingsEndpoint()),
    { enabled: isAuthenticated && user?.provider === 'local', retry: false },
  );
}
