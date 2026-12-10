import { useCallback, useMemo } from 'react';
import { useSetAtom, useAtomValue } from 'jotai';
import { useQueryClient } from '@tanstack/react-query';
import { useRecoilState, useRecoilValue } from 'recoil';
import { coveredByCompaction, QueryKeys } from 'librechat-data-provider';
import { EventSubagentActivityGroup } from '@librechat/chat/components';
import { useUpdateFeedbackMutation } from 'librechat-data-provider/react-query';
import {
  setDefaultMessagesHost,
  useStreamedAttachments,
  revealedQueuedTurnFamily,
} from '@librechat/chat/react';
import type {
  MessageFeedbackWrite,
  MessageCopy,
  MessagesHost,
  MessageCopyInput,
  ForkPreferences,
  ForkConversation,
  MessageAudioProps,
} from '@librechat/chat/react';
import type { Assistant, TConversation, TMessage } from 'librechat-data-provider';
import {
  hasCopyableText,
  getMessageClipboardSource,
  useCopyMessageToClipboard,
} from '~/hooks';
import { useSelectedSender, useHideSelectedAuthor } from '~/components/Chat/Menus/Endpoints/shown';
import { useCachedMessages, useGetEndpointsQuery } from '~/data-provider';
import {
  branchSessionAtom,
  buildSnapshotUpToMessage,
} from '~/components/Chat/BranchChat/state';
import EventSubscription from '~/components/Chat/Messages/Content/EventSubscription';
import { runPlaygroundAction } from '~/components/Chat/Playground/state';
import EditMessage from '~/components/Chat/Messages/Content/EditMessage';
import useConversationSeenSource from '~/hooks/Conversations/seenSource';
import useGetAddedConvo from '~/hooks/Conversations/useGetAddedConvo';
import { useOptionalMessagesOperations } from './MessagesViewContext';
import { PrivateText } from '~/components/Chat/Messages/PrivateText';
import { FLAT_THREAD } from '~/components/Chat/Messages/Thread/flag';
import DeleteDialog from '~/components/Chat/Messages/DeleteDialog';
import MessageAudio from '~/components/Chat/Messages/MessageAudio';
import MessageUsage from '~/components/Chat/Input/TokenUsage/Turn';
import { useAssistantsMapContext } from './AssistantsMapContext';
import { useFileMapContext } from '~/Providers/FileMapContext';
import { useScreenshot } from '~/hooks/ScreenshotContext';
import { useAgentsMapContext } from './AgentsMapContext';
import useClockFormat from '~/hooks/useClockFormat';
import { autoScrollAtom } from '~/store/autoScroll';
import { useShareContext } from './ShareContext';
import store from '~/store';

function useAppForkPreferences(): ForkPreferences {
  const [option, setOption] = useRecoilState(store.forkSetting);
  const [splitAtTarget, setSplitAtTarget] = useRecoilState(store.splitAtTarget);
  const [, setRememberOption] = useRecoilState(store.rememberDefaultFork);
  return useMemo(
    () => ({
      option,
      setOption,
      splitAtTarget,
      setSplitAtTarget,
      /** Direct one-click "分支对话" inside the message `...` menu without nested fork dialog. */
      rememberOption: true,
      setRememberOption,
    }),
    [option, setOption, splitAtTarget, setSplitAtTarget, setRememberOption],
  );
}

/**
 * Opens an isolated, stateless branch conversation anchored strictly to the clicked message node.
 * Never mutates the source conversation; re-entering from the same node always starts fresh.
 */
