import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Bot,
  Brain,
  Check,
  FileCode2,
  FolderTree,
  GitBranch,
  ListChecks,
  PanelLeft,
  PanelRight,
  Plus,
  RefreshCw,
  Save,
  Send,
  ShieldAlert,
  Square,
  Trash2,
  UserCheck,
  X,
} from 'lucide-react';
import {
  getVectorUserId,
  setVectorUserId,
  vectorApi,
  type AgentChatResponse,
  type AgentInvocationsResponse,
  type AgentMemoryItem,
  type AgentMode,
  type AgentPendingApproval,
  type AgentPermissionMode,
  type AgentSessionDetail,
  type AgentSessionSummary,
  type AgentTaskDetail,
  type AgentTaskSummary,
  type AgentToolStep,
  type VectorEvidence,
  type WorkspaceFileResponse,
  type WorkspaceTreeNode,
} from '~/services/vectorApi';
import { VectorAuthModal } from './VectorAuthModal';

type RightPanelTab = 'workspace' | 'tasks' | 'memories';

interface ChatTurn {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  run_id?: string | null;
  run_index?: number | null;
  steps?: AgentToolStep[];
  plan?: string[];
  evidences?: VectorEvidence[];
  sql_receipts?: Array<Record<string, unknown>>;
  pending_approvals?: AgentPendingApproval[];
  status?: string;
}

const AGENT_MODES: Array<{ value: AgentMode; label: string }> = [
  { value: 'auto', label: 'Auto 自动' },
  { value: 'rag_first', label: 'RAG 优先' },
  { value: 'sql_first', label: 'SQL 优先' },
  { value: 'plan', label: 'Plan 规划' },
  { value: 'goal', label: 'Goal 目标循环' },
];

const PERMISSION_MODES: Array<{ value: AgentPermissionMode; label: string }> = [
  { value: 'ask_every', label: '每次审批 (ask_every)' },
  { value: 'default', label: '默认审批 (default)' },
  { value: 'auto', label: '自动低危 (auto)' },
  { value: 'full_auto', label: '全自动 (full_auto)' },
];

