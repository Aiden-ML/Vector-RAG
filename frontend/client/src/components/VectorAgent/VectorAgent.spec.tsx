import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import VectorAgentWorkbench from './index';
import { vectorApi } from '~/services/vectorApi';

describe('VectorAgentWorkbench', () => {
  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
    jest.spyOn(vectorApi, 'listAgentSessions').mockResolvedValue([
      {
        session_id: 'sess-1',
        title: '架构评审对话',
        parent_session_id: null,
        branched_from_run_id: null,
        branched_from_run_index: null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        run_count: 2,
      },
    ]);
    jest.spyOn(vectorApi, 'getAgentInvocations').mockResolvedValue({
      mentions: {
        knowledge_bases: [{ id: 'src-1', label: '核心文档库', kind: 'knowledge_base' }],
        databases: [{ id: 'conn-1', label: '分析主库', kind: 'database' }],
      },
      commands: {
        skills: [{ id: 'sql-analytics', label: 'sql-analytics', kind: 'skill' }],
      },
    });
    jest.spyOn(vectorApi, 'getWorkspaceTree').mockResolvedValue({
      scope: 'all',
      total_files: 1,
      roots: [{ name: 'notes.md', path: 'notes.md', type: 'file', scope: 'artifacts' }],
    });
    jest.spyOn(vectorApi, 'listAgentTasks').mockResolvedValue([]);
    jest.spyOn(vectorApi, 'listAgentMemories').mockResolvedValue([
      { memory_id: 'mem-1', memory: '偏好简洁中文回答', topics: ['style'], updated_at: null },
    ]);
  });

  it('loads sessions, real invocations, workspace, and memories, and opens JWT modal', async () => {
    render(<VectorAgentWorkbench />);
    expect(await screen.findByText('架构评审对话')).toBeInTheDocument();
    expect(screen.getByText('@KB:核心文档库')).toBeInTheDocument();
    expect(screen.getByText('@DB:分析主库')).toBeInTheDocument();
    expect(screen.getByText('/sql-analytics')).toBeInTheDocument();

    fireEvent.click(screen.getByText('用户记忆'));
    expect(await screen.findByText('偏好简洁中文回答')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '账号切换' }));
    expect(await screen.findByText('Vector JWT 账号登录')).toBeInTheDocument();
  });

  it('shows how to recover from a rejected model credential', async () => {
    jest.spyOn(vectorApi, 'agentChatStream').mockImplementation(async (_body, handlers) => {
      handlers.onEvent('error', { code: 'llm_auth_failed', message: 'Upstream authentication error' });
    });
    render(<VectorAgentWorkbench />);
    await screen.findByText('架构评审对话');
    fireEvent.change(screen.getByPlaceholderText(/输入问题/), { target: { value: '检查模型' } });
    fireEvent.click(screen.getByRole('button', { name: '发送' }));
    expect(await screen.findByText(/在设置 → 模型中更新 API Key/)).toBeInTheDocument();
    expect(screen.queryByText('Upstream authentication error')).not.toBeInTheDocument();
  });

  it('renders HITL tool approval card and submits continueAgentRun', async () => {
    jest.spyOn(vectorApi, 'agentChatStream').mockImplementation(async (_body, handlers) => {
      handlers.onEvent('approval_required', {
        session_id: 'sess-1',
        run_id: 'run-99',
        pending_approvals: [
          {
            tool_call_id: 'call-1',
            tool_name: 'write_workspace_file',
            risk_level: 'medium',
            arguments: { path: 'report.md' },
          },
        ],
      });
    });
    const continueSpy = jest.spyOn(vectorApi, 'continueAgentRun').mockResolvedValue({
      status: 'succeeded',
      session_id: 'sess-1',
      run_id: 'run-99',
      mode: 'auto',
      permission_mode: 'default',
      answer: '已写入 report.md',
      citations: [],
      invalid_citations: [],
      sql_citations: [],
      evidences: [],
      sql_receipts: [],
      steps: [],
      plan: [],
      pending_approvals: [],
      iterations: 1,
      artifacts_written: ['report.md'],
      memory_job_id: null,
      usage: {},
      warnings: [],
    });

    render(<VectorAgentWorkbench />);
    await screen.findByText('架构评审对话');

    fireEvent.change(screen.getByPlaceholderText(/输入问题/), {
      target: { value: '请生成报告并写入工作区' },
    });
    fireEvent.click(screen.getByText('发送'));

    expect(await screen.findByText('人机协同审批：工具调用等待授权')).toBeInTheDocument();
    fireEvent.click(screen.getByText('批准并继续'));

    await waitFor(() =>
      expect(continueSpy).toHaveBeenCalledWith('run-99', {
        session_id: 'sess-1',
        permission_mode: 'default',
        decisions: [{ tool_call_id: 'call-1', approved: true }],
      }),
    );
    expect(await screen.findByText('已写入 report.md')).toBeInTheDocument();
  });
});
