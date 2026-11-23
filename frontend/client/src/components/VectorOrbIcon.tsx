import { useCallback, useEffect, useRef } from 'react';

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

/** Renders the Vector mark and plays its orbital flow on pointer hover. */
export default function VectorOrbIcon({ className }: { className?: string }) {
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
        const rel = (((seg.start + trackOffset) % track.period) + track.period) % track.period;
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
