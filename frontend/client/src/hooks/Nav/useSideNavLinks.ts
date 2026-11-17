import { useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { Activity, ArrowRightToLine, Bot, Database } from 'lucide-react';
import type { EModelEndpoint, TEndpointsConfig, TInterfaceConfig } from 'librechat-data-provider';
import type { NavLink } from '~/common';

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
        icon: Bot,
        id: 'vector-agent',
        onClick: () => navigate('/agent'),
      },
      {
        title: 'com_nav_data_assets',
        label: '',
        icon: Database,
        id: 'data-assets',
        onClick: () => navigate('/assets'),
      },
      {
        title: 'com_nav_eval_dashboard',
        label: '',
        icon: Activity,
        id: 'eval-dashboard',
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
