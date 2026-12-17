import { memo, useEffect, useMemo } from 'react';
import { useAtom, useAtomValue } from 'jotai';
import { useRecoilValue } from 'recoil';
import { useForm } from 'react-hook-form';
import { useLocation, useParams } from 'react-router-dom';
import { Constants } from 'librechat-data-provider';
import { ChatScreen, QueuedTurnPortalProvider } from '@librechat/chat/components';
import {
  submissionByIndex,
  ChatSessionProvider,
  useScrollbarGutterSeed,
  useChatSessionMessages,
  ComposerRestoreProvider,
  pendingApprovalActionFamily,
} from '@librechat/chat/react';
import type { TChatProject, TSubmission } from 'librechat-data-provider';
import type { ChatFormValues } from '~/common';
import { AddedChatContext, ChatFormProvider, useChatContext, useFileMapContext } from '~/Providers';
import { AssistantsMapContext, useAssistantsMapContext } from '~/Providers/AssistantsMapContext';
import { AgentsMapContext, useAgentsMapContext } from '~/Providers/AgentsMapContext';
import { ComposerPreferencesContext } from '~/Providers/ComposerPreferencesContext';
import Footer, { useLandingFooter, useConfiguredFooter } from './Footer';
import { ConversationFilesProvider } from '~/Providers/MediaContext';
import { useChatSettings } from '~/Providers/ChatSettingsContext';
import ApprovalProvider from './Messages/Content/ApprovalContext';
import { preloadMessages, renderMessages } from './Messages/load';
import ConversationStarters from './Input/ConversationStarters';
import ProjectBadge from '~/components/Projects/ProjectBadge';
import { OwnerTextProvider } from './Messages/PrivateText';
import { TargetContext } from '~/Providers/TargetContext';
import PlaygroundHost from './Playground/Host';
import BranchChatView from './BranchChat/BranchChatView';
import { branchSessionAtom } from './BranchChat/state';
import useTarget from '~/hooks/Chat/target';
import { VectorOriginal } from './VectorOriginal';
import useVectorChat from '~/hooks/Chat/useVectorChat';
import useVectorModels from '~/components/Nav/SettingsTabs/Models/useVectorModels';
import { useAddedResponse } from '~/hooks';
import Presentation from './Presentation';
import WelcomeBackdrop from './Backdrop';
import ChatForm from './Input/ChatForm';
import { TraceSurface } from './Trace';
import Lia from '~/components/Lia';
import Watching from './Watching';
import AskHost from './AskHost';
import Landing from './Landing';
import Header from './Header';
import store from '~/store';

type ChatViewProps = {
  index?: number;
  project?: TChatProject;
  /** The route is loading another conversation, or failed to. */
  routePending?: boolean;
  historyReady?: boolean;
};

/**
 * The generic disclaimer and the policy links are the welcome screen's, where the deployment
 * places them; a deployment's own footer stays with the conversation that always showed it.
 */
function renderFooter(placement: 'full' | 'composer' | 'band') {
  if (placement === 'band') {
    return <Footer configuredOnly />;
  }
  if (placement === 'composer') {
    return (
      <Footer className="text-text-muted hidden flex-wrap items-center justify-center gap-2 px-2 pb-2 text-center text-xs sm:flex" />
    );
  }
  return <Footer />;
}

function warmMessages() {
  preloadMessages().catch(() => undefined);
}

type ChatViewScreenProps = Required<Pick<ChatViewProps, 'index' | 'routePending'>> &
  Pick<ChatViewProps, 'project'> & {
    conversationId?: string;
    fileMap: ReturnType<typeof useFileMapContext>;
    isSubmitting: boolean;
    enterToSend: boolean;
    autoSendText: number;
    speechSettingsInitialized: boolean;
    centerFormOnLanding: boolean;
    landingFooter: ReturnType<typeof useLandingFooter>;
    configuredFooter: ReturnType<typeof useConfiguredFooter>;
    submission: TSubmission | null;
  };

/**
 * The pane's screen, which is what the session's messages are drawn in. It subscribes to them
 * itself and is the one thing under the pane's providers that does, so while a reply streams it
 * re-renders with every frame and the providers around it do not.
 */
