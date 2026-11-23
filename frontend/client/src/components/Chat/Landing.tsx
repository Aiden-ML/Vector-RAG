import { useMemo, useCallback, useState, useEffect, useRef } from 'react';
import { HatGlasses } from 'lucide-react';
import { easings } from '@react-spring/web';
import { EModelEndpoint } from 'librechat-data-provider';
import { BirthdayIcon, TooltipAnchor, SplitText, useRemScale } from '@librechat/client';
import { useChatContext, useAgentsMapContext, useAssistantsMapContext } from '~/Providers';
import AgentContact, { resolveAgentContact } from '~/components/Agents/AgentContact';
import Description, { isHtmlDescription } from '~/components/ui/Description';
import { useGetEndpointsQuery, useGetStartupConfig } from '~/data-provider';
import { getIconEndpoint, getEntity, getModelSpec } from '~/utils';
import { useLocalize, useAuthContext, useGreeting } from '~/hooks';
import { useChatSettings } from '~/Providers/ChatSettingsContext';
import ConvoIcon from '~/components/Endpoints/ConvoIcon';
import VectorOrbIcon from '~/components/VectorOrbIcon';
import { announceGreetingSettled } from './welcome';

const containerClassName =
  'relative flex h-full items-center justify-center rounded-full bg-presentation text-text-primary';

/** Stable references: fresh literals re-initialized SplitText's springs and
 * re-rendered every grapheme span on each Landing render. */
const greetingAnimationFrom = { opacity: 0, transform: 'translate3d(0,50px,0)' };
const greetingAnimationTo = { opacity: 1, transform: 'translate3d(0,0,0)' };

function getTextSizeClass(text: string | undefined | null) {
  if (!text) {
    return 'text-xl sm:text-2xl';
  }

  if (text.length < 56) {
    return 'text-2xl sm:text-4xl';
  }

  if (text.length < 70) {
    return 'text-xl sm:text-2xl';
  }

  return 'text-lg sm:text-base';
}

function getConciseGreetingParts(userName?: string | null): { salutation: string; name: string } {
  const hour = new Date().getHours();
  let salutation = '夜深了';
  if (hour >= 5 && hour < 9) {
    salutation = '早上好';
  } else if (hour >= 9 && hour < 12) {
    salutation = '上午好';
  } else if (hour >= 12 && hour < 14) {
    salutation = '中午好';
  } else if (hour >= 14 && hour < 18) {
    salutation = '下午好';
  } else if (hour >= 18 && hour < 23) {
    salutation = '晚上好';
  }
  return { salutation, name: userName?.trim() ?? '' };
}

