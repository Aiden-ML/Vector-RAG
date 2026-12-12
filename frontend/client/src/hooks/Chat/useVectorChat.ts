import { useCallback, useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Constants } from 'librechat-data-provider';
import type { TMessage } from 'librechat-data-provider';
import type { AgentChatResponse, AgentPendingApproval } from '~/services/vectorApi';
import { vectorApi } from '~/services/vectorApi';
import { readStoredPermission } from '~/components/Chat/Input/Composer/VectorPermissionsAndEffort';

type PendingApproval = {
  runId: string;
  sessionId: string;
  tools: AgentPendingApproval[];
};

/** Adapts a Vector Agent turn to the native chat message tree and approval controls. */
export default function useVectorChat(model: string | undefined) {
  const queryClient = useQueryClient();
  const [messages, setMessages] = useState<TMessage[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string>();
  const [approval, setApproval] = useState<PendingApproval>();
  const active = useRef<AbortController>();
  const mounted = useRef(false);
  const session = useRef<string>();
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
    if (!sessionId || !/^[a-f0-9-]{36}$/.test(sessionId)) return;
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
          restored.push({
            messageId,
            parentMessageId: parentId,
            conversationId: saved.session_id,
            sender: isUser ? 'User' : 'Vector',
            text: entry.content,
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

  const updateAnswer = (text: string) => {
    setMessages((previous) =>
      previous.map((message) =>
        message.messageId === parent.current ? { ...message, text } : message,
      ),
    );
  };

  const applyResult = (result: AgentChatResponse) => {
    session.current = result.session_id;
    // Vector owns this session. Keep its ID in the existing chat URL for reload and direct links.
    const url = new URL(window.location.href);
    if (url.searchParams.get('vectorSession') !== result.session_id) {
      url.searchParams.set('vectorSession', result.session_id);
      window.history.replaceState(window.history.state, '', url);
      void queryClient.invalidateQueries({ queryKey: ['vector-agent-chat-history'] });
    }
    updateAnswer(result.answer);
    setApproval(
      result.run_id && result.pending_approvals.length
        ? { runId: result.run_id, sessionId: result.session_id, tools: result.pending_approvals }
        : undefined,
    );
  };

  const send = (text: string): false | void => {
    if (!model || restoring || active.current || approval || !text.trim()) return false;
    const request = new AbortController();
    active.current = request;
    setRunning(true);
    setError(undefined);
    const questionId = crypto.randomUUID();
    const replyId = crypto.randomUUID();
    const previousReplyId = parent.current;
    parent.current = replyId;
    const sessionId = (session.current ??= crypto.randomUUID());
    setMessages((previous) => [
      ...previous,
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
    let answer = '';
    let finished = false;
    void vectorApi
      .agentChatStream(
        {
          message: text,
          session_id: sessionId,
          permission_mode: permission === 'review' ? 'ask_every' : permission,
        },
        {
          onEvent: (event, data) => {
            if (request.signal.aborted || finished || !data || typeof data !== 'object') return;
            if (event === 'delta') {
              answer += (data as { text?: string }).text ?? '';
              updateAnswer(answer);
            } else if (event === 'final') {
              finished = true;
              applyResult(data as AgentChatResponse);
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
      )
      .then(() => {
        if (!finished && !request.signal.aborted) setError('回复连接中断，请重试。');
      })
      .catch(() => {
        if (!request.signal.aborted) setError('无法连接 Vector Agent，请重试。');
      })
      .finally(() => {
        if (active.current !== request) return;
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
  return { messages, running, restoring, error, approval, send, decide, stop };
}