function ChatViewScreen({
  index,
  project,
  routePending,
  conversationId,
  fileMap,
  isSubmitting,
  enterToSend,
  autoSendText,
  speechSettingsInitialized,
  centerFormOnLanding,
  landingFooter,
  configuredFooter,
  submission,
  vectorChat,
}: ChatViewScreenProps & { vectorChat?: ReturnType<typeof useVectorChat> }) {
  const session = useChatSessionMessages(conversationId, index);
  const messages = vectorChat?.messages ?? session.messages;
  const isLoading = vectorChat?.restoring ?? session.isLoading;
  const [branchSession, setBranchSession] = useAtom(branchSessionAtom);

  // Automatically discard ephemeral branch session when switching to a different conversation
  useEffect(() => {
    if (branchSession && branchSession.sourceConversationId !== conversationId) {
      setBranchSession(null);
    }
  }, [branchSession, conversationId, setBranchSession]);

  return (
    <div className="relative flex h-full min-h-0 w-full flex-1 flex-col">
      <ChatScreen
        index={index}
        conversationId={conversationId}
        messages={messages}
        fileMap={fileMap}
        isLoading={isLoading}
        project={project}
        landingFooter={landingFooter}
        configuredFooter={configuredFooter}
        renderHeader={({ parentConversationId, readOnly }) => (
          <Header parentConversationId={parentConversationId} readOnly={readOnly} />
        )}
        renderBadge={(projectId) => <ProjectBadge projectId={projectId} />}
        renderMessages={vectorChat ? (props) => <VectorOriginal>{renderMessages(props)}</VectorOriginal> : renderMessages}
        landing={<Landing centerFormOnLanding={centerFormOnLanding} />}
        renderColumn={(column, { isLanding }) => (
          <OwnerTextProvider
            messages={messages}
            conversationId={conversationId}
            isSubmitting={isSubmitting}
          >
            {/* The welcome screen only, behind its column: a theme's backdrop covers the
                greeting and the composer together and goes with them on the first message. It
                paints nothing unless the theme asks and the build registers one. */}
            {isLanding && <WelcomeBackdrop />}
            <ConversationFilesProvider messages={messages}>{column}</ConversationFilesProvider>
          </OwnerTextProvider>
        )}
        starters={<ConversationStarters />}
        renderComposer={({ isLanding, footerBelow, project: composerProject, placeholder }) => (
          /* Typing a first message is the cue that the list is next. */
          <div className="contents" onFocusCapture={warmMessages}>
            {!isLanding && <Watching conversationId={conversationId} isSubmitting={isSubmitting} />}
            {vectorChat?.error && (
              <p role="alert" className="text-text-secondary mx-auto w-full max-w-3xl px-5 py-2 text-sm">
                {vectorChat.error}
              </p>
            )}
            {vectorChat?.approval && (
              <section aria-label="工具调用审批" className="border-border-light mx-auto w-full max-w-3xl rounded-lg border p-3 text-sm">
                <p>Agent 请求执行以下工具</p>
                {vectorChat.approval.tools.map((tool) => (
                  <div key={tool.tool_call_id}>
                    <strong>{tool.tool_name}</strong>
                    <pre className="max-h-32 overflow-auto whitespace-pre-wrap">
                      {JSON.stringify(tool.arguments, null, 2)}
                    </pre>
                  </div>
                ))}
                <button type="button" disabled={vectorChat.running} onClick={() => void vectorChat.decide(true)}>
                  批准并继续
                </button>
                <button type="button" className="ml-3" disabled={vectorChat.running} onClick={() => void vectorChat.decide(false)}>
                  拒绝执行
                </button>
              </section>
            )}
            <ChatForm
              index={index}
              routePending={routePending}
              placeholder={placeholder}
              project={composerProject}
              isLandingPage={isLanding}
              enterToSend={enterToSend}
              autoSendText={autoSendText}
              speechSettingsInitialized={speechSettingsInitialized}
              footerBelow={footerBelow}
              centerFormOnLanding={centerFormOnLanding}
            />
          </div>
        )}
        renderFooter={renderFooter}
        renderMascot={(bandRef, landing) => (
          <Lia bandRef={bandRef} landing={landing} submission={submission} />
        )}
      />
      {branchSession != null && (
        <BranchChatView
          key={branchSession.sessionId}
          session={branchSession}
          onExit={() => setBranchSession(null)}
        />
      )}
    </div>
  );
}

