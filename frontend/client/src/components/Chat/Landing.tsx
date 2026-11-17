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

const ORB_BASE_TILT_DEG = -16.9;

interface OrbTrackSegment {
  start: number;
  length: number;
  accent?: boolean;
}

interface OrbTrackSpec {
  y: number;
  height: number;
  minX: number;
  maxX: number;
  restAccent?: boolean;
  period: number;
  speed: number;
  initialOffset: number;
  segments: OrbTrackSegment[];
}

/**
 * 5 fixed parallel diagonal tracks (-16.9 deg) forming the Vector orb silhouette.
 * At rest, the 5 solid bars match RAG-logo-dark.svg / RAG-logo-light.svg.
 * On hover, staggered capsules (solid + broken dashed segments, with cross-track
 * cyan/blue highlights) flow continuously along each track from bottom-left -> top-right.
 */
const ORB_TRACKS: OrbTrackSpec[] = [
  {
    y: 26.0,
    height: 6.0,
    minX: 39.5,
    maxX: 67.5,
    period: 94,
    speed: 36,
    initialOffset: 12,
    segments: [
      { start: 0, length: 18 },
      { start: 28, length: 11, accent: true },
      { start: 50, length: 24 },
    ],
  },
  {
    y: 37.6,
    height: 6.0,
    minX: 26.5,
    maxX: 81.0,
    period: 124,
    speed: 45,
    initialOffset: 42,
    segments: [
      { start: 0, length: 34 },
      { start: 44, length: 14, accent: true },
      { start: 68, length: 36 },
    ],
  },
  {
    y: 50.0,
    height: 7.5,
    minX: 18.0,
    maxX: 84.0,
    restAccent: true,
    period: 136,
    speed: 52,
    initialOffset: 18,
    segments: [
      { start: 0, length: 50, accent: true },
      { start: 62, length: 16 },
      { start: 88, length: 30 },
    ],
  },
  {
    y: 62.5,
    height: 6.0,
    minX: 19.0,
    maxX: 74.5,
    period: 118,
    speed: 42,
    initialOffset: 74,
    segments: [
      { start: 0, length: 15 },
      { start: 25, length: 34, accent: true },
      { start: 70, length: 28 },
    ],
  },
  {
    y: 74.2,
    height: 6.0,
    minX: 30.0,
    maxX: 60.5,
    period: 98,
    speed: 38,
    initialOffset: 54,
    segments: [
      { start: 0, length: 22, accent: true },
      { start: 32, length: 12 },
      { start: 56, length: 24 },
    ],
  },
];

