import { useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { Activity, ArrowRightToLine, Blocks, Database, Plug, Sparkles } from 'lucide-react';
import type { EModelEndpoint, TEndpointsConfig, TInterfaceConfig } from 'librechat-data-provider';
import type { NavLink } from '~/common';
import { lazyWithRecovery } from '~/lib/assets/lazy';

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
  const navigate = useNavigate();

  const Links = useMemo(() => {
    const links: NavLink[] = [
      {
        title: 'com_sidepanel_agent_builder',
        label: '',
        icon: Blocks,
        id: 'agents',
        Component: AgentPanelSwitch,
      },
      {
        title: 'com_ui_mcp_servers',
        label: '',
        icon: Plug,
        id: 'mcp-builder',
        Component: MCPBuilderPanel,
      },
      {
        title: 'com_ui_skills',
        label: '',
        icon: Sparkles,
        id: 'skills',
        Component: SkillsSidePanel,
      },
      {
        title: 'com_nav_data_assets',
        label: '',
        icon: Database,
        id: 'data-assets',
        navigates: true,
        onClick: () => navigate('/assets'),
      },
      {
        title: 'com_nav_eval_dashboard',
        label: '',
        icon: Activity,
        id: 'eval-dashboard',
        navigates: true,
        onClick: () => navigate('/evals'),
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
  }, [navigate, includeHidePanel, hidePanel]);

  return Links;
}