export default function VectorAgentWorkbench() {
  const [tenantId, setTenantId] = useState(getVectorUserId());
  const [tenantInput, setTenantInput] = useState(getVectorUserId());
  const [authModalOpen, setAuthModalOpen] = useState(false);

  // Sessions & messages
  const [sessions, setSessions] = useState<AgentSessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [branches, setBranches] = useState<AgentSessionSummary[]>([]);
  const [turns, setTurns] = useState<ChatTurn[]>([]);

  // Composer & Agent controls
  const [prompt, setPrompt] = useState('');
  const [mode, setMode] = useState<AgentMode>('auto');
  const [permissionMode, setPermissionMode] = useState<AgentPermissionMode>('default');
  const [executePlan, setExecutePlan] = useState(false);
  const [selectedSourceIds, setSelectedSourceIds] = useState<string[]>([]);
  const [selectedDbIds, setSelectedDbIds] = useState<string[]>([]);
  const [selectedSkills, setSelectedSkills] = useState<string[]>([]);
  const [invocations, setInvocations] = useState<AgentInvocationsResponse | null>(null);
  const [activeModelName, setActiveModelName] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  // Right utility panel
  const [rightTab, setRightTab] = useState<RightPanelTab>('workspace');
  const [treeNodes, setTreeNodes] = useState<WorkspaceTreeNode[]>([]);
  const [activeFile, setActiveFile] = useState<WorkspaceFileResponse | null>(null);
  const [fileDraft, setFileDraft] = useState('');
  const [newArtifactPath, setNewArtifactPath] = useState('');

  const [tasks, setTasks] = useState<AgentTaskSummary[]>([]);
  const [selectedTask, setSelectedTask] = useState<AgentTaskDetail | null>(null);
  const [leftDrawerOpen, setLeftDrawerOpen] = useState(false);
  const [rightDrawerOpen, setRightDrawerOpen] = useState(false);
  const [memories, setMemories] = useState<AgentMemoryItem[]>([]);
  const [newMemoryText, setNewMemoryText] = useState('');
  const [newMemoryTopics, setNewMemoryTopics] = useState('');

  const loadBootstrap = useCallback(async () => {
    setError(null);
    try {
      const [sessList, inv, tree, taskList, memList] = await Promise.all([
        vectorApi.listAgentSessions(50, 1),
        vectorApi.getAgentInvocations(),
        vectorApi.getWorkspaceTree('all'),
        vectorApi.listAgentTasks(50),
        vectorApi.listAgentMemories(50),
      ]);
      setSessions(sessList);
      setInvocations(inv);
      setTreeNodes(tree.roots || []);
      setTasks(taskList);
      setMemories(memList);
      vectorApi
        .getAgentCapabilities()
        .then((caps) => setActiveModelName(caps.llm_model))
        .catch(() => {});
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载 Agent 工作台失败');
    }
  }, []);

  useEffect(() => {
    loadBootstrap();
  }, [loadBootstrap, tenantId]);

  // D09: Refresh active model label immediately when Settings -> Models updates default model
  useEffect(() => {
    const refreshModel = () => {
      vectorApi
        .getAgentCapabilities()
        .then((caps) => setActiveModelName(caps.llm_model))
        .catch(() => {});
    };
    window.addEventListener('vector-models-updated', refreshModel);
    return () => window.removeEventListener('vector-models-updated', refreshModel);
  }, []);

  // D04: Auto-poll background tasks when Tasks tab is open or any task is active
  const hasActiveTask = tasks.some((t) =>
    ['pending', 'running', 'awaiting_approval'].includes(String(t.status)),
  );
  useEffect(() => {
    if (rightTab !== 'tasks' && !hasActiveTask) return;
    const timer = window.setInterval(async () => {
      try {
        const next = await vectorApi.listAgentTasks(50);
        setTasks(next);
        if (selectedTask) {
          const updated = await vectorApi.getAgentTask(selectedTask.task_id);
          setSelectedTask(updated);
        }
      } catch {
        // ignore transient poll errors
      }
    }, 4000);
    return () => window.clearInterval(timer);
  }, [rightTab, hasActiveTask, selectedTask]);

  const openSession = async (sessionId: string) => {
    setError(null);
    try {
      const [detail, branchList]: [AgentSessionDetail, AgentSessionSummary[]] = await Promise.all([
        vectorApi.getAgentSession(sessionId),
        vectorApi.listAgentSessionBranches(sessionId),
      ]);
      setActiveSessionId(detail.session_id);
      setBranches(branchList);
      setLeftDrawerOpen(false);
      const mappedTurns: ChatTurn[] = (detail.messages || []).map((m, idx) => ({
        id: `${detail.session_id}-${idx}`,
        role: m.role === 'user' ? 'user' : 'assistant',
        content: m.content,
        run_id: m.run_id,
        run_index: m.run_index,
        status: m.status || undefined,
        pending_approvals: m.pending_approvals,
        evidences: m.evidences,
      }));
      if (
        detail.pending_run_id &&
        detail.pending_approvals?.length &&
        !mappedTurns.some((t) => t.status === 'awaiting_approval')
      ) {
        mappedTurns.push({
          id: `${detail.session_id}-pending`,
          role: 'assistant',
          content: '等待工具审批后继续执行。',
          run_id: detail.pending_run_id,
          status: 'awaiting_approval',
          pending_approvals: detail.pending_approvals,
        });
      }
      setTurns(mappedTurns);
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载会话失败');
    }
  };

  const startNewSession = () => {
    setActiveSessionId(null);
    setBranches([]);
    setTurns([]);
  };

  const handleBranch = async (turn: ChatTurn) => {
    if (!activeSessionId) return;
    setError(null);
    try {
      const forked = await vectorApi.branchAgentSession(activeSessionId, {
        from_run_id: turn.run_id || undefined,
        from_run_index: turn.run_index ?? undefined,
        title: `分支 · ${turn.content.slice(0, 18)}`,
      });
      await loadBootstrap();
      await openSession(forked.session_id);
    } catch (e) {
      setError(e instanceof Error ? e.message : '创建持久化分支失败');
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    try {
      await vectorApi.deleteAgentSession(sessionId);
      if (activeSessionId === sessionId) {
        startNewSession();
      }
      await loadBootstrap();
    } catch (e) {
      setError(e instanceof Error ? e.message : '删除会话失败');
    }
  };

  const applyFinalResponse = (assistantId: string, resp: AgentChatResponse) => {
    if (resp.session_id) setActiveSessionId(resp.session_id);
    setTurns((prev) =>
      prev.map((t) =>
        t.id === assistantId
          ? {
              ...t,
              content: resp.answer || t.content,
              run_id: resp.run_id,
              steps: resp.steps,
              plan: resp.plan,
              evidences: resp.evidences,
              sql_receipts: resp.sql_receipts,
              pending_approvals: resp.pending_approvals,
              status: resp.status,
            }
          : t,
      ),
    );
    loadBootstrap();
  };

  const handleSend = async (asBackgroundTask = false) => {
    const text = prompt.trim();
    if (!text || streaming) return;
    setError(null);
    const reqBody = {
      message: text,
      session_id: activeSessionId || undefined,
      mode,
      permission_mode: permissionMode,
      execute_plan: executePlan,
      selected_source_ids: selectedSourceIds,
      selected_db_connection_ids: selectedDbIds,
      selected_skills: selectedSkills,
    };

    if (asBackgroundTask) {
      try {
        await vectorApi.createAgentTask(reqBody);
        setPrompt('');
        setRightTab('tasks');
        setTasks(await vectorApi.listAgentTasks(50));
      } catch (e) {
        setError(e instanceof Error ? e.message : '提交后台任务失败');
      }
      return;
    }

    const userId = `u-${Date.now()}`;
    const assistantId = `a-${Date.now() + 1}`;
    setPrompt('');
    setTurns((prev) => [
      ...prev,
      { id: userId, role: 'user', content: text },
      { id: assistantId, role: 'assistant', content: '', steps: [], evidences: [] },
    ]);
    setStreaming(true);
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    let receivedTerminalEvent = false;
    try {
      await vectorApi.agentChatStream(
        reqBody,
        {
          onEvent: (event, data) => {
            if (event === 'delta' && data && typeof data === 'object') {
              const deltaText = String((data as { text?: string }).text || '');
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantId ? { ...t, content: t.content + deltaText } : t,
                ),
              );
            } else if (event === 'step' && data && typeof data === 'object') {
              const step = data as AgentToolStep;
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantId ? { ...t, steps: [...(t.steps || []), step] } : t,
                ),
              );
            } else if (event === 'plan' && data && typeof data === 'object') {
              const steps = ((data as { steps?: string[] }).steps || []) as string[];
              setTurns((prev) =>
                prev.map((t) => (t.id === assistantId ? { ...t, plan: steps } : t)),
              );
            } else if (event === 'evidences' && data && typeof data === 'object') {
              const payload = data as {
                evidences?: VectorEvidence[];
                sql_receipts?: Array<Record<string, unknown>>;
              };
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantId
                    ? {
                        ...t,
                        evidences: payload.evidences || t.evidences,
                        sql_receipts: payload.sql_receipts || t.sql_receipts,
                      }
                    : t,
                ),
              );
            } else if (event === 'approval_required' && data && typeof data === 'object') {
              receivedTerminalEvent = true;
              const payload = data as {
                session_id?: string;
                run_id?: string;
                pending_approvals?: AgentPendingApproval[];
              };
              if (payload.session_id) setActiveSessionId(payload.session_id);
              setTurns((prev) =>
                prev.map((t) =>
                  t.id === assistantId
                    ? {
                        ...t,
                        run_id: payload.run_id,
                        status: 'awaiting_approval',
                        pending_approvals: payload.pending_approvals || [],
                      }
                    : t,
                ),
              );
            } else if (event === 'final' && data && typeof data === 'object') {
              receivedTerminalEvent = true;
              applyFinalResponse(assistantId, data as AgentChatResponse);
            } else if (event === 'error' && data && typeof data === 'object') {
              receivedTerminalEvent = true;
              setError(String((data as { message?: string }).message || 'Agent 执行出错'));
            }
          },
          onError: (err) => {
            receivedTerminalEvent = true;
            setError(err.message);
          },
        },
        ctrl.signal,
      );
      if (!receivedTerminalEvent && !ctrl.signal.aborted) {
        setError('流式连接意外中断，回答未完成，请重试。');
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Agent 对话失败');
    } finally {
      setStreaming(false);
    }
  };

  const handleApprovalDecision = async (
    turn: ChatTurn,
    approved: boolean,
  ) => {
    if (!turn.run_id || !activeSessionId || !turn.pending_approvals?.length) return;
    setError(null);
    setStreaming(true);
    try {
      const resp = await vectorApi.continueAgentRun(turn.run_id, {
        session_id: activeSessionId,
        permission_mode: permissionMode,
        decisions: turn.pending_approvals.map((a) => ({
          tool_call_id: a.tool_call_id,
          approved,
        })),
      });
      applyFinalResponse(turn.id, resp);
    } catch (e) {
      setError(e instanceof Error ? e.message : '提交工具审批失败');
    } finally {
      setStreaming(false);
    }
  };

  const isFileNode = (node: WorkspaceTreeNode) => (node.type ?? node.kind) === 'file';

  const openWorkspaceNode = async (node: WorkspaceTreeNode) => {
    if (!isFileNode(node) || !node.scope) return;
    try {
      const file = await vectorApi.getWorkspaceFile({
        scope: node.scope,
        path: node.path,
        doc_id: node.doc_id,
      });
      setActiveFile(file);
      setFileDraft(file.content);
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取工作区文件失败');
    }
  };

  const saveWorkspaceFile = async () => {
    const targetPath = activeFile?.scope === 'artifacts' ? activeFile.path : newArtifactPath.trim();
    if (!targetPath) return;
    try {
      await vectorApi.writeWorkspaceFile({ path: targetPath, content: fileDraft });
      setNewArtifactPath('');
      const tree = await vectorApi.getWorkspaceTree('all');
      setTreeNodes(tree.roots || []);
      const reloaded = await vectorApi.getWorkspaceFile({ scope: 'artifacts', path: targetPath });
      setActiveFile(reloaded);
      setFileDraft(reloaded.content);
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存工作区文件失败');
    }
  };

  const deleteArtifact = async (path: string) => {
    try {
      await vectorApi.deleteWorkspaceFile(path);
      if (activeFile?.path === path) {
        setActiveFile(null);
        setFileDraft('');
      }
      const tree = await vectorApi.getWorkspaceTree('all');
      setTreeNodes(tree.roots || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : '删除工作区文件失败');
    }
  };

  const addMemory = async () => {
    if (!newMemoryText.trim()) return;
    try {
      await vectorApi.createAgentMemory({
        memory: newMemoryText.trim(),
        topics: newMemoryTopics
          .split(',')
          .map((t) => t.trim())
          .filter(Boolean),
      });
      setNewMemoryText('');
      setNewMemoryTopics('');
      setMemories(await vectorApi.listAgentMemories(50));
    } catch (e) {
      setError(e instanceof Error ? e.message : '新增记忆失败');
    }
  };

  const renderTree = (nodes: WorkspaceTreeNode[], depth = 0) =>
    nodes.map((node) => (
      <div key={`${node.scope || 'dir'}-${node.path}`}>
        <div
          style={{ paddingLeft: `${depth * 12 + 8}px` }}
          onClick={() => openWorkspaceNode(node)}
          className={`flex cursor-pointer items-center justify-between rounded py-1 pr-2 text-xs hover:bg-surface-hover ${
            activeFile?.path === node.path ? 'bg-surface-hover text-[#6EEDDE]' : ''
          }`}
        >
          <span className="flex items-center gap-1.5 truncate">
            <FileCode2 className="h-3.5 w-3.5 shrink-0 opacity-70" />
            <span className="truncate">{node.name}</span>
          </span>
          {isFileNode(node) && node.scope === 'artifacts' && (
            <button
              type="button"
              aria-label={`删除 ${node.name}`}
              onClick={(e) => {
                e.stopPropagation();
                deleteArtifact(node.path);
              }}
              className="text-text-secondary hover:text-red-400"
            >
              <Trash2 className="h-3 w-3" />
            </button>
          )}
        </div>
        {node.children && node.children.length > 0 && renderTree(node.children, depth + 1)}
      </div>
    ));

  const kbMentions =
    invocations?.mentions?.knowledge_bases || invocations?.mentions?.knowledge_base || [];
  const dbMentions = invocations?.mentions?.databases || invocations?.mentions?.database || [];
  const skillCommands = invocations?.commands?.skills || invocations?.commands?.skill || [];

  return (
    <div
      data-testid="vector-agent-workbench"
      className="relative flex h-full w-full overflow-hidden bg-surface-primary text-text-primary"
    >
      {/* Mobile backdrop for overlay drawers (D01) */}
      {(leftDrawerOpen || rightDrawerOpen) && (
        <div
          onClick={() => {
            setLeftDrawerOpen(false);
            setRightDrawerOpen(false);
          }}
          className="fixed inset-0 z-30 bg-black/50 xl:hidden"
        />
      )}

      {/* Left: Sessions & Branches (responsive drawer below lg) */}
      <aside
        className={`${
          leftDrawerOpen ? 'fixed inset-y-0 left-0 z-40 flex' : 'hidden'
        } w-64 shrink-0 flex-col border-r border-border-light bg-surface-secondary lg:static lg:z-auto lg:flex`}
      >
        <div className="flex items-center justify-between border-b border-border-light px-3 py-2.5">
          <span className="flex items-center gap-1.5 text-xs font-semibold">
            <Bot className="h-4 w-4 text-emerald-500" />
            Agent 会话
          </span>
          <button
            type="button"
            onClick={startNewSession}
            className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-2 py-1 text-[11px] font-medium text-white hover:bg-emerald-500"
          >
            <Plus className="h-3 w-3" /> 新建
          </button>
        </div>

        {/* Multi-tenant X-User-ID Switcher + JWT Auth */}
        <div className="border-b border-border-light p-2.5 text-[11px]">
          <div className="mb-1 flex items-center justify-between text-text-secondary">
            <span className="flex items-center gap-1">
              <UserCheck className="h-3 w-3" /> 租户 ({tenantId})
            </span>
            <button
              type="button"
              onClick={() => setAuthModalOpen(true)}
              className="text-emerald-400 hover:underline"
            >
              JWT 登录
            </button>
          </div>
          <div className="flex gap-1">
            <input
              value={tenantInput}
              onChange={(e) => setTenantInput(e.target.value)}
              className="min-w-0 flex-1 rounded border border-border-medium bg-surface-primary px-2 py-1 font-mono text-[11px]"
            />
            <button
              type="button"
              onClick={() => {
                setVectorUserId(tenantInput);
                setTenantId(getVectorUserId());
                startNewSession();
              }}
              className="rounded border border-border-medium px-2 py-1 hover:bg-surface-hover"
            >
              切换
            </button>
          </div>
        </div>

        <div className="flex-1 space-y-1 overflow-auto p-2 text-xs">
          {sessions.length === 0 ? (
            <div className="py-6 text-center text-text-secondary">暂无持久化会话</div>
          ) : (
            sessions.map((s) => (
              <div
                key={s.session_id}
                onClick={() => openSession(s.session_id)}
                className={`group flex cursor-pointer items-center justify-between rounded-lg px-2.5 py-2 hover:bg-surface-hover ${
                  activeSessionId === s.session_id ? 'bg-surface-hover font-medium' : ''
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1 truncate">
                    {s.parent_session_id && <GitBranch className="h-3 w-3 shrink-0 text-emerald-500" />}
                    <span className="truncate">{s.title || s.session_id.slice(0, 12)}</span>
                  </div>
                  <div className="text-[10px] text-text-secondary">{s.run_count} 轮对话</div>
                </div>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    handleDeleteSession(s.session_id);
                  }}
                  className="opacity-0 group-hover:opacity-100 hover:text-red-400"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))
          )}
        </div>

        {branches.length > 0 && (
          <div className="border-t border-border-light p-2.5 text-[11px]">
            <div className="mb-1 flex items-center gap-1 font-medium text-emerald-500">
              <GitBranch className="h-3 w-3" /> 子分支 ({branches.length})
            </div>
            {branches.map((b) => (
              <button
                key={b.session_id}
                type="button"
                onClick={() => openSession(b.session_id)}
                className="block w-full truncate rounded px-2 py-1 text-left hover:bg-surface-hover"
              >
                ↳ {b.title || b.session_id.slice(0, 10)}
              </button>
            ))}
          </div>
        )}
      </aside>

      {/* Center: Agent Chat + Controls + HITL Approval */}
      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex flex-wrap items-center gap-2 border-b border-border-light bg-surface-secondary px-3 py-2 text-xs">
          <button
            type="button"
            data-testid="agent-toggle-sessions"
            onClick={() => setLeftDrawerOpen((v) => !v)}
            className="inline-flex items-center gap-1 rounded-lg border border-border-medium px-2 py-1 hover:bg-surface-hover lg:hidden"
          >
            <PanelLeft className="h-3.5 w-3.5" /> 会话
          </button>
          <select
            value={mode}
            onChange={(e) => setMode(e.target.value as AgentMode)}
            className="rounded-lg border border-border-medium bg-surface-primary px-2.5 py-1"
          >
            {AGENT_MODES.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </select>
          <select
            value={permissionMode}
            onChange={(e) => setPermissionMode(e.target.value as AgentPermissionMode)}
            className="rounded-lg border border-border-medium bg-surface-primary px-2.5 py-1"
          >
            {PERMISSION_MODES.map((p) => (
              <option key={p.value} value={p.value}>
                {p.label}
              </option>
            ))}
          </select>
          {mode === 'plan' && (
            <label className="flex items-center gap-1">
              <input
                type="checkbox"
                checked={executePlan}
                onChange={(e) => setExecutePlan(e.target.checked)}
              />
              自动执行计划
            </label>
          )}
          <div className="ml-auto flex items-center gap-2">
            {activeModelName && (
              <span
                data-testid="agent-active-model"
                className="rounded bg-surface-tertiary px-2 py-1 font-mono text-[11px] text-emerald-400"
              >
                模型: {activeModelName}
              </span>
            )}
            <button
              type="button"
              onClick={loadBootstrap}
              className="inline-flex items-center gap-1 rounded border border-border-medium px-2 py-1 hover:bg-surface-hover"
            >
              <RefreshCw className="h-3 w-3" /> 刷新上下文
            </button>
            <button
              type="button"
              data-testid="agent-toggle-tools"
              onClick={() => setRightDrawerOpen((v) => !v)}
              className="inline-flex items-center gap-1 rounded-lg border border-border-medium px-2 py-1 hover:bg-surface-hover xl:hidden"
            >
              <PanelRight className="h-3.5 w-3.5" /> 工具面板
            </button>
          </div>
        </header>

        {/* Real @ / Resource Bindings from /v1/agent/invocations */}
        {(kbMentions.length > 0 || dbMentions.length > 0 || skillCommands.length > 0) && (
          <div className="flex flex-wrap items-center gap-1.5 border-b border-border-light bg-surface-primary/60 px-4 py-1.5 text-[11px]">
            <span className="text-text-secondary">作用域绑定:</span>
            {kbMentions.map((kb) => {
              const active = selectedSourceIds.includes(kb.id);
              return (
                <button
                  key={kb.id}
                  type="button"
                  onClick={() =>
                    setSelectedSourceIds((prev) =>
                      active ? prev.filter((x) => x !== kb.id) : [...prev, kb.id],
                    )
                  }
                  className={`rounded-full border px-2 py-0.5 ${
                    active
                      ? 'border-emerald-500 bg-emerald-500/15 text-emerald-400'
                      : 'border-border-light text-text-secondary'
                  }`}
                >
                  @KB:{kb.label}
                </button>
              );
            })}
            {dbMentions.map((db) => {
              const active = selectedDbIds.includes(db.id);
              return (
                <button
                  key={db.id}
                  type="button"
                  onClick={() =>
                    setSelectedDbIds((prev) =>
                      active ? prev.filter((x) => x !== db.id) : [...prev, db.id],
                    )
                  }
                  className={`rounded-full border px-2 py-0.5 ${
                    active
                      ? 'border-sky-500 bg-sky-500/15 text-sky-400'
                      : 'border-border-light text-text-secondary'
                  }`}
                >
                  @DB:{db.label}
                </button>
              );
            })}
            {skillCommands.map((sk) => {
              const active = selectedSkills.includes(sk.id);
              return (
                <button
                  key={sk.id}
                  type="button"
                  onClick={() =>
                    setSelectedSkills((prev) =>
                      active ? prev.filter((x) => x !== sk.id) : [...prev, sk.id],
                    )
                  }
                  className={`rounded-full border px-2 py-0.5 ${
                    active
                      ? 'border-violet-500 bg-violet-500/15 text-violet-400'
                      : 'border-border-light text-text-secondary'
                  }`}
                >
                  /{sk.label}
                </button>
              );
            })}
          </div>
        )}

        {error && (
          <div className="mx-4 mt-2 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-400">
            {error}
          </div>
        )}

        <div className="flex-1 space-y-4 overflow-auto p-4">
          {turns.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center text-center text-xs text-text-secondary">
              <Bot className="mb-2 h-8 w-8 text-emerald-500/70" />
              <div className="text-sm font-medium text-text-primary">Vector Agent 真实对话工作台</div>
              <p className="mt-1 max-w-md">
                直连 FastAPI /v1/agent/chat/stream · 支持 5 种模式、4 级权限审批流、真实持久化分支、隔离工作区、后台长任务与跨会话记忆。
              </p>
            </div>
          ) : (
            turns.map((turn) => (
              <div
                key={turn.id}
                className={`rounded-xl border p-3.5 text-xs ${
                  turn.role === 'user'
                    ? 'ml-12 border-emerald-500/30 bg-emerald-500/10'
                    : 'mr-6 border-border-light bg-surface-secondary'
                }`}
              >
                <div className="mb-1.5 flex items-center justify-between text-[11px] text-text-secondary">
                  <span className="font-semibold">
                    {turn.role === 'user' ? '用户' : 'Vector Agent'}
                  </span>
                  {turn.role === 'assistant' && activeSessionId && (
                    <button
                      type="button"
                      onClick={() => handleBranch(turn)}
                      className="inline-flex items-center gap-1 hover:text-emerald-400"
                    >
                      <GitBranch className="h-3 w-3" /> 从此处创建分支
                    </button>
                  )}
                </div>

                {turn.plan && turn.plan.length > 0 && (
                  <div className="mb-2 rounded-lg bg-surface-tertiary p-2">
                    <div className="mb-1 font-medium text-emerald-400">执行计划</div>
                    <ol className="list-decimal space-y-0.5 pl-4">
                      {turn.plan.map((p, i) => (
                        <li key={i}>{p}</li>
                      ))}
                    </ol>
                  </div>
                )}

                {turn.steps && turn.steps.length > 0 && (
                  <div className="mb-2 flex flex-wrap gap-1.5">
                    {turn.steps.map((st, i) => (
                      <span
                        key={i}
                        className="rounded bg-surface-tertiary px-2 py-0.5 font-mono text-[11px]"
                      >
                        {st.tool} ({st.status})
                      </span>
                    ))}
                  </div>
                )}

                <div className="whitespace-pre-wrap leading-relaxed">{turn.content}</div>

                {/* HITL Tool Approval Card */}
                {turn.status === 'awaiting_approval' &&
                  turn.pending_approvals &&
                  turn.pending_approvals.length > 0 && (
                    <div className="mt-3 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3">
                      <div className="mb-2 flex items-center gap-1.5 font-semibold text-amber-400">
                        <ShieldAlert className="h-4 w-4" />
                        人机协同审批：工具调用等待授权
                      </div>
                      <div className="space-y-1.5">
                        {turn.pending_approvals.map((pa) => (
                          <div key={pa.tool_call_id} className="rounded bg-surface-primary/80 p-2">
                            <div className="font-mono font-medium">
                              {pa.tool_name}{' '}
                              {pa.risk_level && (
                                <span className="text-amber-400">[{pa.risk_level}]</span>
                              )}
                            </div>
                            <pre className="mt-1 overflow-auto text-[10px] text-text-secondary">
                              {JSON.stringify(pa.arguments, null, 2)}
                            </pre>
                          </div>
                        ))}
                      </div>
                      <div className="mt-2.5 flex gap-2">
                        <button
                          type="button"
                          onClick={() => handleApprovalDecision(turn, true)}
                          className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 font-medium text-white hover:bg-emerald-500"
                        >
                          <Check className="h-3.5 w-3.5" /> 批准并继续
                        </button>
                        <button
                          type="button"
                          onClick={() => handleApprovalDecision(turn, false)}
                          className="inline-flex items-center gap-1 rounded-lg bg-red-600/80 px-3 py-1.5 font-medium text-white hover:bg-red-500"
                        >
                          <X className="h-3.5 w-3.5" /> 拒绝执行
                        </button>
                      </div>
                    </div>
                  )}

                {turn.evidences && turn.evidences.length > 0 && (
                  <div className="mt-2.5 border-t border-border-light pt-2">
                    <div className="mb-1 text-[11px] font-medium text-text-secondary">
                      检索引用证据 ({turn.evidences.length})
                    </div>
                    <div className="space-y-1">
                      {turn.evidences.slice(0, 5).map((ev) => (
                        <div key={ev.chunk_id} className="rounded bg-surface-tertiary p-1.5 text-[11px]">
                          <span className="font-mono text-emerald-400">[{ev.ref_id}]</span>{' '}
                          <span className="font-medium">{ev.file_path}</span> (score:{' '}
                          {ev.score.toFixed(3)})
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ))
          )}
        </div>

        <div className="border-t border-border-light bg-surface-secondary p-3">
          <div className="flex gap-2">
            <textarea
              rows={2}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  handleSend(false);
                }
              }}
              placeholder="输入问题，Enter 发送（支持 RAG 检索、只读 SQL、Plan/Goal 与工具审批）..."
              className="flex-1 resize-none rounded-xl border border-border-medium bg-surface-primary px-3 py-2 text-xs"
            />
            <div className="flex flex-col gap-1.5">
              {streaming ? (
                <button
                  type="button"
                  onClick={() => abortRef.current?.abort()}
                  className="inline-flex items-center justify-center gap-1 rounded-lg bg-red-600 px-3 py-1.5 text-xs font-medium text-white"
                >
                  <Square className="h-3.5 w-3.5" /> 停止
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => handleSend(false)}
                  className="inline-flex items-center justify-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-500"
                >
                  <Send className="h-3.5 w-3.5" /> 发送
                </button>
              )}
              <button
                type="button"
                disabled={streaming || !prompt.trim()}
                onClick={() => handleSend(true)}
                className="rounded-lg border border-border-medium px-2.5 py-1 text-[11px] hover:bg-surface-hover disabled:opacity-40"
              >
                后台任务
              </button>
            </div>
          </div>
        </div>
      </main>

      {/* Right: Workspace / Background Tasks / Memories (responsive drawer below xl) */}
      <aside
        className={`${
          rightDrawerOpen ? 'fixed inset-y-0 right-0 z-40 flex' : 'hidden'
        } w-80 max-w-[90vw] shrink-0 flex-col border-l border-border-light bg-surface-secondary xl:static xl:z-auto xl:flex`}
      >
        <div className="grid grid-cols-3 border-b border-border-light text-xs">
          {(
            [
              { id: 'workspace', label: '工作区', icon: FolderTree },
              { id: 'tasks', label: '后台任务', icon: ListChecks },
              { id: 'memories', label: '用户记忆', icon: Brain },
            ] as const
          ).map((t) => {
            const Icon = t.icon;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => setRightTab(t.id)}
                className={`flex items-center justify-center gap-1 py-2.5 font-medium ${
                  rightTab === t.id
                    ? 'border-b-2 border-emerald-500 text-emerald-400'
                    : 'text-text-secondary hover:text-text-primary'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {t.label}
              </button>
            );
          })}
        </div>

        {rightTab === 'workspace' && (
          <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-auto p-3 text-xs">
            <div className="max-h-48 overflow-auto rounded-lg border border-border-light bg-surface-primary p-1.5">
              {treeNodes.length === 0 ? (
                <div className="py-4 text-center text-text-secondary">工作区暂无文件</div>
              ) : (
                renderTree(treeNodes)
              )}
            </div>
            <div className="flex gap-1">
              <input
                value={newArtifactPath}
                onChange={(e) => setNewArtifactPath(e.target.value)}
                placeholder="新建 artifact 路径 (如 notes.md)"
                className="min-w-0 flex-1 rounded border border-border-medium bg-surface-primary px-2 py-1 text-[11px]"
              />
              <button
                type="button"
                onClick={saveWorkspaceFile}
                className="inline-flex items-center gap-1 rounded bg-emerald-600 px-2.5 py-1 text-[11px] text-white"
              >
                <Save className="h-3 w-3" /> 保存
              </button>
            </div>
            <textarea
              value={fileDraft}
              onChange={(e) => setFileDraft(e.target.value)}
              readOnly={activeFile?.scope === 'knowledge'}
              placeholder={
                activeFile
                  ? `${activeFile.scope}: ${activeFile.path}`
                  : '点击上方文件预览，或输入路径编写 Artifact'
              }
              className="min-h-[180px] flex-1 rounded-lg border border-border-medium bg-surface-primary p-2 font-mono text-[11px]"
            />
          </div>
        )}

        {rightTab === 'tasks' && (
          <div className="flex-1 space-y-2 overflow-auto p-3 text-xs">
            {tasks.length === 0 ? (
              <div className="py-8 text-center text-text-secondary">暂无后台 Agent 任务</div>
            ) : (
              tasks.map((task) => {
                const isSelected = selectedTask?.task_id === task.task_id;
                const taskResult = isSelected ? selectedTask?.result : null;
                const resultApprovals = Array.isArray(taskResult?.pending_approvals)
                  ? (taskResult.pending_approvals as AgentPendingApproval[])
                  : [];
                const resultRunId =
                  typeof taskResult?.run_id === 'string' ? taskResult.run_id : null;
                const resultSessionId =
                  typeof taskResult?.session_id === 'string' ? taskResult.session_id : null;
                const taskAwaiting =
                  String(task.status) === 'awaiting_approval' ||
                  String(taskResult?.status || '') === 'awaiting_approval';
                const canCancel = ['pending', 'running', 'awaiting_approval'].includes(
                  String(task.status),
                );
                return (
                  <div
                    key={task.task_id}
                    className={`rounded-lg border bg-surface-primary p-2.5 ${
                      isSelected ? 'border-emerald-500/60' : 'border-border-light'
                    }`}
                  >
                    <div
                      onClick={async () => {
                        try {
                          setSelectedTask(await vectorApi.getAgentTask(task.task_id));
                        } catch (e) {
                          setError(e instanceof Error ? e.message : '读取任务详情失败');
                        }
                      }}
                      className="cursor-pointer"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-[11px]">{task.mode}</span>
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] ${
                            taskAwaiting
                              ? 'bg-amber-500/20 text-amber-400'
                              : 'bg-surface-tertiary'
                          }`}
                        >
                          {task.status}
                        </span>
                      </div>
                      <div className="mt-1 line-clamp-2 text-text-primary">{task.message}</div>
                    </div>

                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={async () => {
                          try {
                            setSelectedTask(await vectorApi.getAgentTask(task.task_id));
                          } catch (e) {
                            setError(e instanceof Error ? e.message : '读取任务详情失败');
                          }
                        }}
                        className="text-[11px] text-emerald-400 hover:underline"
                      >
                        查看详情
                      </button>
                      {canCancel && (
                        <button
                          type="button"
                          onClick={async () => {
                            await vectorApi.cancelAgentTask(task.task_id);
                            setTasks(await vectorApi.listAgentTasks(50));
                            if (isSelected) {
                              setSelectedTask(await vectorApi.getAgentTask(task.task_id));
                            }
                          }}
                          className="text-[11px] text-red-400 hover:underline"
                        >
                          取消任务
                        </button>
                      )}
                    </div>

                    {isSelected && taskResult && (
                      <div className="mt-2 space-y-2 border-t border-border-light pt-2 text-[11px]">
                        {typeof taskResult.answer === 'string' && taskResult.answer && (
                          <div className="whitespace-pre-wrap rounded bg-surface-tertiary p-2">
                            {taskResult.answer}
                          </div>
                        )}
                        {taskAwaiting &&
                          resultRunId &&
                          resultSessionId &&
                          resultApprovals.length > 0 && (
                            <div className="space-y-1.5 rounded border border-amber-500/40 bg-amber-500/10 p-2">
                              <div className="font-medium text-amber-400">
                                待审批工具 ({resultApprovals.length})
                              </div>
                              {resultApprovals.map((pa) => (
                                <div key={pa.tool_call_id} className="font-mono text-[10px]">
                                  • {pa.tool_name}
                                </div>
                              ))}
                              <div className="flex gap-1.5 pt-1">
                                <button
                                  type="button"
                                  onClick={async () => {
                                    await vectorApi.continueAgentRun(resultRunId, {
                                      session_id: resultSessionId,
                                      permission_mode: permissionMode,
                                      decisions: resultApprovals.map((a) => ({
                                        tool_call_id: a.tool_call_id,
                                        approved: true,
                                      })),
                                    });
                                    setTasks(await vectorApi.listAgentTasks(50));
                                    setSelectedTask(await vectorApi.getAgentTask(task.task_id));
                                  }}
                                  className="rounded bg-emerald-600 px-2 py-1 text-white hover:bg-emerald-500"
                                >
                                  批准并继续
                                </button>
                                <button
                                  type="button"
                                  onClick={async () => {
                                    await vectorApi.continueAgentRun(resultRunId, {
                                      session_id: resultSessionId,
                                      permission_mode: permissionMode,
                                      decisions: resultApprovals.map((a) => ({
                                        tool_call_id: a.tool_call_id,
                                        approved: false,
                                      })),
                                    });
                                    setTasks(await vectorApi.listAgentTasks(50));
                                    setSelectedTask(await vectorApi.getAgentTask(task.task_id));
                                  }}
                                  className="rounded bg-red-600/80 px-2 py-1 text-white hover:bg-red-500"
                                >
                                  拒绝执行
                                </button>
                              </div>
                            </div>
                          )}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        )}

        {rightTab === 'memories' && (
          <div className="flex flex-1 flex-col gap-2 overflow-auto p-3 text-xs">
            <textarea
              rows={2}
              value={newMemoryText}
              onChange={(e) => setNewMemoryText(e.target.value)}
              placeholder="新增跨会话用户记忆..."
              className="rounded-lg border border-border-medium bg-surface-primary p-2 text-xs"
            />
            <div className="flex gap-1.5">
              <input
                value={newMemoryTopics}
                onChange={(e) => setNewMemoryTopics(e.target.value)}
                placeholder="标签，逗号分隔"
                className="min-w-0 flex-1 rounded border border-border-medium bg-surface-primary px-2 py-1 text-[11px]"
              />
              <button
                type="button"
                onClick={addMemory}
                className="rounded bg-emerald-600 px-3 py-1 text-[11px] text-white"
              >
                保存
              </button>
            </div>
            <div className="space-y-2 pt-1">
              {memories.length === 0 ? (
                <div className="py-6 text-center text-text-secondary">暂无用户记忆</div>
              ) : (
                memories.map((m) => (
                  <div
                    key={m.memory_id}
                    className="rounded-lg border border-border-light bg-surface-primary p-2.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <p className="flex-1">{m.memory}</p>
                      <button
                        type="button"
                        onClick={async () => {
                          await vectorApi.deleteAgentMemory(m.memory_id);
                          setMemories(await vectorApi.listAgentMemories(50));
                        }}
                        className="text-text-secondary hover:text-red-400"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    {m.topics.length > 0 && (
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {m.topics.map((tp) => (
                          <span
                            key={tp}
                            className="rounded bg-surface-tertiary px-1.5 py-0.5 text-[10px]"
                          >
                            #{tp}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        )}
      </aside>
      <VectorAuthModal
        open={authModalOpen}
        onClose={() => setAuthModalOpen(false)}
        onAuthenticated={(uid) => {
          setTenantId(uid);
          setTenantInput(uid);
          startNewSession();
        }}
      />
    </div>
  );
}