function VectorOrbIcon({ className }: { className?: string }) {
  const restLayerRef = useRef<SVGGElement>(null);
  const flowLayerRef = useRef<SVGGElement>(null);
  const flowRectsRef = useRef<(SVGRectElement | null)[][]>(
    ORB_TRACKS.map((t) => t.segments.map(() => null)),
  );
  const rafIdRef = useRef<number | null>(null);

  const animRef = useRef({
    hovered: false,
    hoverBlend: 0,
    offsets: ORB_TRACKS.map((t) => t.initialOffset),
    lastTime: 0,
  });

  const paintFlow = useCallback(() => {
    const state = animRef.current;
    const blend = state.hoverBlend;

    if (restLayerRef.current) {
      restLayerRef.current.setAttribute('opacity', Math.max(0, 1 - blend).toFixed(3));
    }
    if (flowLayerRef.current) {
      flowLayerRef.current.setAttribute('opacity', Math.min(1, blend).toFixed(3));
    }

    if (blend <= 0.001) {
      return;
    }

    for (let tIdx = 0; tIdx < ORB_TRACKS.length; tIdx++) {
      const track = ORB_TRACKS[tIdx];
      const trackOffset = state.offsets[tIdx];
      const trackRects = flowRectsRef.current[tIdx];

      for (let sIdx = 0; sIdx < track.segments.length; sIdx++) {
        const seg = track.segments[sIdx];
        const rect = trackRects[sIdx];
        if (!rect) continue;

        // Wrap strictly left -> right inside the rotated frame (= bottom-left -> top-right)
        const rel = ((seg.start + trackOffset) % track.period + track.period) % track.period;
        // Map periodic space so segments enter smoothly from minX - seg.length and exit past maxX
        const segStart = track.minX - seg.length + rel;
        const segEnd = segStart + seg.length;

        const visStart = Math.max(track.minX, segStart);
        const visEnd = Math.min(track.maxX, segEnd);
        const visWidth = visEnd - visStart;

        if (visWidth <= 1.2) {
          rect.setAttribute('visibility', 'hidden');
          continue;
        }

        const r = Math.min(track.height / 2, visWidth / 2);
        const edgeFade = Math.min(1, visWidth / Math.min(8, seg.length));

        rect.setAttribute('visibility', 'visible');
        rect.setAttribute('x', visStart.toFixed(2));
        rect.setAttribute('y', (track.y - track.height / 2).toFixed(2));
        rect.setAttribute('width', visWidth.toFixed(2));
        rect.setAttribute('height', track.height.toFixed(2));
        rect.setAttribute('rx', r.toFixed(2));
        rect.setAttribute('ry', r.toFixed(2));
        rect.setAttribute('opacity', edgeFade.toFixed(3));
      }
    }
  }, []);

  const ensureLoop = useCallback(() => {
    if (rafIdRef.current !== null) return;
    const prefersReducedMotion =
      typeof window !== 'undefined' &&
      window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (prefersReducedMotion) return;

    animRef.current.lastTime = performance.now();

    const tick = (now: number) => {
      const state = animRef.current;
      const dt = Math.min((now - state.lastTime) / 1000, 0.05);
      state.lastTime = now;

      const targetBlend = state.hovered ? 1 : 0;
      const blendRate = state.hovered ? 5.5 : 3.6;
      state.hoverBlend += (targetBlend - state.hoverBlend) * Math.min(1, dt * blendRate);

      const speedFactor = 0.35 + 0.65 * state.hoverBlend;
      for (let i = 0; i < ORB_TRACKS.length; i++) {
        state.offsets[i] =
          (state.offsets[i] + ORB_TRACKS[i].speed * speedFactor * dt) % ORB_TRACKS[i].period;
      }

      if (!state.hovered && state.hoverBlend < 0.004) {
        state.hoverBlend = 0;
        paintFlow();
        rafIdRef.current = null;
        return;
      }

      paintFlow();
      rafIdRef.current = requestAnimationFrame(tick);
    };

    rafIdRef.current = requestAnimationFrame(tick);
  }, [paintFlow]);

  useEffect(() => {
    paintFlow();
    return () => {
      if (rafIdRef.current !== null) {
        cancelAnimationFrame(rafIdRef.current);
        rafIdRef.current = null;
      }
    };
  }, [paintFlow]);

  const handleMouseEnter = useCallback(() => {
    animRef.current.hovered = true;
    ensureLoop();
  }, [ensureLoop]);

  const handleMouseLeave = useCallback(() => {
    animRef.current.hovered = false;
    ensureLoop();
  }, [ensureLoop]);

  return (
    <div
      data-testid="vector-orb-logo"
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
      className={`relative flex items-center justify-center ${className ?? ''}`}
    >
      <svg
        xmlns="http://www.w3.org/2000/svg"
        viewBox="12 12 76 76"
        role="img"
        aria-label="Vector"
        className="relative h-full w-full overflow-visible"
      >
        <g transform={`rotate(${ORB_BASE_TILT_DEG} 50 50)`}>
          {/* Fixed iconic resting logo */}
          <g ref={restLayerRef} data-layer="rest" opacity="1">
            {ORB_TRACKS.map((track, idx) => (
              <rect
                key={`rest-${idx}`}
                x={track.minX}
                y={track.y - track.height / 2}
                width={track.maxX - track.minX}
                height={track.height}
                rx={track.height / 2}
                ry={track.height / 2}
                className={
                  track.restAccent
                    ? 'fill-[#214FCB] dark:fill-[#6EEDDE]'
                    : 'fill-[#687895] dark:fill-[#AABDD5]'
                }
              />
            ))}
          </g>
          {/* Hover-activated staggered diagonal flow along the 5 fixed tracks (bottom-left -> top-right) */}
          <g ref={flowLayerRef} data-layer="flow" opacity="0">
            {ORB_TRACKS.map((track, tIdx) =>
              track.segments.map((seg, sIdx) => (
                <rect
                  key={`flow-${tIdx}-${sIdx}`}
                  ref={(el) => {
                    flowRectsRef.current[tIdx][sIdx] = el;
                  }}
                  visibility="hidden"
                  className={
                    seg.accent
                      ? 'fill-[#214FCB] dark:fill-[#6EEDDE]'
                      : 'fill-[#687895] dark:fill-[#AABDD5]'
                  }
                />
              )),
            )}
          </g>
        </g>
      </svg>
    </div>
  );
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