function ChatViewPane({
  index = 0,
  project,
  routePending = false,
  conversationId,
}: ChatViewProps & {
  conversationId?: string;
}) {
  const rootSubmission = useAtomValue(submissionByIndex(index));
  const { saveDrafts, isTemporary } = useChatSettings();
  const enterToSend = useRecoilValue(store.enterToSend);
  const autoSendText = useRecoilValue(store.autoSendText);
  const modularChat = useRecoilValue(store.modularChat);
  const speechSettingsInitialized = useRecoilValue(store.speechSettingsInitialized);
  const centerFormOnLanding = useRecoilValue(store.centerFormOnLanding);
  const speechToText = useRecoilValue(store.speechToText);
  const textToSpeech = useRecoilValue(store.textToSpeech);
  const automaticPlayback = useRecoilValue(store.automaticPlayback);
  const maximizeChatSpace = useRecoilValue(store.maximizeChatSpace);
  const slashCommand = useRecoilValue(store.slashCommand);
  const atCommand = useRecoilValue(store.atCommand);
  const pendingAction = useAtomValue(
    pendingApprovalActionFamily(conversationId ?? Constants.NEW_CONVO),
  );

  /** A routed conversation shows its messages as soon as they arrive, so the list's code
   *  loads alongside them instead of after. */
  const routedConversation = conversationId != null && conversationId !== Constants.NEW_CONVO;
  useEffect(() => {
    if (routedConversation) {
      preloadMessages().catch(() => undefined);
    }
  }, [routedConversation]);

  /** The welcome screen reserves the message column's scrollbar band before any
   *  column exists to measure it (see the column classes in `ChatPane`). */
  useScrollbarGutterSeed();

  /** A conversation carries a footer only for configured content, and the
   *  composer's clearance has to account for the bar when it does, including
   *  before the config answers, so a cold load does not jump. */
  const configuredFooter = useConfiguredFooter();
  const landingFooter = useLandingFooter();

  const methods = useForm<ChatFormValues>({
    defaultValues: { text: '' },
  });
  const composerPreferences = useMemo(
    () => ({
      enterToSend,
      autoSendText,
      speechSettingsInitialized,
      modularChat,
      speechToText,
      textToSpeech,
      automaticPlayback,
      maximizeChatSpace,
      slashCommand,
      atCommand,
    }),
    [
      enterToSend,
      autoSendText,
      speechSettingsInitialized,
      modularChat,
      speechToText,
      textToSpeech,
      automaticPlayback,
      maximizeChatSpace,
      slashCommand,
      atCommand,
    ],
  );

  const fileMap = useFileMapContext();
  const chat = useChatContext();
  const target = useTarget(chat.conversation, chat.setConversation);
  const agentsMap = useAgentsMapContext();
  const assistantsMap = useAssistantsMapContext();
  const selectedAgents = useMemo(() => {
    const agent = target.agent;
    if (!agent) {
      return agentsMap;
    }
    // Keep chat metadata already authorized by the catalog, such as the agent's skill scope.
    return { ...agentsMap, [agent.id]: { ...agentsMap?.[agent.id], ...agent } };
  }, [agentsMap, target.agent]);
  const selectedAssistants = useMemo(
    () =>
      target.assistant && chat.conversation?.endpoint
        ? {
            ...assistantsMap,
            [chat.conversation.endpoint]: {
              ...assistantsMap?.[chat.conversation.endpoint],
              [target.assistant.id]: target.assistant,
            },
          }
        : assistantsMap,
    [assistantsMap, target.assistant, chat.conversation?.endpoint],
  );
  const addedChatHelpers = useAddedResponse();
  const addedTarget = useTarget(addedChatHelpers.conversation, addedChatHelpers.setConversation);
  const {
    data: models,
    isLoading: modelsLoading,
    isSuccess: modelsLoaded,
    isError: modelsFailed,
    refetch: refetchModels,
  } = useVectorModels();
  const { search } = useLocation();
  const params = new URLSearchParams(search);
  const isVectorSession = params.has('vectorSession') || params.has('vectorDraft');
  // Vector can answer in an empty project, but its API cannot apply project instructions or files.
  const projectId = params.get('projectId') ?? chat.conversation?.chatProjectId;
  const projectResolved = !projectId || project?._id === projectId;
  const needsProjectContext = Boolean(
    project?.hasInstructions || project?.instructions?.trim() || project?.fileCount || project?.file_ids?.length,
  );
  const canUseVector =
    index === 0 && projectResolved && !needsProjectContext && !isTemporary && !routePending && !routedConversation &&
    !addedChatHelpers.conversation && !target.denied && !target.missing &&
    !chat.conversation?.spec && !chat.conversation?.agent_id && !chat.conversation?.assistant_id;
  const vectorModel = canUseVector && (isVectorSession || !target.ready)
    ? models?.find((model) => model.isDefault)
    : undefined;
  const needsDefaultVectorModel =
    canUseVector && !target.ready && modelsLoaded && !vectorModel;
  const vectorChat = useVectorChat(vectorModel?.modelName, project?._id);
  const readiness = useMemo(
    () => ({
      ready: vectorModel
        ? !vectorChat.approval && !vectorChat.restoring
        : target.ready && (addedChatHelpers.conversation == null || addedTarget.ready),
      pending: vectorModel
        ? false
        : target.pending || (canUseVector && modelsLoading) || (addedChatHelpers.conversation != null && addedTarget.pending),
      failed: vectorModel || needsDefaultVectorModel || (canUseVector && modelsLoading)
        ? false
        : target.failed || (addedChatHelpers.conversation != null && addedTarget.failed),
      sendVectorMessage: vectorModel ? vectorChat.send : undefined,
      vectorMessages: vectorModel ? vectorChat.messages : undefined,
      rerunVector: vectorModel ? vectorChat.rerun : undefined,
      vectorDraftId: vectorModel
        ? params.get('vectorSession') ?? params.get('vectorDraft') ?? projectId ?? undefined
        : undefined,
      stopVectorMessage: vectorModel ? vectorChat.stop : undefined,
      isVectorRunning: !!vectorModel && vectorChat.running,
      needsDefaultVectorModel,
      vectorTargetError:
        canUseVector && !target.ready && modelsFailed
          ? '模型配置加载失败，请重试。如登录已过期，请重新登录。'
          : undefined,
      denied: target.denied || (addedChatHelpers.conversation != null && addedTarget.denied),
      missing: target.missing || (addedChatHelpers.conversation != null && addedTarget.missing),
      retry: () => {
        target.retry();
        if (canUseVector) void refetchModels();
        if (addedChatHelpers.conversation) addedTarget.retry();
      },
    }),
    [search, projectId, target, addedTarget, addedChatHelpers.conversation, canUseVector, modelsLoading, modelsFailed, needsDefaultVectorModel, refetchModels, vectorModel, vectorChat],
  );

  return (
    <TargetContext.Provider value={readiness}>
      <AgentsMapContext.Provider value={selectedAgents}>
        <AssistantsMapContext.Provider value={selectedAssistants}>
          <AskHost saveDrafts={saveDrafts}>
            <ChatFormProvider {...methods}>
              <ComposerRestoreProvider>
                <QueuedTurnPortalProvider>
                  <AddedChatContext.Provider value={addedChatHelpers}>
                    <ApprovalProvider pendingAction={pendingAction}>
                      <ComposerPreferencesContext.Provider value={composerPreferences}>
                        <Presentation routePending={routePending}>
                          <TraceSurface conversationId={conversationId}>
                            <ChatViewScreen
                              index={index}
                              project={project}
                              routePending={routePending}
                              conversationId={conversationId}
                              fileMap={fileMap}
                              isSubmitting={chat.isSubmitting || vectorChat.running}
                              enterToSend={enterToSend}
                              autoSendText={autoSendText}
                              speechSettingsInitialized={speechSettingsInitialized}
                              centerFormOnLanding={centerFormOnLanding}
                              landingFooter={landingFooter}
                              configuredFooter={configuredFooter}
                              submission={rootSubmission}
                              vectorChat={vectorModel ? vectorChat : undefined}
                            />
                          </TraceSurface>
                        </Presentation>
                      </ComposerPreferencesContext.Provider>
                    </ApprovalProvider>
                  </AddedChatContext.Provider>
                </QueuedTurnPortalProvider>
              </ComposerRestoreProvider>
            </ChatFormProvider>
          </AskHost>
        </AssistantsMapContext.Provider>
      </AgentsMapContext.Provider>
    </TargetContext.Provider>
  );
}

function ChatView(props: ChatViewProps) {
  const { index = 0, historyReady = true } = props;
  const { conversationId = Constants.NEW_CONVO } = useParams();
  const { key } = useLocation();

  return (
    <ChatSessionProvider index={index} conversationId={conversationId} historyReady={historyReady}>
      <PlaygroundHost conversationId={conversationId}>
        <ChatViewPane key={conversationId === Constants.NEW_CONVO ? key : undefined} {...props} conversationId={conversationId} />
      </PlaygroundHost>
    </ChatSessionProvider>
  );
}

export default memo(ChatView);
