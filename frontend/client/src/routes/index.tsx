import { createBrowserRouter, matchRoutes, Navigate, Outlet, useLocation, useParams } from 'react-router-dom';
import {
  Login,
  VerifyEmail,
  Registration,
  ResetPassword,
  TwoFactorScreen,
  TwoFactorSetupScreen,
} from '~/components/Auth';
import ForgotPassword from '~/components/Auth/ForgotPassword';
import RecoveryNewPassword from '~/components/Auth/RecoveryNewPassword';
import VectorAuthPage from '~/components/Auth/VectorAuthPage';
import { OAuthSuccess, OAuthError } from '~/components/OAuth';
import { AuthContextProvider } from '~/hooks/AuthContext';
import { importWithRecovery } from '~/lib/assets/lazy';
import RouteErrorBoundary from './RouteErrorBoundary';
import { stage } from '~/components/Events/pending';
import ChannelLinkRoute from './ChannelLinkRoute';
import StartupLayout from './Layouts/Startup';
import { codeSetupRoute } from './CodeSetup';
import LoginLayout from './Layouts/Login';
import dashboardRoutes from './Dashboard';
import WithRum from '~/lib/rum/WithRum';
import ShareEntry from './ShareEntry';
import ChatRoute from './ChatRoute';
import Root from './Root';

const AuthLayout = () => (
  <AuthContextProvider>
    <WithRum>
      <Outlet />
    </WithRum>
  </AuthContextProvider>
);

const loadInlinePromptsView = () =>
  importWithRecovery(() => import('./Prompts')).then((m) => ({
    Component: m.default,
  }));

const loadSkillsView = () =>
  importWithRecovery(() => import('./Skills')).then((m) => ({
    Component: m.default,
  }));

const loadWorkspace = () =>
  importWithRecovery(() => import('~/components/Workspace/Workspace')).then((m) => ({
    Component: m.default,
  }));

const loadInsightsView = () =>
  importWithRecovery(() => import('~/components/Insights')).then((m) => ({
    Component: m.default,
  }));

const loadProjectsView = () =>
  importWithRecovery(() => import('~/components/Projects')).then((m) => ({
    Component: m.ProjectsRoute,
  }));

const loadProjectWorkspace = () =>
  importWithRecovery(() => import('~/components/Projects')).then((m) => ({
    Component: m.ProjectWorkspaceRoute,
  }));

/** These render messages (search results and reviewed conversations) or the agent marketplace,
 *  none of which a fresh chat shows, so they load when first visited; `ShareEntry` does the
 *  same for shared links. */
const loadResponseReview = () =>
  importWithRecovery(() => import('./ResponseReviewRoute')).then((m) => ({
    Component: m.default,
  }));

/** Where a provider returns after an install; nothing of it is needed until someone connects. */
const loadEventsConnect = () =>
  importWithRecovery(() => import('./EventsConnect')).then((m) => ({ Component: m.default }));

/** Everything that runs an agent unattended: schedules and event subscriptions together. */
const loadAutomations = () =>
  importWithRecovery(() => import('./Automations')).then((m) => ({ Component: m.default }));
const loadDataAssets = () =>
  importWithRecovery(() => import('~/components/DataAssets')).then((m) => ({
    Component: m.default,
  }));
const loadVectorAgent = () =>
  importWithRecovery(() => import('~/components/VectorAgent')).then((m) => ({
    Component: m.default,
  }));
const EvalHubPlaceholder = () => null;
const LegacyChatRedirect = () => {
  const { conversationId } = useParams();
  const { search } = useLocation();
  const target =
    conversationId && conversationId !== 'new'
      ? `/chat/${encodeURIComponent(conversationId)}${search}`
      : `/chat${search}`;
  return <Navigate to={target} replace={true} />;
};
const loadEventsRedirect = () =>
  importWithRecovery(() => import('./Automations')).then((m) => ({
    Component: m.EventsRedirect,
  }));

const loadSearch = () =>
  importWithRecovery(() => import('./Search')).then((m) => ({ Component: m.default }));

const loadMarketplace = () =>
  importWithRecovery(() => import('./Marketplace')).then((m) => ({ Component: m.default }));

const baseEl = document.querySelector('base');
const baseHref = baseEl?.getAttribute('href') || '/';

