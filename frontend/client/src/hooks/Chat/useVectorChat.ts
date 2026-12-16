import { withOriginals } from '~/components/Chat/VectorOriginal';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Constants, ContentTypes } from 'librechat-data-provider';
import type { TMessage } from 'librechat-data-provider';
import type { AgentChatResponse, AgentPendingApproval } from '~/services/vectorApi';
import { vectorApi } from '~/services/vectorApi';
import { readStoredPermission } from '~/components/Chat/Input/Composer/VectorPermissionsAndEffort';

type PendingApproval = {
  runId: string;
  sessionId: string;
  tools: AgentPendingApproval[];
};

/** 仅展示可核对的执行步骤，不把工具参数或原始结果写入聊天正文。 */
const toolLabels: Record<string, string> = {
  vector_search_knowledge: '检索知识库',
  vector_list_db_connections: '查看数据库连接',
  vector_get_db_schema: '读取表结构',
  vector_query_database: '执行只读查询',
  vector_delegate_subagent: '调用子智能体',
};

/** 将 Agent 回合写入对话消息树，并接入工具审批。 */
export default function useVectorChat(model: string | undefined, projectId?: string) {
  const queryClient = useQueryClient();
  const [messages, setMessages] = useState<TMessage[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string>();
  const [approval, setApproval] = useState<PendingApproval>();
  const active = useRef<AbortController>();
  const mounted = useRef(false);
  const session = useRef<string>();
  const runIndices = useRef(new Map<string, number>());
  const parent = useRef<string>(Constants.NO_PARENT);
  const [restoring, setRestoring] = useState(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      active.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!model || session.current) return;
    const sessionId = new URL(window.location.href).searchParams.get('vectorSession');
    if (!sessionId || !/^(?:[a-f0-9]{32}|[a-f0-9-]{36})$/.test(sessionId)) return;
    let cancelled = false;
    setRestoring(true);
    void vectorApi
      .getAgentSession(sessionId)
      .then((saved) => {
        if (cancelled) return;
        session.current = saved.session_id;
        let parentId: string = Constants.NO_PARENT;
        const restored: TMessage[] = [];
        for (const [index, entry] of saved.messages.entries()) {
          if (entry.role !== 'user' && entry.role !== 'assistant') continue;
          const isUser = entry.role === 'user';
          const messageId = `${saved.session_id}-${index}`;
          if (isUser && entry.run_index != null) runIndices.current.set(messageId, entry.run_index);
          restored.push({
            messageId,
            parentMessageId: parentId,
            conversationId: saved.session_id,
            sender: isUser ? 'User' : 'Vector',
            text: isUser ? entry.content : withOriginals(entry.content, entry),
            isCreatedByUser: isUser,
          });
          parentId = messageId;
        }
        parent.current = parentId;
        setMessages(restored);
        if (saved.pending_run_id && saved.pending_approvals?.length) {
          setApproval({
            runId: saved.pending_run_id,
            sessionId: saved.session_id,
            tools: saved.pending_approvals,
          });
        }
      })
      .catch(() => {
        if (!cancelled) setError('无法恢复此对话，重新打开链接可重试。');
      })
      .finally(() => {
        if (!cancelled) setRestoring(false);
      });
    return () => {
      cancelled = true;
    };
  }, [model]);

  const updateAnswer = (text: string, progress = '') => {
    const replyId = parent.current;
    const content: TMessage['content'] = progress
      ? [
          { type: ContentTypes.THINK, think: progress },
          { type: ContentTypes.TEXT, text },
        ]
      : undefined;
    setMessages((previous) =>
      previous.map((message) =>
        message.messageId === replyId ? { ...message, text, content } : message,
      ),
    );
  };

  const applyResult = (result: AgentChatResponse, progress = '') => {
    session.current = result.session_id;
    // 会话由 Vector 管理。将 ID 放在对话 URL 中，刷新或直接访问时可恢复。
    const url = new URL(window.location.href);
    if (url.searchParams.get('vectorSession') !== result.session_id) {
      url.searchParams.delete('vectorDraft');
      if (projectId) url.searchParams.set('projectId', projectId);
      url.searchParams.set('vectorSession', result.session_id);
      window.history.replaceState(window.history.state, '', url);
    }
    void queryClient.invalidateQueries({ queryKey: ['vector-agent-chat-history'] });
    updateAnswer(withOriginals(result.answer, result), progress);
    setApproval(
      result.run_id && result.pending_approvals.length
        ? { runId: result.run_id, sessionId: result.session_id, tools: result.pending_approvals }
        : undefined,
    );
  };

  // 重跑只保留问题之前的轮次，原对话仍可从标签栏打开。
  const rerun = (messageId: string, editedText?: string): false | void => {
    const message = messages.find((item) => item.messageId === messageId);
    const questionId = message?.isCreatedByUser ? messageId : message?.parentMessageId;
    const index = messages.findIndex(
      (item) => item.messageId === questionId && item.isCreatedByUser,
    );
    if (index < 0 || !session.current) return false;
    return send(editedText ?? messages[index].text, index);
  };

  const send = (text: string, replayIndex?: number): false | void => {
    if (!model || restoring || active.current || approval || !text.trim()) return false;
    const request = new AbortController();
    active.current = request;
    setRunning(true);
    setError(undefined);
    const questionId = crypto.randomUUID();
    const replyId = crypto.randomUUID();
    const prefix = replayIndex == null ? messages : messages.slice(0, replayIndex);
    const previousReplyId = prefix.at(-1)?.messageId ?? Constants.NO_PARENT;
    const runIndex =
      replayIndex == null ? undefined : runIndices.current.get(messages[replayIndex].messageId);
    let answer = '';
    const steps: string[] = [];
    let previewing = false;
    let finished = false;
    let receivedFinal = false;
    const start = async () => {
      if (replayIndex != null) {
        const preceding = runIndex ?? prefix.filter((item) => item.isCreatedByUser).length;
        const branch =
          preceding > 0
            ? await vectorApi.branchAgentSession(session.current!, {
                from_run_index: preceding - 1,
                title: text.trim().slice(0, 60) + '（重跑）',
              })
            : undefined;
        if (request.signal.aborted) return;
        session.current = branch?.session_id ?? crypto.randomUUID();
      }
      const draftId = new URL(window.location.href).searchParams.get('vectorDraft');
      const sessionId = (session.current ??=
        draftId && /^[a-f0-9-]{36}$/.test(draftId) ? draftId : crypto.randomUUID());
      parent.current = replyId;
      runIndices.current.set(
        questionId,
        runIndex ?? prefix.filter((item) => item.isCreatedByUser).length,
      );
      setMessages([
        ...prefix.map((item) => ({ ...item, conversationId: sessionId })),
        {
          messageId: questionId,
          parentMessageId: previousReplyId,
          conversationId: sessionId,
          sender: 'User',
          text,
          isCreatedByUser: true,
        },
        {
          messageId: replyId,
          parentMessageId: questionId,
          conversationId: sessionId,
          sender: 'Vector',
          model,
          text: '',
          isCreatedByUser: false,
        },
      ]);

      const permission = readStoredPermission();
      const showProgress = (stage: string) => {
        const visible = previewing ? `**${stage} · 待核验**\n\n${answer}` : answer;
        updateAnswer(visible, [...steps, stage].join('\n\n'));
      };
      showProgress('正在分析问题…');
      return vectorApi.agentChatStream(
        {
          message: text,
          session_id: sessionId,
          stream_plain_text: true,
          stream_draft: true,
          project_id: projectId,
          permission_mode: permission === 'review' ? 'ask_every' : permission,
        },
        {
          onEvent: (event, data) => {
            if (request.signal.aborted || finished || !data || typeof data !== 'object') return;
            if (event === 'thinking') {
              showProgress('模型正在思考…');
            } else if (event === 'step') {
              const step = data as { tool_name: string; status: string; duration_ms: number };
              const label = toolLabels[step.tool_name] ?? '调用工具';
              const status = step.status === 'succeeded' ? '完成' : '未成功';
              steps.push(`${label} · ${status}（${step.duration_ms} ms）`);
              showProgress('正在分析结果…');
            } else if (event === 'verifying') {
              showProgress('正在核验引用');
            } else if (event === 'delta' || event === 'draft') {
              previewing = event === 'draft';
              answer += (data as { text?: string }).text ?? '';
              showProgress('正在生成回答');
            } else if (event === 'final') {
              finished = true;
              receivedFinal = true;
              previewing = false;
              applyResult(data as AgentChatResponse, steps.join('\n\n'));
            } else if (event === 'error') {
              finished = true;
              const failure = data as { code?: string; message?: string };
              setError(
                failure.code === 'llm_auth_failed'
                  ? '模型认证失败，请在设置 → 模型中更新 API Key。'
                  : failure.message || 'Vector Agent 执行失败。',
              );
            }
          },
        },
        request.signal,
      );
    };
    void start()
      .then(() => {
        if (!finished && !request.signal.aborted) setError('回复连接中断，请重试。');
      })
      .catch(() => {
        if (!request.signal.aborted) setError('无法连接 Vector Agent，请重试。');
      })
      .finally(() => {
        if (active.current !== request) return;
        if (mounted.current && !receivedFinal) {
          if (parent.current === replyId)
            updateAnswer(previewing ? '' : answer, steps.join('\n\n'));
        }
        active.current = undefined;
        if (mounted.current) setRunning(false);
      });
  };

  const decide = async (approved: boolean) => {
    if (!approval || active.current) return;
    const request = new AbortController();
    active.current = request;
    setRunning(true);
    setError(undefined);
    try {
      const result = await vectorApi.continueAgentRun(approval.runId, {
        session_id: approval.sessionId,
        decisions: approval.tools.map((tool) => ({ tool_call_id: tool.tool_call_id, approved })),
      });
      if (mounted.current && !request.signal.aborted) applyResult(result);
    } catch {
      if (mounted.current && !request.signal.aborted) setError('提交工具审批失败，请重试。');
    } finally {
      if (active.current === request) {
        active.current = undefined;
        if (mounted.current) setRunning(false);
      }
    }
  };

  const stop = useCallback(() => active.current?.abort(), []);
  return { messages, running, restoring, error, approval, send, rerun, decide, stop };
}
