import { useAtomValue } from 'jotai';
import { Workflow } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';
import { Button, TooltipAnchor } from '@librechat/client';
import { Permissions, PermissionTypes, getConfigDefaults } from 'librechat-data-provider';
import { schedulesEnabled } from '~/components/SidePanel/Schedules/enabled';
import { leaveGuardAtom } from '~/components/Workspace/Page/guard';
import SidebarIcon from '~/components/UnifiedSidebar/icons/Icon';
import { useGetStartupConfig } from '~/data-provider';
import { useHasAccess, useLocalize } from '~/hooks';
import usePlatformNavigation from '~/hooks/Nav/usePlatformNavigation';
import { cn } from '~/utils';

const defaultInterface = getConfigDefaults().interface;

interface AutomationsNavButtonProps {
  side?: 'right' | 'bottom';
  onNavigate?: () => void;
  layout?: 'icon' | 'row' | 'labels';
}

/** Automations entry placed in the primary sidebar slot. */
export default function AutomationsNavButton({
  side = 'right',
  onNavigate,
  layout = 'icon',
}: AutomationsNavButtonProps) {
  const localize = useLocalize();
  const location = useLocation();
  const { openPlatform } = usePlatformNavigation();
  const guard = useAtomValue(leaveGuardAtom);
  const { data: startupConfig } = useGetStartupConfig();
  const interfaceConfig = startupConfig?.interface ?? defaultInterface;
  const eventsEnabled = startupConfig?.agentEventsEnabled === true;

  const hasAccessToSchedules = useHasAccess({
    permissionType: PermissionTypes.SCHEDULES,
    permission: Permissions.USE,
  });
  const hasAccessToEvents = useHasAccess({
    permissionType: PermissionTypes.AGENT_EVENTS,
    permission: Permissions.USE,
  });

  const canShow =
    (hasAccessToSchedules && schedulesEnabled(interfaceConfig.schedules)) ||
    (hasAccessToEvents && eventsEnabled);

  if (!canShow) {
    return null;
  }

  const isRow = layout !== 'icon';
  const isActive = location.pathname.startsWith('/automations');

  const button = (
    <Button
      asChild
      variant="nav"
      size={layout === 'labels' ? 'nav-row' : layout}
      className={cn('shrink-0', isRow ? 'w-full justify-start' : 'h-9 w-9')}
    >
      <Link
        to="/automations"
        data-testid="nav-automations-button"
        aria-pressed={isActive}
        aria-label={isRow ? undefined : localize('com_ui_automations')}
        onClick={(event) => {
          if (
            event.button !== 0 ||
            event.ctrlKey ||
            event.metaKey ||
            event.shiftKey ||
            event.altKey
          ) {
            return;
          }
          event.preventDefault();
          const open = () => {
            openPlatform('/automations');
            onNavigate?.();
          };
          if (guard) {
            guard(open);
          } else {
            open();
          }
        }}
      >
        <SidebarIcon icon={Workflow} className="h-5 w-5 shrink-0" />
        {layout === 'row' ? (
          <span className="text-text-primary min-w-0 truncate text-sm font-medium">
            {localize('com_ui_automations')}
          </span>
        ) : (
          <span data-sidebar-navigation-label="" aria-hidden={layout === 'icon'}>
            {localize('com_ui_automations')}
          </span>
        )}
      </Link>
    </Button>
  );

  if (layout === 'row') {
    return button;
  }

  return <TooltipAnchor side={side} description={localize('com_ui_automations')} render={button} />;
}