const eventsConnectPath = 'events/connect/:provider?';
if (window.location.search || window.location.hash) {
  const [match] =
    matchRoutes([{ path: eventsConnectPath }], window.location.pathname, baseHref) ?? [];
  if (match != null) {
    stage(match.params.provider);
  }
}

export const router = createBrowserRouter(
  [
    {
      path: 'responses/:responseId/review',
      lazy: loadResponseReview,
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: eventsConnectPath,
      lazy: loadEventsConnect,
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: 'events',
      lazy: loadEventsRedirect,
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: 'channels/link',
      element: <ChannelLinkRoute />,
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: 'share/:shareId',
      element: <ShareEntry />,
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: 'oauth',
      errorElement: <RouteErrorBoundary />,
      children: [
        {
          path: 'success',
          element: <OAuthSuccess />,
        },
        {
          path: 'error',
          element: <OAuthError />,
        },
      ],
    },
    {
      element: <StartupLayout useVectorLayout />,
      errorElement: <RouteErrorBoundary />,
      children: [
        { path: 'forgot-password', element: <ForgotPassword /> },
        { path: 'forgot-password/new-password', element: <RecoveryNewPassword /> },
        { path: 'reset-password', element: <ResetPassword /> },
      ],
    },
    {
      path: 'verify',
      element: <VerifyEmail />,
      errorElement: <RouteErrorBoundary />,
    },
    {
      element: <AuthLayout />,
      errorElement: <RouteErrorBoundary />,
      children: [
        {
          errorElement: <RouteErrorBoundary />,
          children: [
            {
              path: 'auth',
              element: <VectorAuthPage initialMode="login" />,
            },
            {
              path: 'auth/register',
              element: <VectorAuthPage initialMode="register" />,
            },
            {
              path: 'login',
              element: <VectorAuthPage initialMode="login" />,
            },
            {
              path: 'register',
              element: <VectorAuthPage initialMode="register" />,
            },
            {
              path: '/',
              element: <LoginLayout />,
              children: [
                {
                  path: 'login/2fa',
                  element: <TwoFactorScreen />,
                },
                {
                  path: 'login/2fa/setup',
                  element: <TwoFactorSetupScreen />,
                },
              ],
            },
            dashboardRoutes,
            codeSetupRoute,
            {
              path: '/',
              element: <Root />,
              children: [
                {
                  index: true,
                  element: <Navigate to="/chat" replace={true} />,
                },
                {
                  path: 'chat/:conversationId?',
                  element: <ChatRoute />,
                },
                {
                  path: 'c/:conversationId?',
                  element: <LegacyChatRedirect />,
                },
                {
                  path: 'agent',
                  element: <Navigate to="/chat" replace={true} />,
                },
                {
                  path: 'search',
                  lazy: loadSearch,
                },
                {
                  path: 'workspace/:section',
                  lazy: loadWorkspace,
                },
                {
                  path: 'prompts',
                  element: <Navigate to="/chat" replace={true} />,
                },
                {
                  /** Prompts are created from a dialog, so there is no "new" page to land on */
                  path: 'prompts/new',
                  element: <Navigate to="/chat" replace={true} />,
                },
                {
                  path: 'prompts/:promptId',
                  lazy: loadInlinePromptsView,
                },
                {
                  path: 'skills',
                  lazy: loadSkillsView,
                },
                {
                  path: 'insights',
                  lazy: loadInsightsView,
                },
                {
                  path: 'automations',
                  lazy: loadAutomations,
                },
                {
                  path: 'assets',
                  lazy: loadDataAssets,
                },
                {
                  path: 'evals',
                  element: <EvalHubPlaceholder />,
                },
                {
                  path: 'skills/new',
                  lazy: loadSkillsView,
                },
                {
                  path: 'skills/:skillId',
                  lazy: loadSkillsView,
                },
                {
                  path: 'skills/:skillId/edit',
                  lazy: loadSkillsView,
                },
                {
                  path: 'projects',
                  lazy: loadProjectsView,
                },
                {
                  path: 'projects/:projectId',
                  lazy: loadProjectWorkspace,
                },
                {
                  path: 'agents',
                  lazy: loadMarketplace,
                },
                {
                  path: 'agents/:category',
                  lazy: loadMarketplace,
                },
              ],
            },
          ],
        },
      ],
    },
  ],
  { basename: baseHref },
);
