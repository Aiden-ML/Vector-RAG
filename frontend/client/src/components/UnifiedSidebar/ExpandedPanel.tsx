import { memo, useCallback, Suspense } from 'react';
import { useAtomValue } from 'jotai';
import { SquarePen } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Skeleton, Sidebar, Button, TooltipAnchor, pxToRem } from '@librechat/client';
import type { CSSProperties, MouseEvent } from 'react';
import type { NavLink } from '~/common';
import { COLLAPSED_WIDTH, LABELED_WIDTH, TRANSITION_MS, EASING } from './constants';
import { useShortcutAriaKey, useShortcutHint } from '~/hooks/useKeyboardShortcuts';
import { useActivePanel, resolveActivePanel, DEFAULT_PANEL } from '~/Providers';
import AutomationsNavButton from '~/components/Nav/AutomationsNavButton';
import { CLOSE_SIDEBAR_ID } from '~/components/Chat/Menus/OpenSidebar';
import useDirection, { inlineSide } from '~/hooks/Nav/useDirection';
import { leaveGuardAtom } from '~/components/Workspace/Page/guard';
import SidebarIcon from '~/components/UnifiedSidebar/icons/Icon';
import WorkspaceToggle from '~/components/Workspace/Toggle';
import useNewChat from '~/hooks/Conversations/useNewChat';
import { lazyWithRecovery } from '~/lib/assets/lazy';
import Credits from '~/components/Balance/Credits';
import { useLocalize } from '~/hooks';
import { cn } from '~/utils';
import './navigation.css';
import { workspacePanel } from '~/components/Workspace/presentation';

const AccountSettings = lazyWithRecovery(() => import('~/components/Nav/AccountSettings'));
const RAIL_PAGE_LINKS: Record<string, string | undefined> = {
  agent: 'vector-agent',
  assets: 'data-assets',
  evals: 'eval-dashboard',
  insights: 'insights',
};

const NewChatButton = memo(function NewChatButton({
  setActive,
  switchToHistory,
  showLabels,
  workspace,
}: {
  setActive: (id: string) => void;
  switchToHistory: boolean;
  showLabels: boolean;
  workspace: boolean;
}) {
  const localize = useLocalize();
  const navigate = useNavigate();
  const { state } = useLocation();
  const tooltipSide = inlineSide(useDirection(), 'end');
  const tooltipDescription = useShortcutHint('newChat', localize('com_ui_new_chat'));
  const ariaKey = useShortcutAriaKey('newChat');

  const handlePanelSwitch = useCallback(() => {
    if (workspace && switchToHistory) {
      setActive(DEFAULT_PANEL);
    }
  }, [workspace, switchToHistory, setActive]);

  const navigateNewChat = useCallback(
    (search: string) =>
      navigate(`/chat${search}`, {
        replace: state?.hideSidebarForNewChat === true,
        state: { hideSidebarForNewChat: true },
      }),
    [navigate, state],
  );

  const { handleNewChatClick } = useNewChat({
    onNewChat: handlePanelSwitch,
    navigateNewChat: workspace ? undefined : navigateNewChat,
  });
  const guard = useAtomValue(leaveGuardAtom);
  /** A new chat leaves the open editor: with unsaved edits it asks first. A modified click
   *  opens a tab and leaves this page as it is. */
  const onNewChat = (event: MouseEvent<HTMLElement>) => {
    const plain = event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey;
    if (guard && plain) {
      event.preventDefault();
      guard(() => handleNewChatClick(event));
      return;
    }
    handleNewChatClick(event);
  };

  return (
    <TooltipAnchor
      side={tooltipSide}
      description={tooltipDescription}
      render={
        <Button
          asChild
          variant="nav"
          size={showLabels ? 'nav-row' : 'icon'}
          className={showLabels ? 'w-full shrink-0' : 'h-9 w-9 shrink-0'}
        >
          <a
            href="/chat"
            data-testid="new-chat-button"
            aria-label={localize('com_ui_new_chat')}
            aria-keyshortcuts={ariaKey}
            onClick={onNewChat}
          >
            <SidebarIcon icon={SquarePen} className="h-5 w-5 shrink-0" />
            <span data-sidebar-navigation-label="" aria-hidden={!showLabels}>
              {localize('com_ui_new_chat')}
            </span>
          </a>
        </Button>
      }
    />
  );
});

