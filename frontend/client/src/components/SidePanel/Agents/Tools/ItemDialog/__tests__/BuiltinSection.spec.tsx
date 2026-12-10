import '@testing-library/jest-dom/extend-expect';
import { useForm, FormProvider, useWatch } from 'react-hook-form';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryScope, ArtifactModes } from 'librechat-data-provider';
import type { ReactNode } from 'react';
import type { AgentForm } from '~/common';
import BuiltinSection from '../sections/BuiltinSection';

jest.mock('~/hooks', () => ({
  useLocalize: () => (key: string) => key,
  useAuthContext: () => ({ user: {} }),
  useGetAgentsConfig: () => ({
    agentsConfig: {
      capabilities: ['stateful_code_sessions'],
      statefulCodeSessions: {
        environments: [{ id: 'byom', name: 'My machine', type: 'attached', default: true }],
      },
    },
  }),
  useAgentCapabilities: () => ({ backgroundToolsEnabled: false }),
}));
jest.mock('~/data-provider', () => ({
  useVerifyAgentToolAuth: () => ({ data: undefined }),
  useCodeEnvironmentStatusQueries: () => [],
}));
jest.mock('../../../Search/Action', () => ({ __esModule: true, default: () => <div /> }));
jest.mock('../../../FileContext', () => ({ __esModule: true, default: () => <div /> }));
jest.mock('../../../FileSearch', () => ({ __esModule: true, default: () => <div /> }));
jest.mock('../../../Code/Files', () => ({ __esModule: true, default: () => <div /> }));

function ScopeProbe() {
  const value = useWatch<AgentForm>({ name: 'memory_scope' });
  return <span data-testid="scope">{String(value)}</span>;
}

function renderSection(builtinId: string, defaultValues: Partial<AgentForm> = {}) {
  function Wrapper({ children }: { children: ReactNode }) {
    const methods = useForm<AgentForm>({ defaultValues: defaultValues as AgentForm });
    return (
      <FormProvider {...methods}>
        {children}
        <ScopeProbe />
      </FormProvider>
    );
  }

  return render(
    <BuiltinSection
      builtinId={builtinId as never}
      agentId="a1"
      contextFiles={[]}
      knowledgeFiles={[]}
      codeFiles={[]}
      description="com_agents_memory_info"
    />,
    { wrapper: Wrapper },
  );
}

const sharedCard = () => screen.getByRole('radio', { name: 'com_agents_memory_scope_shared' });
const agentCard = () => screen.getByRole('radio', { name: 'com_agents_memory_scope_agent' });

describe('BuiltinSection memory scope', () => {
  test('offers shared and this-agent-only memory as two described choices', () => {
    renderSection('memory', { memory: true, memory_scope: MemoryScope.user });
    expect(
      screen.getByRole('radiogroup', { name: 'com_agents_memory_scope_title' }),
    ).toBeInTheDocument();
    expect(sharedCard()).toBeChecked();
    expect(agentCard()).not.toBeChecked();
    expect(agentCard()).toHaveAccessibleDescription('com_agents_memory_scope_info');
    expect(sharedCard()).toHaveAccessibleDescription('com_agents_memory_scope_shared_info');
  });

  test('defaults to shared memory when the agent has no saved scope', () => {
    renderSection('memory', { memory: true });
    expect(sharedCard()).toBeChecked();
  });

  test('shows this-agent-only for an agent already partitioned to its own memories', () => {
    renderSection('memory', { memory: true, memory_scope: MemoryScope.agent });
    expect(agentCard()).toBeChecked();
    expect(sharedCard()).not.toBeChecked();
  });

  test('choosing a card writes the scope back to the form in both directions', () => {
    renderSection('memory', { memory: true, memory_scope: MemoryScope.user });

    fireEvent.click(agentCard());
    expect(screen.getByTestId('scope')).toHaveTextContent(MemoryScope.agent);
    expect(agentCard()).toBeChecked();

    fireEvent.click(sharedCard());
    expect(screen.getByTestId('scope')).toHaveTextContent(MemoryScope.user);
    expect(sharedCard()).toBeChecked();
  });

  test('other builtins do not render the scope control', () => {
    renderSection('execute_code', { memory: true, memory_scope: MemoryScope.agent });
    expect(screen.queryByRole('radiogroup', { name: 'com_agents_memory_scope_title' })).toBeNull();
  });
});

describe('BuiltinSection Run Code settings', () => {
  test('exposes stateful code configuration with the Run Code tool', () => {
    renderSection('execute_code', {
      execute_code: true,
      stateful_code_sessions: true,
      stateful_code_environment: 'user',
    });

    expect(screen.getByRole('switch', { name: 'com_ui_stateful_sessions' })).toBeChecked();
    expect(screen.getByTestId('code-environment-id')).toBeInTheDocument();
    expect(screen.getByTestId('stateful-code-environment')).toBeInTheDocument();
    expect(screen.getByLabelText('com_ui_agent_git_name')).toBeInTheDocument();
    expect(screen.getByLabelText('com_ui_agent_git_email')).toBeInTheDocument();
  });
});

describe('BuiltinSection artifacts mode guidance', () => {
  test.each([
    [ArtifactModes.DEFAULT, 'com_ui_artifacts_mode_default_info'],
    [ArtifactModes.SHADCNUI, 'com_ui_artifacts_mode_shadcn_info'],
    [ArtifactModes.CUSTOM, 'com_ui_artifacts_mode_custom_info'],
  ])('shows instructions for %s without an external link', (mode, helpText) => {
    renderSection('artifacts', { artifacts: mode });
    expect(screen.getByText(helpText)).toBeVisible();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  test('updates the instructions after switching to Custom', () => {
    renderSection('artifacts', { artifacts: ArtifactModes.DEFAULT });
    fireEvent.click(screen.getByRole('radio', { name: 'com_ui_artifacts_mode_custom' }));
    expect(screen.getByText('com_ui_artifacts_mode_custom_info')).toBeVisible();
  });
});