export default function Landing({ centerFormOnLanding }: { centerFormOnLanding: boolean }) {
  const { conversation } = useChatContext();
  const agentsMap = useAgentsMapContext();
  const assistantMap = useAssistantsMapContext();
  const { data: startupConfig } = useGetStartupConfig();
  const { data: endpointsConfig } = useGetEndpointsQuery();
  const { user } = useAuthContext();
  const localize = useLocalize();
  const remScale = useRemScale();
  const { isTemporary } = useChatSettings();

  const [textHasMultipleLines, setTextHasMultipleLines] = useState(false);
  const [lineCount, setLineCount] = useState(1);
  const [contentHeight, setContentHeight] = useState(0);
  const contentRef = useRef<HTMLDivElement>(null);

  const endpointType = useMemo(() => {
    let ep = conversation?.endpoint ?? '';
    if (ep === EModelEndpoint.azureOpenAI) {
      ep = EModelEndpoint.openAI;
    }
    return getIconEndpoint({
      endpointsConfig,
      iconURL: conversation?.iconURL,
      endpoint: ep,
    });
  }, [conversation?.endpoint, conversation?.iconURL, endpointsConfig]);

  const { entity, isAgent } = getEntity({
    endpoint: endpointType,
    agentsMap,
    assistantMap,
    agent_id: conversation?.agent_id,
    assistant_id: conversation?.assistant_id,
  });

  const modelSpec = useMemo(
    () => getModelSpec({ specName: conversation?.spec, startupConfig }),
    [conversation?.spec, startupConfig],
  );

  const brandedSpecLabel = modelSpec?.showOnLanding ? modelSpec.label : '';
  const brandedSpecDescription = (modelSpec?.showOnLanding && modelSpec.description) || '';
  const isGreetingHeading = startupConfig?.interface?.landingHeading === 'greeting';
  /** Greeting mode drops the entity icon: the header selector already shows it. */
  const showIcon = isTemporary || !isGreetingHeading;
  const name = isTemporary || isGreetingHeading ? '' : (entity?.name ?? brandedSpecLabel);
  const description = isTemporary
    ? localize('com_ui_temporary_description')
    : ((entity?.description || brandedSpecDescription || conversation?.greeting) ?? '');
  const descriptionIsHTML = isHtmlDescription(description);
  const selectedAgent =
    isAgent && conversation?.agent_id != null ? agentsMap?.[conversation.agent_id] : undefined;

  const customWelcome =
    typeof startupConfig?.interface?.customWelcome === 'string'
      ? startupConfig.interface.customWelcome
      : undefined;

  const scheduledGreeting = useGreeting(user?.name);

  /** The greeting animates a grapheme at a time; when the last one settles the
   * screen comes alive from that character (the composer takes focus, and a
   * welcome backdrop can answer) instead of the title simply stopping. Once per
   * visit: the title remounts when its text changes, such as an agent's name
   * arriving after the time-based greeting has settled, and the screen has
   * already come alive by then. */
  const settledAnnounced = useRef(false);
  const handleTitleSettled = useCallback(() => {
    if (settledAnnounced.current) {
      return;
    }
    const graphemes = contentRef.current?.querySelectorAll<HTMLElement>(
      '.split-parent .will-change-transform',
    );
    const lastGrapheme = graphemes?.[graphemes.length - 1];
    if (!lastGrapheme) {
      return;
    }
    settledAnnounced.current = true;
    const { left, top, width, height } = lastGrapheme.getBoundingClientRect();
    announceGreetingSettled(left + width / 2, top + height / 2);
  }, []);

  const handleLineCountChange = useCallback((count: number) => {
    setTextHasMultipleLines(count > 1);
    setLineCount(count);
  }, []);

  useEffect(() => {
    if (contentRef.current) {
      setContentHeight(contentRef.current.offsetHeight);
    }
  }, [lineCount, description, selectedAgent, remScale]);

  const getDynamicMargin = useMemo(() => {
    let margin = 'mb-0';

    if (lineCount > 2 || (description && description.length > 100)) {
      margin = 'mb-10';
    } else if (lineCount > 1 || (description && description.length > 0)) {
      margin = 'mb-6';
    } else if (textHasMultipleLines) {
      margin = 'mb-4';
    }

    if (contentHeight > 200) {
      margin = 'mb-16';
    } else if (contentHeight > 150) {
      margin = 'mb-12';
    }

    return margin;
  }, [lineCount, description, textHasMultipleLines, contentHeight]);

  const resolvedWelcome =
    customWelcome != null && user?.name
      ? customWelcome.replace(/{{user.name}}/g, user.name)
      : customWelcome;

  const greetingText = isTemporary
    ? localize('com_ui_temporary')
    : (resolvedWelcome ?? scheduledGreeting);

  const greetingParts = useMemo(
    () => getConciseGreetingParts(user?.name ?? user?.username),
    [user?.name, user?.username],
  );

  return (
    <div
      className={`flex h-full transform-gpu flex-col items-center justify-center pb-14 transition-all duration-200 ${centerFormOnLanding ? 'max-h-full sm:max-h-0' : 'max-h-full'} ${getDynamicMargin}`}
    >
      <div ref={contentRef} className="flex flex-col items-center gap-0 p-2">
        {isTemporary ? (
          <>
            <div className="mb-3 flex items-center justify-center">
              <div className="avatar-stroke size-12 rounded-full dark:after:shadow-none">
                <div className={containerClassName}>
                  <HatGlasses className="text-text-primary h-2/3 w-2/3" aria-hidden="true" />
                </div>
              </div>
            </div>
            <SplitText
              key={`split-text-temp-${greetingText}`}
              text={greetingText}
              className={`${getTextSizeClass(greetingText)} text-text-primary font-medium`}
              delay={40}
              textAlign="center"
              animationFrom={greetingAnimationFrom}
              animationTo={greetingAnimationTo}
              easing={easings.easeOutCubic}
              threshold={0}
              rootMargin="0px"
              onLineCountChange={handleLineCountChange}
              onLetterAnimationComplete={handleTitleSettled}
            />
            <Description
              allowMedia
              description={description}
              className="animate-fadeIn text-text-secondary mt-3 max-w-md text-center text-sm font-normal"
            />
          </>
        ) : (
          <div className="flex flex-col items-center text-center">
            <div className="relative mb-5 flex items-center justify-center">
              <VectorOrbIcon className="h-24 w-24" />
              {startupConfig?.showBirthdayIcon && (
                <TooltipAnchor
                  className="absolute -end-2 -top-1"
                  description={localize('com_ui_happy_birthday')}
                  aria-label={localize('com_ui_happy_birthday')}
                >
                  <BirthdayIcon />
                </TooltipAnchor>
              )}
            </div>
            <h1
              data-testid="landing-greeting-heading"
              className="animate-fadeIn text-text-primary text-[1.75rem] font-normal tracking-[0.01em] leading-snug sm:text-[2.1rem]"
            >
              {greetingParts.name
                ? `${greetingParts.salutation}！${greetingParts.name}`
                : `${greetingParts.salutation}！`}
            </h1>
            <p
              data-testid="landing-slogan-subtitle"
              className="animate-fadeIn text-text-secondary/80 mt-2.5 flex items-center justify-center gap-[1.85em] text-[13px] font-normal tracking-[0.12em] sm:text-sm"
            >
              <span>做你所想</span>
              <span>如你所愿</span>
            </p>
            {!isTemporary && resolveAgentContact(selectedAgent) != null && (
              <AgentContact
                agent={selectedAgent}
                className="animate-fadeIn mt-2 max-w-md justify-center text-center text-sm"
              />
            )}
          </div>
        )}
      </div>
    </div>
  );
}