const NavIconButton = memo(function NavIconButton({
  link,
  isActive,
  expanded,
  setActive,
  onExpand,
  onCollapse,
  onNavigate,
  onLeaveInsights,
  showLabels,
}: {
  link: NavLink;
  isActive: boolean;
  expanded: boolean;
  setActive: (id: string) => void;
  onExpand?: () => void;
  onCollapse?: () => void;
  onNavigate?: () => void;
  onLeaveInsights?: () => void;
  showLabels: boolean;
}) {
  const localize = useLocalize();
  const tooltipSide = inlineSide(useDirection(), 'end');
  const hasPlatformIconMotion = link.id === 'data-assets' || link.id === 'eval-dashboard';

  const handleClick = useCallback(
    (e: React.MouseEvent<HTMLButtonElement>) => {
      if (link.onClick) {
        link.onClick(e);
        onNavigate?.();
        return;
      }
      if (isActive && expanded) {
        onCollapse?.();
        return;
      }
      if (!isActive) {
        setActive(link.id);
      }
      if (!expanded) {
        onExpand?.();
      } else {
        onLeaveInsights?.();
      }
    },
    [link, isActive, setActive, expanded, onExpand, onCollapse, onNavigate, onLeaveInsights],
  );

  const button = (
    <Button
      size={showLabels ? 'nav-row' : 'icon'}
      variant="nav"
      aria-label={localize(link.title)}
      aria-pressed={isActive}
      disabled={link.disabled}
      data-testid={`nav-panel-${link.id}`}
      className={showLabels ? 'group w-full shrink-0' : 'group h-9 w-9 max-w-full shrink-0'}
      onClick={handleClick}
    >
      <SidebarIcon
        icon={link.icon}
        className={cn(
          'h-5 w-5 shrink-0',
          hasPlatformIconMotion &&
            'motion-safe:transition-transform motion-safe:group-hover:-translate-y-0.5 motion-safe:group-hover:scale-110 motion-safe:group-focus-visible:-translate-y-0.5 motion-safe:group-focus-visible:scale-110',
        )}
      />
      <span data-sidebar-navigation-label="" aria-hidden={!showLabels}>
        {localize(link.title)}
      </span>
    </Button>
  );
  return <TooltipAnchor description={localize(link.title)} side={tooltipSide} render={button} />;
});

