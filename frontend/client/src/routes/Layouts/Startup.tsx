import { useEffect, useRef, useState } from 'react';
import { Link, Outlet, useNavigate, useLocation } from 'react-router-dom';
import type { TStartupConfig } from 'librechat-data-provider';
import {
  DEFAULT_APP_TITLE,
  setDocumentTitle,
  getPostLoginRedirect,
  isRequiredTwoFactorSetupRoute,
} from '~/utils';
import { TranslationKeys, useLocalize } from '~/hooks';
import { useGetStartupConfig } from '~/data-provider';
import AuthLayout from '~/components/Auth/AuthLayout';
import VectorAuthPage from '~/components/Auth/VectorAuthPage';

const headerMap: Record<string, TranslationKeys> = {
  '/login': 'com_auth_welcome_back',
  '/register': 'com_auth_create_account',
  '/forgot-password': 'com_auth_recovery_verify_identity',
  '/forgot-password/new-password': 'com_auth_recovery_set_new_password',
  '/reset-password': 'com_auth_reset_password',
  '/login/2fa': 'com_auth_verify_your_identity',
  '/login/2fa/setup': 'com_auth_two_factor_setup_required',
};

export default function StartupLayout({
  isAuthenticated,
  useVectorLayout = false,
}: {
  isAuthenticated?: boolean;
  useVectorLayout?: boolean;
}) {
  const [error, setError] = useState<TranslationKeys | null>(null);
  const [headerText, setHeaderText] = useState<TranslationKeys | null>(null);
  const [cached, setCached] = useState<TStartupConfig | null>(null);
  const {
    data,
    isFetching,
    error: startupConfigError,
  } = useGetStartupConfig({
    enabled: isAuthenticated ? cached === null : true,
  });
  /**
   * The screens render the query's own data, so the config and `isFetching` change in the same
   * commit: a copy taken in an effect would commit one render where the fetch has settled but the
   * config is still the previous value. The cached copy only covers the moment authentication flips
   * the query key while this layout is mounted, when the new key has no data of its own and the
   * guard above keeps it from fetching.
   */
  if (data && data !== cached) {
    setCached(data);
  }
  const startupConfig = data ?? cached;
  const localize = useLocalize();
  const navigate = useNavigate();
  const location = useLocation();

  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;

  /**
   * Only an already-authenticated arrival is this layout's to redirect. When authentication
   * completes while an auth route is mounted, the auth context has already consumed the pending
   * destination and navigated there; re-resolving it here would find nothing left and replace that
   * destination with `/c/new`. Mandatory enrollment is the one arrival that stays put: the user
   * holding a setup token is authenticated precisely until they enroll, so sending them on would
   * bounce them straight back out of the screen the server is demanding they complete.
   */
  useEffect(() => {
    if (!isAuthenticated || isRequiredTwoFactorSetupRoute()) {
      return;
    }
    const destination =
      getPostLoginRedirect(new URLSearchParams(window.location.search)) ?? '/c/new';
    navigateRef.current(destination, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- mount-only by design; see comment above
  }, []);

  useEffect(() => {
    setDocumentTitle(startupConfig?.appTitle || DEFAULT_APP_TITLE, true);
  }, [startupConfig?.appTitle]);

  useEffect(() => {
    setError(null);
    setHeaderText(null);
  }, [location.pathname]);

  const contextValue = {
    error,
    setError,
    headerText,
    setHeaderText,
    startupConfigError,
    startupConfig,
    isFetching,
  };
  const header = localize(headerText ?? headerMap[location.pathname]);

  if (useVectorLayout) {
    const hasConfigError = startupConfigError != null;
    return (
      <VectorAuthPage>
        <main aria-busy={isFetching}>
          <h1 className="text-2xl font-bold tracking-tight text-white">{header}</h1>
          {hasConfigError && (
            <div role="alert" className="mt-4 space-y-3 text-sm text-white/80">
              <p>{localize('com_auth_error_login_server')}</p>
              <Link
                to="/login"
                className="text-white underline underline-offset-4 hover:text-white/75"
              >
                {localize('com_auth_back_to_login')}
              </Link>
            </div>
          )}
          {error && (
            <div role="alert" className="text-text-destructive mt-4 space-y-2 text-sm">
              <p>{localize(error)}</p>
              <Link
                to="/forgot-password"
                className="text-white underline underline-offset-4 hover:text-white/75"
              >
                {localize('com_auth_click_here')} {localize('com_auth_to_try_again')}
              </Link>
            </div>
          )}
          {!hasConfigError && <Outlet context={contextValue} />}
        </main>
      </VectorAuthPage>
    );
  }

  return (
    <AuthLayout
      header={header}
      isFetching={isFetching}
      startupConfig={startupConfig}
      startupConfigError={startupConfigError}
      pathname={location.pathname}
      error={error}
    >
      <Outlet context={contextValue} />
    </AuthLayout>
  );
}