function useAppForkConversation(): ForkConversation {
  const queryClient = useQueryClient();
  const setBranchSession = useSetAtom(branchSessionAtom);
  const { getMessages } = useOptionalMessagesOperations();
  const activeConversation = useRecoilValue(store.conversationByIndex(0));

  return useCallback<ForkConversation>(
    (request, next) => {
      try {
        const cachedMessages = queryClient.getQueryData<TMessage[]>([
          QueryKeys.messages,
          request.conversationId,
        ]);
        const liveMessages = getMessages?.();
        const sourceMessages =
          (Array.isArray(liveMessages) && liveMessages.length > 0 ? liveMessages : cachedMessages) ??
          [];

        const snapshotMessages = buildSnapshotUpToMessage(sourceMessages, request.messageId);
        const cachedConvo = queryClient.getQueryData<TConversation>([
          QueryKeys.conversation,
          request.conversationId,
        ]);
        const sourceTitle =
          activeConversation?.conversationId === request.conversationId
            ? activeConversation?.title || cachedConvo?.title || '原对话'
            : cachedConvo?.title || '原对话';

        setBranchSession({
          sessionId: `branch-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
          sourceConversationId: request.conversationId,
          sourceTitle,
          anchorMessageId: request.messageId,
          snapshotMessages,
        });
        next.onSuccess();
      } catch (error) {
        next.onError(error);
      }
    },
    [queryClient, setBranchSession, getMessages, activeConversation],
  );
}

function useAppMessageCopy({ message, searchResults, variant }: MessageCopyInput): MessageCopy {
  const clipboardSource = useMemo(() => getMessageClipboardSource(message), [message]);
  const copyToClipboard = useCopyMessageToClipboard({
    ...clipboardSource,
    searchResults,
    variant: clipboardSource.variant ?? variant,
  });
  const canCopy = useMemo(
    () => hasCopyableText({ ...clipboardSource, searchResults }),
    [clipboardSource, searchResults],
  );
  return { copyToClipboard, canCopy };
}

function useAppGetMessages(): () => TMessage[] | undefined {
  return useOptionalMessagesOperations().getMessages;
}

const coveredMessages = new WeakMap<TMessage[], Set<string>>();

function useIsCompactionCovered(conversationId: string | null | undefined, messageId: string) {
  const select = useCallback(
    (rows: TMessage[]) => {
      let covered = coveredMessages.get(rows);
      if (!covered) {
        covered = coveredByCompaction(rows);
        coveredMessages.set(rows, covered);
      }
      return covered.has(messageId);
    },
    [messageId],
  );
  return useCachedMessages(conversationId ?? '', select).data === true;
}

function useAppConversationMessages(
  conversationId: string | null | undefined,
): TMessage[] | undefined {
  return useCachedMessages(conversationId ?? '').data;
}

function useAppAssistant(
  endpoint: string | null | undefined,
  model: string | null | undefined,
): Assistant | undefined {
  const map = useAssistantsMapContext();
  return map?.[endpoint ?? '']?.[model ?? ''];
}

function useAppMessageFeedback(conversationId: string, messageId: string): MessageFeedbackWrite {
  const { mutate } = useUpdateFeedbackMutation(conversationId, messageId);
  return mutate;
}

function useAppHasPendingTurn(conversationId: string): boolean {
  return useAtomValue(revealedQueuedTurnFamily(conversationId)) != null;
}

/** Read-aloud follows the viewer's text-to-speech setting; off, the row draws no control. */
function AppMessageAudio(props: MessageAudioProps) {
  const textToSpeech = useRecoilValue<boolean>(store.textToSpeech);
  if (!textToSpeech) {
    return null;
  }
  return <MessageAudio {...props} />;
}

/** What the message list reads from the app: the viewer's clock format and fork defaults, the
 *  fork request, the rich-text copy, its auto-scroll preference, screenshot and seen reporting, the thread's
 *  file map, and the row pieces that still live here: the message body, wake-up card, owner's text, step
 *  limit notice, author header and the subagent activity group. Registered as the default when this module loads, so rows read it on every route, the
 *  shared view included. */
/** The endpoints config the message icons read; a public share link has none to fetch. */
function useEndpointsConfig() {
  const { isSharedConvo } = useShareContext();
  return useGetEndpointsQuery({ enabled: isSharedConvo !== true }).data;
}

export const appMessagesHost: MessagesHost = {
  renderDeleteDialog: (props) => <DeleteDialog {...props} />,
  useHour12: useClockFormat,
  useForkPreferences: useAppForkPreferences,
  useForkConversation: useAppForkConversation,
  useMessageCopy: useAppMessageCopy,
  useGetMessages: useAppGetMessages,
  useHasPendingTurn: useAppHasPendingTurn,
  useConversationMessages: useAppConversationMessages,
  useIsCompactionCovered,
  useAssistant: useAppAssistant,
  useGetAddedConvo,
  useStreamedAttachments,
  useMessageFeedback: useAppMessageFeedback,
  renderMessageAudio: (props) => <AppMessageAudio {...props} />,
  renderMessageUsage: (props) => <MessageUsage {...props} />,
  useScreenshotTarget: () => useScreenshot().screenshotTargetRef,
  useAutoScroll: () => useAtomValue(autoScrollAtom),
  useSeenSource: useConversationSeenSource,
  useEndpointsConfig,
  useMaximizeChatSpace: () => useRecoilValue(store.maximizeChatSpace),
  useFlatThread: () => FLAT_THREAD,
  useHideSelectedAuthor,
  useSelectedSender,
  useAgentsMap: useAgentsMapContext,
  renderMessageEditor: (props) => <EditMessage {...props} />,
  renderPrivateText: (props) => <PrivateText {...props} />,
  renderEventSubscription: (props) => <EventSubscription {...props} />,
  renderActivity: (props) => <EventSubagentActivityGroup {...props} />,
  useFileMap: useFileMapContext,
};

setDefaultMessagesHost(appMessagesHost);
