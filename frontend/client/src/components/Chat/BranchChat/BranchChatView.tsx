import { memo, useCallback, useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowUp, Check, Copy, GitBranch, Loader2, ShieldCheck } from 'lucide-react';
import type { BranchSession, BranchSnapshotMessage } from './state';
import { cn } from '~/utils';

interface BranchTurn {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  sender: string;
}

interface BranchChatViewProps {
  session: BranchSession;
  onExit: () => void;
}

function renderInlineFormatted(text: string) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, idx) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return (
        <strong key={idx} className="font-semibold">
          {part.slice(2, -2)}
        </strong>
      );
    }
    return part;
  });
}

const MessageBubble = memo(function MessageBubble({
  isUser,
  sender,
  text,
  testId,
}: {
  isUser: boolean;
  sender: string;
  text: string;
  testId?: string;
}) {
  const [copied, setCopied] = useState(false);

  const handleCopy = useCallback(() => {
    if (!text) return;
    navigator.clipboard?.writeText(text).catch(() => undefined);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  }, [text]);

  if (isUser) {
    return (
      <div data-testid={testId} className="flex justify-end py-2">
        <div className="bg-surface-secondary text-text-primary max-w-[82%] rounded-3xl px-4 py-2.5 text-[15px] leading-relaxed whitespace-pre-wrap">
          {text}
        </div>
      </div>
    );
  }

  return (
    <div data-testid={testId} className="group flex flex-col gap-1.5 py-2.5">
      <div className="text-text-primary text-[15px] leading-7 whitespace-pre-wrap">
        {renderInlineFormatted(text)}
      </div>
      <div className="mt-0.5 flex items-center gap-1 opacity-70 transition-opacity group-hover:opacity-100">
        <button
          type="button"
          onClick={handleCopy}
          title={copied ? '已复制' : '复制内容'}
          aria-label={copied ? '已复制' : '复制内容'}
          className="text-text-tertiary hover:bg-surface-hover hover:text-text-primary flex h-7 w-7 items-center justify-center rounded-lg transition-colors"
        >
          {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
        </button>
      </div>
    </div>
  );
});

const BranchChatView = memo(function BranchChatView({ session, onExit }: BranchChatViewProps) {
  /** Strictly isolated local branch turns — discarded completely on exit. */
  const [branchTurns, setBranchTurns] = useState<BranchTurn[]>([]);
  const [draft, setDraft] = useState('');
  const [isSending, setIsSending] = useState(false);
  const scrollEndRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  /** Unique session ID per branch mount so re-entering a blank branch never reuses stale server history (CHAT-02). */
  const branchSessionIdRef = useRef<string>(
    `branch-${session.sourceConversationId || 'chat'}-${session.anchorMessageId}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
  );

  useEffect(() => {
    textareaRef.current?.focus();
  }, []);

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [branchTurns.length, isSending]);

  const handleSend = useCallback(async () => {
    const text = draft.trim();
    if (!text || isSending) return;

    const userTurn: BranchTurn = {
      id: `branch-u-${Date.now()}`,
      role: 'user',
      text,
      sender: '我',
    };

    const nextHistory = [...branchTurns, userTurn];
    setBranchTurns(nextHistory);
    setDraft('');
    setIsSending(true);

    try {
      const { vectorApi } = await import('~/services/vectorApi');
      // Include prior snapshot context up to the branch anchor on the first branch turn (CHAT-01)
      let outgoingMessage = text;
      if (branchTurns.length === 0 && session.snapshotMessages.length > 0) {
        const snapshotTranscript = session.snapshotMessages
          .map((m) => `${m.isCreatedByUser ? '用户' : '助手'}: ${m.text}`)
          .join('\n');
        outgoingMessage =
          `[原对话截至分支节点的上下文]\n${snapshotTranscript}\n\n[当前分支问题]\n${text}`;
      }
      const data = await vectorApi.agentChat({
        message: outgoingMessage,
        session_id: branchSessionIdRef.current,
      });

      setBranchTurns((prev) => [
        ...prev,
        {
          id: `branch-a-${Date.now()}`,
          role: 'assistant',
          text: data.answer || '(后端未返回内容)',
          sender: 'Vector · 分支对话',
        },
      ]);
    } catch (err) {
      setBranchTurns((prev) => [
        ...prev,
        {
          id: `branch-a-${Date.now()}`,
          role: 'assistant',
          text: `分支请求失败：${err instanceof Error ? err.message : String(err)}`,
          sender: 'Vector · 错误提示',
        },
      ]);
    } finally {
      setIsSending(false);
      requestAnimationFrame(() => textareaRef.current?.focus());
    }
  }, [draft, isSending, branchTurns, session]);

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
        e.preventDefault();
        void handleSend();
      }
    },
    [handleSend],
  );

  return (
    <div
      data-testid="branch-chat-overlay"
      data-anchor-message-id={session.anchorMessageId}
      className="bg-surface-canvas absolute inset-0 z-30 flex flex-col overflow-hidden"
    >
      {/* Top isolated branch header */}
      <div className="border-border-light bg-surface-canvas/95 flex h-[3.25rem] shrink-0 items-center justify-between gap-3 border-b px-4 backdrop-blur-sm">
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            type="button"
            onClick={onExit}
            data-testid="branch-back-button"
            className="text-text-secondary hover:bg-surface-hover hover:text-text-primary inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2.5 text-[13px] font-medium transition-colors"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            <span>返回原对话</span>
          </button>

          <span className="bg-border-light h-4 w-px shrink-0" aria-hidden="true" />

          <div className="flex min-w-0 items-center gap-2">
            <GitBranch className="h-4 w-4 shrink-0 text-sky-400" aria-hidden="true" />
            <span className="text-text-primary truncate text-[13px] font-medium">
              分支对话 · {session.sourceTitle || '原对话'}
            </span>
          </div>
        </div>

        <span
          data-testid="branch-isolation-badge"
          className="border-border-light bg-surface-secondary/70 text-text-secondary hidden shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] sm:inline-flex"
        >
          <ShieldCheck className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
          <span>独立隔离 · 返回不保留状态</span>
        </span>
      </div>

      {/* Scrollable conversation thread: immutable snapshot up to anchor + divider + isolated branch turns */}
      <div className="flex-1 overflow-y-auto px-4 pt-6 pb-8">
        <div className="mx-auto flex w-full max-w-3xl flex-col">
          {/* Original conversation snapshot strictly up to the clicked branch node */}
          <div data-testid="branch-snapshot-list" className="flex flex-col">
            {session.snapshotMessages.map((msg: BranchSnapshotMessage) => (
              <MessageBubble
                key={`snap-${msg.messageId}`}
                testId={`branch-snapshot-msg-${msg.messageId}`}
                isUser={msg.isCreatedByUser}
                sender={msg.sender}
                text={msg.text}
              />
            ))}
          </div>

          {/* Exact inline divider matching user reference screenshot */}
          <div className="my-6 flex items-center gap-4">
            <div className="bg-border-light h-px flex-1" />
            <button
              type="button"
              onClick={onExit}
              data-testid="branch-continue-divider"
              title="当前从原对话该节点继续，点击返回原对话"
              className="inline-flex shrink-0 items-center gap-1.5 text-xs font-medium text-sky-400 transition-colors hover:text-sky-300"
            >
              <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
              <span>从聊天中继续</span>
            </button>
            <div className="bg-border-light h-px flex-1" />
          </div>

          {/* Isolated branch-only conversation turns */}
          <div data-testid="branch-turns-list" className="flex flex-col">
            {branchTurns.map((turn) => (
              <MessageBubble
                key={turn.id}
                testId={`branch-turn-${turn.role}`}
                isUser={turn.role === 'user'}
                sender={turn.sender}
                text={turn.text}
              />
            ))}
            {isSending && (
              <div className="text-text-tertiary flex items-center gap-2 py-3 text-xs">
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                <span>分支对话思考中…</span>
              </div>
            )}
          </div>

          <div ref={scrollEndRef} />
        </div>
      </div>

      {/* Isolated branch composer */}
      <div className="shrink-0 px-4 pt-2 pb-5">
        <div className="border-border-light bg-surface-secondary/75 focus-within:border-border-medium mx-auto flex w-full max-w-3xl flex-col rounded-[1.5rem] border px-4 py-3 shadow-sm transition-colors">
          <textarea
            ref={textareaRef}
            rows={1}
            value={draft}
            disabled={isSending}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={handleKeyDown}
            data-testid="branch-text-input"
            placeholder="在此分支中继续提问（与原对话完全隔离，不影响原对话）…"
            className="text-text-primary placeholder:text-text-tertiary max-h-40 min-h-[2.25rem] w-full resize-none bg-transparent text-sm leading-relaxed focus:outline-none"
          />
          <div className="mt-2 flex items-center justify-between gap-2">
            <span className="text-text-tertiary text-[11px]">
              当前基于原对话分支节点上下文 · 返回后不保存临时分支状态
            </span>
            <button
              type="button"
              disabled={!draft.trim() || isSending}
              onClick={() => void handleSend()}
              data-testid="branch-send-button"
              aria-label="在分支中发送消息"
              className={cn(
                'flex h-8 w-8 items-center justify-center rounded-full transition-colors',
                draft.trim() && !isSending
                  ? 'bg-text-primary text-surface-canvas hover:opacity-90'
                  : 'bg-surface-tertiary text-text-tertiary cursor-not-allowed opacity-60',
              )}
            >
              <ArrowUp className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
});

BranchChatView.displayName = 'BranchChatView';

export default BranchChatView;
