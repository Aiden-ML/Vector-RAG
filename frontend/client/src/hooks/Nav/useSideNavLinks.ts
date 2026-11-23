import { useMemo } from 'react';
import { MCPIcon } from '@librechat/client';
import { Activity, ArrowRightToLine, Bot, Database, ScrollText } from 'lucide-react';
import type { EModelEndpoint, TEndpointsConfig, TInterfaceConfig } from 'librechat-data-provider';
import type { NavLink } from '~/common';
import { lazyWithRecovery } from '~/lib/assets/lazy';
import usePlatformNavigation from './usePlatformNavigation';

const AgentPanelSwitch = lazyWithRecovery(
  () => import('~/components/SidePanel/Agents/AgentPanelSwitch'),
);
const MCPBuilderPanel = lazyWithRecovery(
  () => import('~/components/SidePanel/MCPBuilder/MCPBuilderPanel'),
);
const SkillsSidePanel = lazyWithRecovery(
  () => import('~/components/Skills/sidebar/SkillsSidePanel'),
);

export default function useSideNavLinks({
  hidePanel,
  includeHidePanel = true,
}: {
  hidePanel?: () => void;
  keyProvided: boolean;
  endpoint?: EModelEndpoint | null;
  endpointType?: EModelEndpoint | null;
  interfaceConfig: Partial<TInterfaceConfig>;
  endpointsConfig: TEndpointsConfig;
  includeHidePanel?: boolean;
  workspace?: boolean;
}) {
  const { openPlatform } = usePlatformNavigation();

  const Links = useMemo(() => {
    const links: NavLink[] = [
      {
        title: 'com_sidepanel_agent_builder',
        label: '',
        icon: Bot,
        id: 'agents',
        Component: AgentPanelSwitch,
      },
      {
        title: 'com_ui_mcp_servers',
        label: '',
        icon: MCPIcon,
        id: 'mcp-builder',
        Component: MCPBuilderPanel,
      },
      {
        title: 'com_ui_skills',
        label: '',
        icon: ScrollText,
        id: 'skills',
        Component: SkillsSidePanel,
      },
      {
        title: 'com_nav_data_assets',
        label: '',
        icon: Database,
        id: 'data-assets',
        navigates: true,
        onClick: () => openPlatform('/assets'),
      },
      {
        title: 'com_nav_eval_dashboard',
        label: '',
        icon: Activity,
        id: 'eval-dashboard',
        navigates: true,
        onClick: () => openPlatform('/evals'),
      },
    ];

    if (includeHidePanel && hidePanel) {
      links.push({
        title: 'com_sidepanel_hide_panel',
        label: '',
        icon: ArrowRightToLine,
        onClick: hidePanel,
        id: 'hide-panel',
      });
    }

    return links;
  }, [openPlatform, includeHidePanel, hidePanel]);

  return Links;
}