function ExpandedPanel({
  links,
  expanded = true,
  onCollapse,
  onExpand,
  onNavigate,
  onLeaveInsights,
  switchToHistory,
  showLabels = false,
  workspace = false,
}: {
  links: NavLink[];
  expanded?: boolean;
  onCollapse?: () => void;
  onExpand?: () => void;
  onNavigate?: () => void;
  onLeaveInsights?: () => void;
  switchToHistory: boolean;
  showLabels?: boolean;
  workspace?: boolean;
}) {
  const localize = useLocalize();
  const tooltipSide = inlineSide(useDirection(), 'end');
  const location = useLocation();
  const { active, setActive } = useActivePanel();
  const effectiveActive = resolveActivePanel(active, links);
  const activeRouteLink = RAIL_PAGE_LINKS[location.pathname.split('/')[1]];
  const isInsightsRoute = activeRouteLink === 'insights';

  const selectedPanel = workspace ? workspacePanel(location.pathname) : effectiveActive;
  const topPlatformLinks = links.filter(
    (link) => link.id === 'data-assets' || link.id === 'eval-dashboard',
  );
  const panelLinks = links.filter(
    (link) => link.id !== 'data-assets' && link.id !== 'eval-dashboard',
  );
  const toggleLabel = expanded ? 'com_nav_close_sidebar' : 'com_nav_open_sidebar';
  const toggleClick = () => {
    if (expanded) {
      onCollapse?.();
      return;
    }
    if (location.state?.hideSidebarForNewChat && switchToHistory) {
      setActive(DEFAULT_PANEL);
    }
    onExpand?.();
  };
  const toggleSidebarHint = useShortcutHint('toggleSidebar', localize(toggleLabel));
  const toggleSidebarAriaKey = useShortcutAriaKey('toggleSidebar');

  return (
    <div
      data-sidebar-labels={showLabels}
      className="border-border-light bg-surface-sidebar flex h-full shrink-0 flex-col gap-2 border-e px-2 pb-2"
      style={
        {
          width: pxToRem(showLabels ? LABELED_WIDTH : COLLAPSED_WIDTH),
          '--sidebar-navigation-duration': `${TRANSITION_MS}ms`,
          '--sidebar-navigation-easing': EASING,
        } as CSSProperties
      }
    >
      <div className="border-border-light relative -mx-2 flex h-[calc(var(--chrome-bar-h)+1px)] shrink-0 items-center justify-end border-b px-2">
        {workspace ? (
          <WorkspaceToggle />
        ) : (
          <TooltipAnchor
            side={tooltipSide}
            description={toggleSidebarHint}
            render={
              <Button
                id={expanded ? CLOSE_SIDEBAR_ID : undefined}
                data-testid={expanded ? 'close-sidebar-button' : 'open-sidebar-button'}
                size={showLabels ? 'nav-row' : 'icon'}
                variant="nav"
                aria-label={localize(toggleLabel)}
                aria-expanded={expanded}
                aria-keyshortcuts={toggleSidebarAriaKey}
                className={showLabels ? 'w-full shrink-0' : 'h-9 w-9 shrink-0'}
                onClick={toggleClick}
              >
                <SidebarIcon
                  icon={Sidebar}
                  animation={expanded ? 'panel-left-close' : 'panel-left-open'}
                  className="h-5 w-5 shrink-0 rtl:-scale-x-100"
                />
                <span data-sidebar-navigation-label="" aria-hidden={!showLabels}>
                  {localize(toggleLabel)}
                </span>
              </Button>
            }
          />
        )}
      </div>
      <NewChatButton
        setActive={setActive}
        switchToHistory={switchToHistory}
        showLabels={showLabels}
        workspace={workspace}
      />
      <AutomationsNavButton layout={showLabels ? 'labels' : 'icon'} />
      {topPlatformLinks.map((link) => (
        <NavIconButton
          key={link.id}
          link={link}
          isActive={link.id === activeRouteLink}
          expanded={expanded ?? true}
          setActive={setActive}
          onExpand={onExpand}
          onCollapse={onCollapse}
          onNavigate={onNavigate}
          onLeaveInsights={isInsightsRoute ? onLeaveInsights : undefined}
          showLabels={showLabels}
        />
      ))}
      <div className="border-border-inset mx-2 border-b" />
      <div className="flex min-h-0 flex-col gap-1 overflow-x-hidden overflow-y-auto">
        {panelLinks.map((link) => (
          <NavIconButton
            key={link.id}
            link={link}
            isActive={
              link.id === activeRouteLink || ((expanded || workspace) && link.id === selectedPanel)
            }
            expanded={expanded ?? true}
            setActive={setActive}
            onExpand={onExpand}
            onCollapse={onCollapse}
            onNavigate={onNavigate}
            onLeaveInsights={isInsightsRoute ? onLeaveInsights : undefined}
            showLabels={showLabels}
          />
        ))}
      </div>

      <div className="mt-auto flex shrink-0 flex-col gap-2">
        <Credits />
        <Suspense fallback={<Skeleton className="h-9 w-9 rounded-lg" />}>
          <AccountSettings collapsed={!showLabels} />
        </Suspense>
      </div>
    </div>
  );
}

export default memo(ExpandedPanel);
