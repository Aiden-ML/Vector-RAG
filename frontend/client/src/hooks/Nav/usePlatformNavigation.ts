import { useCallback } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';

/** Matches the full-page destinations in the sidebar rail, including their subpages. */
export function isPlatformPage(pathname: string): boolean {
  return /^\/(automations|assets|evals)(\/|$)/.test(pathname);
}

/** A visit across rail destinations occupies one history entry so Back restores the source page. */
export default function usePlatformNavigation() {
  const { pathname, state } = useLocation();
  const navigate = useNavigate();
  const isPlatformRoute = isPlatformPage(pathname);
  const canGoBack = isPlatformRoute && state?.fromSidebarRail === true;

  const leavePlatform = useCallback(() => {
    if (canGoBack) {
      navigate(-1);
    } else {
      navigate('/chat', { replace: true });
    }
  }, [canGoBack, navigate]);

  const openPlatform = useCallback(
    (target: string) => {
      if (pathname === target || pathname.startsWith(`${target}/`)) {
        leavePlatform();
        return;
      }
      navigate(target, {
        replace: isPlatformRoute,
        state: { fromSidebarRail: !isPlatformRoute || canGoBack },
      });
    },
    [canGoBack, isPlatformRoute, leavePlatform, navigate, pathname],
  );

  return { isPlatformRoute, openPlatform, leavePlatform };
}
