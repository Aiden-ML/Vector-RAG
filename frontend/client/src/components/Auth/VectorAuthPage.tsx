/**
 * VectorAuthPage — Faithful port of `finrobot_equity/web_app/templates/login.html` (https://finrobot.ai/login)
 * adapted for Vector RAG:
 * - Exact `#0a0a0a` dark aesthetic, 70% Left 3D Spline Robot + 30% Right Auth Panel
 * - Exact 12-trail spring-physics Sleek Line Cursor (`cursorCanvas` + `cursorDot`)
 * - Exact Letter Pull-Up header brand, 4-phrase Morphing Headline, Halo Input, Shimmer Button & Error Shake
 * - Wired directly into LibreChat's `useAuthContext` & `useRegisterUserMutation`, with zh/en language toggle
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useRecoilState } from 'recoil';
import { useTranslation } from 'react-i18next';
import { useRegisterUserMutation } from 'librechat-data-provider/react-query';
import type { TError } from 'librechat-data-provider';
import { useGetStartupConfig } from '~/data-provider';
import { useAuthContext } from '~/hooks/AuthContext';
import { persistRedirectToSession } from '~/utils';
import { setVectorJwtToken, setVectorUserId, vectorApi } from '~/services/vectorApi';
import SocialLoginRender from './SocialLoginRender';
import store from '~/store';
import './finrobotLogin.css';

const SCENE_SRC = 'https://prod.spline.design/kZDDjO5HuC9GJUM2/scene.splinecode';

declare global {
  // eslint-disable-next-line @typescript-eslint/no-namespace
  namespace JSX {
    interface IntrinsicElements {
      'spline-viewer': React.DetailedHTMLProps<
        React.HTMLAttributes<HTMLElement> & {
          url?: string;
          'events-target'?: string;
        },
        HTMLElement
      >;
    }
  }
}

function VectorLogoMark({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="12 12 76 76"
      aria-hidden="true"
      className={className}
    >
      <g transform="rotate(-16.9 50 50)">
        <rect fill="#AABDD5" x="39.5" y="23" width="28" height="6.4" rx="3.2" ry="3.2" />
        <rect fill="#AABDD5" x="26.5" y="34.5" width="54.5" height="6.4" rx="3.2" ry="3.2" />
        <rect fill="#6EEDDE" x="18" y="46" width="66" height="8.2" rx="4.1" ry="4.1" />
        <rect fill="#AABDD5" x="19" y="59.4" width="55.5" height="6.4" rx="3.2" ry="3.2" />
        <rect fill="#AABDD5" x="30" y="71.1" width="30.5" height="6.4" rx="3.2" ry="3.2" />
      </g>
    </svg>
  );
}

interface VectorAuthPageProps {
  initialMode?: 'login' | 'register';
}

export default function VectorAuthPage({ initialMode }: VectorAuthPageProps) {
  const location = useLocation();
  const navigate = useNavigate();
  const { i18n } = useTranslation();
  const [storedLang, setStoredLang] = useRecoilState(store.lang);
  const effectiveLang = storedLang || i18n.resolvedLanguage || i18n.language || 'zh-Hans';
  const isZh = effectiveLang.toLowerCase().startsWith('zh');
  const { data: startupConfig } = useGetStartupConfig();
  const registrationEnabled = startupConfig?.registrationEnabled !== false;
  const emailLoginEnabled = startupConfig?.emailLoginEnabled !== false;
  const socialLogins = Array.isArray(startupConfig?.socialLogins) ? startupConfig.socialLogins : [];
  const socialLoginEnabled = startupConfig?.socialLoginEnabled === true && socialLogins.length > 0;
  const { login, error: authError, setError: setAuthError } = useAuthContext();

  const routeIsRegister = initialMode === 'register' || location.pathname.includes('register');
  const [isRegister, setIsRegister] = useState<boolean>(routeIsRegister);
  const [currentTextIndex, setCurrentTextIndex] = useState<number>(0);

  // Login form state
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [remember, setRemember] = useState(false);

  // Register form state
  const [regName, setRegName] = useState('');
  const [regEmail, setRegEmail] = useState('');
  const [regPassword, setRegPassword] = useState('');

  // Status & errors
  const [loading, setLoading] = useState(false);
  const [localError, setLocalError] = useState('');
  const [hasError, setHasError] = useState(false);
  const [hasRegError, setHasRegError] = useState(false);
  const [regSuccess, setRegSuccess] = useState('');

  // Spline viewer state
  const [viewerReady, setViewerReady] = useState(false);
  const [splineLoaded, setSplineLoaded] = useState(false);
  const splineWrapRef = useRef<HTMLDivElement>(null);

  // Cursor canvas & dot refs
  const cursorDotRef = useRef<HTMLDivElement>(null);
  const cursorCanvasRef = useRef<HTMLCanvasElement>(null);

  // Sync mode if URL route changes
  useEffect(() => {
    setIsRegister(routeIsRegister);
  }, [routeIsRegister]);

  // Preserve redirect_to across failed login attempts (AUTH-07)
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const redirectTo = params.get('redirect_to');
    if (redirectTo) {
      persistRedirectToSession(redirectTo);
    } else {
      const state = location.state as { redirect_to?: string } | null;
      if (state?.redirect_to) {
        persistRedirectToSession(state.redirect_to);
      }
    }
  }, [location.search, location.state]);

  // Clear error when switching login/register
  useEffect(() => {
    setLocalError('');
    setHasError(false);
    setHasRegError(false);
    setRegSuccess('');
    setAuthError?.(undefined);
  }, [isRegister, setAuthError]);

  // Morphing 4-phrase headline interval (exact 3000ms cadence from login.html)
  const morphTexts = isZh
    ? [
        '企业级 Agentic RAG 引擎',
        '多路混合检索与精准溯源',
        '知识库与数据库资产中台',
        '全链路可观测与自动评测',
      ]
    : [
        'Enterprise Agentic RAG Engine',
        'Hybrid Retrieval & Citations',
        'Unified Data Asset Governance',
        'Full-Trace Live Evaluation',
      ];

  useEffect(() => {
    const timer = window.setInterval(() => {
      setCurrentTextIndex((prev) => (prev + 1) % 4);
    }, 3000);
    return () => window.clearInterval(timer);
  }, []);

  // Lazy-register `@splinetool/viewer` custom element once
  useEffect(() => {
    let cancelled = false;
    import('@splinetool/viewer')
      .then(() => {
        if (!cancelled) setViewerReady(true);
      })
      .catch(() => {
        // fail gracefully
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const bindViewer = useCallback((el: HTMLElement | null) => {
    if (!el) return;
    el.addEventListener('load-complete', () => setSplineLoaded(true), { once: true });
  }, []);

  // Hide Spline watermark inside shadow root cleanly (including lazy injection in viewer v1.12+)
  useEffect(() => {
    if (!viewerReady) return;
    let shadowObserver: MutationObserver | null = null;
    const hideWatermark = (root: ShadowRoot) => {
      if (!root.querySelector('[data-vector-killed-logo]')) {
        const style = document.createElement('style');
        style.dataset.vectorKilledLogo = '1';
        style.textContent = `
          a, #logo, .logo, [part="logo"], a[href*="spline"], [class*="logo" i], [id*="logo" i] {
            display: none !important;
            visibility: hidden !important;
            opacity: 0 !important;
            width: 0 !important;
            height: 0 !important;
            pointer-events: none !important;
          }
        `;
        root.appendChild(style);
      }
      root.querySelectorAll('a, #logo, .logo').forEach((node) => {
        (node as HTMLElement).style.setProperty('display', 'none', 'important');
      });
    };

    let tries = 0;
    const handle = window.setInterval(() => {
      tries += 1;
      const viewer = splineWrapRef.current?.querySelector('spline-viewer') as
        | (HTMLElement & { shadowRoot?: ShadowRoot | null })
        | null;
      const root = viewer?.shadowRoot;
      if (root) {
        hideWatermark(root);
        if (!shadowObserver) {
          shadowObserver = new MutationObserver(() => hideWatermark(root));
          shadowObserver.observe(root, { childList: true, subtree: true });
        }
        window.clearInterval(handle);
      } else if (tries > 50) {
        window.clearInterval(handle);
      }
    }, 150);

    return () => {
      window.clearInterval(handle);
      shadowObserver?.disconnect();
    };
  }, [viewerReady]);

  // Exact Advanced Sleek Line Cursor physics from finrobot_equity/web_app/templates/login.html
  useEffect(() => {
    const dot = cursorDotRef.current;
    const canvas = cursorCanvasRef.current;
    if (!dot || !canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const E = { friction: 0.5, trails: 12, size: 30, dampening: 0.25, tension: 0.98 };
    const pos = { x: window.innerWidth / 2, y: window.innerHeight / 2 };
    let running = true;
    let initialized = false;
    let rafId = 0;

    class Wave {
      phase: number;
      offset: number;
      frequency: number;
      amplitude: number;
      value: number;
      constructor(opt: { phase?: number; offset?: number; frequency?: number; amplitude?: number } = {}) {
        this.phase = opt.phase ?? 0;
        this.offset = opt.offset ?? 0;
        this.frequency = opt.frequency ?? 0.001;
        this.amplitude = opt.amplitude ?? 1;
        this.value = 0;
      }
      update() {
        this.phase += this.frequency;
        this.value = this.offset + Math.sin(this.phase) * this.amplitude;
        return this.value;
      }
    }

    class TrailNode {
      x = 0;
      y = 0;
      vx = 0;
      vy = 0;
    }

    class TrailLine {
      spring: number;
      friction: number;
      nodes: TrailNode[];
      constructor(spring: number) {
        this.spring = spring + 0.1 * Math.random() - 0.02;
        this.friction = E.friction + 0.01 * Math.random() - 0.002;
        this.nodes = [];
        for (let i = 0; i < E.size; i++) {
          const n = new TrailNode();
          n.x = pos.x;
          n.y = pos.y;
          this.nodes.push(n);
        }
      }
      update() {
        let e = this.spring;
        let t = this.nodes[0];
        t.vx += (pos.x - t.x) * e;
        t.vy += (pos.y - t.y) * e;
        for (let i = 0; i < this.nodes.length; i++) {
          t = this.nodes[i];
          if (i > 0) {
            const n = this.nodes[i - 1];
            t.vx += (n.x - t.x) * e;
            t.vy += (n.y - t.y) * e;
            t.vx += n.vx * E.dampening;
            t.vy += n.vy * E.dampening;
          }
          t.vx *= this.friction;
          t.vy *= this.friction;
          t.x += t.vx;
          t.y += t.vy;
          e *= E.tension;
        }
      }
      draw(context: CanvasRenderingContext2D) {
        let n = this.nodes[0].x;
        let i = this.nodes[0].y;
        context.beginPath();
        context.moveTo(n, i);
        for (let a = 1; a < this.nodes.length - 2; a++) {
          const e = this.nodes[a];
          const t = this.nodes[a + 1];
          n = 0.5 * (e.x + t.x);
          i = 0.5 * (e.y + t.y);
          context.quadraticCurveTo(e.x, e.y, n, i);
        }
        const e = this.nodes[this.nodes.length - 2];
        const t = this.nodes[this.nodes.length - 1];
        context.quadraticCurveTo(e.x, e.y, t.x, t.y);
        context.stroke();
        context.closePath();
      }
    }

    const wave = new Wave({
      phase: Math.random() * 2 * Math.PI,
      amplitude: 85,
      frequency: 0.0015,
      offset: 285,
    });
    let lines: TrailLine[] = [];

    const createLines = () => {
      lines = [];
      for (let i = 0; i < E.trails; i++) {
        lines.push(new TrailLine(0.4 + (i / E.trails) * 0.025));
      }
    };

    const resize = () => {
      canvas.width = window.innerWidth;
      canvas.height = window.innerHeight;
    };

    let lastTime = 0;
    const frameInterval = 1000 / 60;

    const render = (currentTime: number) => {
      if (!running) return;
      rafId = window.requestAnimationFrame(render);
      const deltaTime = currentTime - lastTime;
      if (deltaTime < frameInterval) return;
      lastTime = currentTime - (deltaTime % frameInterval);

      ctx.globalCompositeOperation = 'source-over';
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.globalCompositeOperation = 'lighter';
      const lightness = 50 + Math.sin(wave.update() * 0.01) * 30;
      ctx.strokeStyle = `hsla(0, 0%, ${lightness}%, 0.15)`;
      ctx.lineWidth = 1;
      for (let i = 0; i < lines.length; i++) {
        lines[i].update();
        lines[i].draw(ctx);
      }
    };

    const onMove = (e: MouseEvent | TouchEvent) => {
      if ('touches' in e && e.touches.length > 0) {
        pos.x = e.touches[0].pageX;
        pos.y = e.touches[0].pageY;
      } else if ('clientX' in e) {
        pos.x = e.clientX;
        pos.y = e.clientY;
      }
      dot.style.left = `${pos.x}px`;
      dot.style.top = `${pos.y}px`;
      dot.style.opacity = '1';

      if (!initialized) {
        initialized = true;
        createLines();
        rafId = window.requestAnimationFrame(render);
      }
    };

    resize();
    document.addEventListener('mousemove', onMove);
    document.addEventListener('touchmove', onMove, { passive: true });
    window.addEventListener('resize', resize);

    return () => {
      running = false;
      window.cancelAnimationFrame(rafId);
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('touchmove', onMove);
      window.removeEventListener('resize', resize);
    };
  }, []);

  const syncVectorLogin = async (
    ident: string,
    pwd: string,
    displayName?: string,
    rememberToken = true,
  ) => {
    try {
      const res = await vectorApi.authLogin({ identifier: ident, password: pwd });
      setVectorJwtToken(res.access_token, rememberToken);
      setVectorUserId(res.user.user_id);
      return;
    } catch {
      // If the account exists in LibreChat but not yet in Vector-RAG, silently provision it
      const username =
        ident
          .split('@')[0]
          .replace(/[^a-zA-Z0-9_-]/g, '_')
          .replace(/^[^a-zA-Z0-9]+/, 'u') || 'vector_user';
      try {
        const reg = await vectorApi.authRegister({
          username: username.slice(0, 64),
          email: ident,
          password: pwd,
          display_name: displayName || username,
        });
        setVectorJwtToken(reg.access_token, rememberToken);
        setVectorUserId(reg.user.user_id);
      } catch {
        // Non-fatal if Vector backend is offline in dev mode
      }
    }
  };

  const registerMutation = useRegisterUserMutation({
    onMutate: () => {
      setLoading(true);
      setLocalError('');
      setHasRegError(false);
    },
    onSuccess: async () => {
      await syncVectorLogin(regEmail.trim(), regPassword, regName.trim() || undefined);
      setLoading(false);
      setRegSuccess(isZh ? '注册成功，正在进入 Vector RAG 工作台…' : 'Account created! Redirecting…');
      window.setTimeout(() => {
        navigate('/chat', { replace: true });
      }, 900);
    },
    onError: (err: unknown) => {
      setLoading(false);
      const msg = (err as TError)?.response?.data?.message;
      setLocalError(msg || (isZh ? '注册失败，请检查信息后重试' : 'Registration failed'));
      setHasRegError(true);
    },
  });

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setLocalError('');
    setHasError(false);
    try {
      const cleanEmail = email.trim();
      await login({ email: cleanEmail, password });
      await syncVectorLogin(cleanEmail, password, undefined, remember);
      if (location.pathname === '/auth' || location.pathname.startsWith('/auth/')) {
        navigate('/chat', { replace: true });
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : '';
      setLocalError(msg || (isZh ? '邮箱或密码错误' : 'Invalid email or password'));
      setHasError(true);
    } finally {
      setLoading(false);
    }
  };

  const handleRegisterSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!registrationEnabled) {
      setLocalError(isZh ? '当前系统已关闭用户注册' : 'Registration is currently disabled');
      setHasRegError(true);
      return;
    }
    if (regPassword.length < 6) {
      setLocalError(isZh ? '密码长度至少为 6 位' : 'Password must be at least 6 characters');
      setHasRegError(true);
      return;
    }
    const cleanName = regName.trim();
    const derivedUsername =
      regEmail
        .trim()
        .split('@')[0]
        .replace(/[^a-zA-Z0-9_]/g, '_') || 'vector_user';
    registerMutation.mutate({
      name: cleanName,
      username: derivedUsername,
      email: regEmail.trim(),
      password: regPassword,
      confirm_password: regPassword,
    });
  };

  const toggleLanguage = () => {
    const next = isZh ? 'en-US' : 'zh-Hans';
    setStoredLang(next);
    void i18n.changeLanguage(next);
    try {
      localStorage.setItem('lang', JSON.stringify(next));
    } catch {
      // ignore
    }
  };

  const switchMode = (nextRegister: boolean) => {
    setIsRegister(nextRegister);
    const inPreview = location.pathname === '/auth' || location.pathname.startsWith('/auth/');
    const targetPath = inPreview
      ? nextRegister
        ? '/auth/register'
        : '/auth'
      : nextRegister
        ? '/register'
        : '/login';
    if (location.pathname !== targetPath) {
      navigate(`${targetPath}${location.search}`, { replace: true });
    }
  };

  const displayError =
    localError || (authError ? (isZh ? '邮箱或密码错误' : 'Invalid email or password') : '');

  const primaryLetters = ['V', 'e', 'c', 't', 'o', 'r'];
  const accentLetters = ['R', 'A', 'G'];

  return (
    <div
      data-testid="vector-auth-page"
      className="vector-finrobot-auth flex h-screen w-full flex-col overflow-hidden bg-[#0a0a0a] text-white"
    >
      {/* Exact Sleek Line Cursor */}
      <div
        ref={cursorDotRef}
        className="cursor-dot"
        id="cursorDot"
        style={{ opacity: 0 }}
      />
      <canvas
        ref={cursorCanvasRef}
        id="cursorCanvas"
        className="pointer-events-none fixed inset-0 z-[9996]"
      />

      <div className="flex h-full w-full flex-col">
        {/* Global Top Header (Exact h-20 bg-[#0a0a0a] px-6 from login.html) */}
        <header className="flex h-20 flex-shrink-0 items-center justify-between bg-[#0a0a0a] px-7">
          <div className="flex items-center gap-2.5 select-none">
            <VectorLogoMark className="h-9 w-9 shrink-0" />
            <span className="letter-pullup vector-brand-wordmark">
              {primaryLetters.map((ch, idx) => (
                <span
                  key={`p-${idx}`}
                  className="vector-brand-primary"
                  style={{ animationDelay: `${(idx * 0.045).toFixed(3)}s` }}
                >
                  {ch}
                </span>
              ))}
              {accentLetters.map((ch, idx) => (
                <span
                  key={`a-${idx}`}
                  className="vector-brand-accent"
                  style={{
                    animationDelay: `${(0.32 + idx * 0.045).toFixed(3)}s`,
                    marginLeft: idx === 0 ? '0.32rem' : undefined,
                  }}
                >
                  {ch}
                </span>
              ))}
            </span>
          </div>

          <div className="flex items-center gap-4">
            <div className="vector-slogan hidden items-center gap-2 select-none sm:inline-flex">
              {isZh ? (
                <>
                  <span className="vector-slogan-lead">做你所想</span>
                  <span className="vector-slogan-accent">如你所愿</span>
                </>
              ) : (
                <>
                  <span className="vector-slogan-lead">Build As You Imagine</span>
                  <span className="vector-slogan-accent">Achieve As You Wish</span>
                </>
              )}
            </div>
            <button
              type="button"
              data-testid="auth-lang-toggle"
              onClick={toggleLanguage}
              className="rounded-md border border-white/15 bg-white/5 px-2.5 py-1 text-xs font-medium text-slate-300 transition-colors hover:border-white/30 hover:text-white"
            >
              {isZh ? 'EN' : '中文'}
            </button>
          </div>
        </header>

        {/* Main Split Content: 70% Left 3D Robot + 30% Right Form (Exact login.html proportions) */}
        <div className="flex flex-1 overflow-hidden">
          {/* Left Column: 3D Robot (70%) */}
          <div
            ref={splineWrapRef}
            data-testid="vector-spline-robot"
            data-spline-status={splineLoaded ? 'ready' : 'loading'}
            className="relative hidden w-[70%] items-center justify-center overflow-hidden bg-[#0a0a0a] lg:flex"
          >
            <div className="pointer-events-none absolute right-8 bottom-9 left-8 z-10">
              <h2 className="morphing-text text-3xl font-bold tracking-tight text-white">
                {morphTexts.map((text, idx) => (
                  <span
                    key={idx}
                    className={`text-item ${currentTextIndex === idx ? 'active' : ''}`}
                  >
                    {text}
                  </span>
                ))}
              </h2>
            </div>

            <div className="relative flex h-full w-full items-end justify-center overflow-hidden">
              {viewerReady && (
                <spline-viewer
                  ref={bindViewer}
                  url={SCENE_SRC}
                  events-target="global"
                  className="-mb-32 h-[130%] w-full"
                />
              )}
            </div>
          </div>

          {/* Right Column: Auth Form (30%) */}
          <div className="flex w-full flex-col bg-[#0a0a0a]/80 backdrop-blur-md lg:w-[30%]">
            <div className="flex flex-1 items-center justify-center overflow-y-auto p-8">
              <div className="w-full max-w-sm space-y-6">
                {!isRegister ? (
                  /* Login Form */
                  <div>
                    <div className="mb-6 text-left">
                      <h2 className="text-2xl font-bold tracking-tight text-white">
                        {isZh ? '欢迎回来' : 'Welcome Back'}
                      </h2>
                      <p className="mt-1 text-sm text-slate-400">
                        {isZh
                          ? '登录以进入你的 Vector RAG 工作台'
                          : 'Sign in to access your Vector RAG workspace'}
                      </p>
                    </div>

                    {emailLoginEnabled ? (
                      <form className="space-y-4" onSubmit={handleLoginSubmit}>
                        <div className="space-y-3">
                          {displayError && (
                            <div
                              role="alert"
                              className="error-alert-small error-shake flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-red-400"
                            >
                              <svg
                                className="h-3.5 w-3.5 flex-shrink-0"
                                fill="currentColor"
                                viewBox="0 0 20 20"
                              >
                                <path
                                  fillRule="evenodd"
                                  d="M10 18a8 8 0 100-16 8 8 0 000 16zM8.707 7.293a1 1 0 00-1.414 1.414L8.586 10l-1.293 1.293a1 1 0 101.414 1.414L10 11.414l1.293 1.293a1 1 0 001.414-1.414L11.414 10l1.293-1.293a1 1 0 00-1.414-1.414L10 9.586 8.707 8.293z"
                                  clipRule="evenodd"
                                />
                              </svg>
                              <span>{displayError}</span>
                            </div>
                          )}

                          <div>
                            <label
                              htmlFor="email"
                              className="mb-1 block text-xs font-medium text-slate-400"
                            >
                              {isZh ? '邮箱地址' : 'Email Address'}
                            </label>
                            <div className="halo-input-wrapper">
                              <input
                                id="email"
                                type="email"
                                autoComplete="email"
                                required
                                value={email}
                                onChange={(e) => setEmail(e.target.value)}
                                className={`halo-input block w-full rounded-lg px-3 py-2.5 text-sm text-white placeholder-slate-500 ${
                                  hasError ? 'input-error' : ''
                                }`}
                                placeholder="name@example.com"
                              />
                            </div>
                          </div>

                          <div>
                            <label
                              htmlFor="password"
                              className="mb-1 block text-xs font-medium text-slate-400"
                            >
                              {isZh ? '密码' : 'Password'}
                            </label>
                            <div className="halo-input-wrapper">
                              <input
                                id="password"
                                type="password"
                                autoComplete="current-password"
                                required
                                value={password}
                                onChange={(e) => setPassword(e.target.value)}
                                className={`halo-input block w-full rounded-lg px-3 py-2.5 text-sm text-white placeholder-slate-500 ${
                                  hasError ? 'input-error' : ''
                                }`}
                                placeholder={isZh ? '请输入密码' : 'Enter password'}
                              />
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center justify-between text-sm">
                          <div className="flex items-center">
                            <input
                              id="remember-me"
                              type="checkbox"
                              checked={remember}
                              onChange={(e) => setRemember(e.target.checked)}
                              className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-800 text-blue-500"
                            />
                            <label htmlFor="remember-me" className="ml-2 text-slate-400">
                              {isZh ? '记住我' : 'Remember me'}
                            </label>
                          </div>
                          <Link
                            to="/forgot-password"
                            className="text-blue-400 transition-colors hover:text-blue-300"
                          >
                            {isZh ? '忘记密码？' : 'Forgot password?'}
                          </Link>
                        </div>

                        <button
                          type="submit"
                          data-testid="login-button"
                          disabled={loading}
                          className="shimmer-button flex w-full items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-semibold text-white transition-all"
                        >
                          <span>
                            {loading
                              ? isZh
                                ? '登录中…'
                                : 'Signing in…'
                              : isZh
                                ? '登录'
                                : 'Sign In'}
                          </span>
                        </button>
                      </form>
                    ) : (
                      !socialLoginEnabled && (
                        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-300">
                          {isZh
                            ? '当前未启用邮箱密码登录，请使用管理员配置的登录方式。'
                            : 'Email login is disabled. Please use a configured sign-in method.'}
                        </div>
                      )
                    )}

                    {/* Passkey & OAuth Social Logins (AUTH-03, AUTH-04) */}
                    <div className="mt-4">
                      <SocialLoginRender startupConfig={startupConfig} showPasskey={true} />
                    </div>

                    {registrationEnabled && (
                      <p className="mt-6 text-center text-sm text-slate-400">
                        {isZh ? '还没有账号？' : "Don't have an account?"}
                        <button
                          type="button"
                          data-testid="auth-tab-register"
                          onClick={() => switchMode(true)}
                          className="ml-1.5 text-white transition-colors hover:text-blue-400"
                        >
                          {isZh ? '立即注册' : 'Sign up'}
                        </button>
                      </p>
                    )}
                  </div>
                ) : (
                  /* Register Form */
                  <div>
                    <div className="mb-6 text-left">
                      <h2 className="text-2xl font-bold tracking-tight text-white">
                        {isZh ? '创建账号' : 'Create Account'}
                      </h2>
                      <p className="mt-1 text-sm text-slate-400">
                        {isZh
                          ? '开始使用 Vector RAG 智能检索与数据中台'
                          : 'Start building with Vector RAG & data workspace'}
                      </p>
                    </div>

                    {!registrationEnabled ? (
                      <div
                        role="alert"
                        className="space-y-4 rounded-lg border border-amber-500/30 bg-amber-500/10 p-4 text-sm text-amber-200"
                      >
                        <p>
                          {isZh
                            ? '当前系统已关闭自助注册功能，请联系管理员开通账号或使用已有账号登录。'
                            : 'Self-registration is currently disabled. Please sign in with an existing account.'}
                        </p>
                        <button
                          type="button"
                          onClick={() => switchMode(false)}
                          className="shimmer-button flex w-full items-center justify-center rounded-lg px-4 py-2 text-sm font-semibold text-white"
                        >
                          {isZh ? '返回登录' : 'Back to Sign In'}
                        </button>
                      </div>
                    ) : (
                    <form className="space-y-4" onSubmit={handleRegisterSubmit}>
                      {displayError && (
                        <div
                          role="alert"
                          className="error-alert-small error-shake mb-3 flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-red-400"
                        >
                          <svg
                            className="h-3.5 w-3.5 flex-shrink-0"
                            fill="currentColor"
                            viewBox="0 0 20 20"
                          >
                            <path
                              fillRule="evenodd"
                              d="M10 18a8 8 0 100-16 8 8 0 000 16zM8.707 7.293a1 1 0 00-1.414 1.414L8.586 10l-1.293 1.293a1 1 0 101.414 1.414L10 11.414l1.293 1.293a1 1 0 001.414-1.414L11.414 10l1.293-1.293a1 1 0 00-1.414-1.414L10 9.586 8.707 8.293z"
                              clipRule="evenodd"
                            />
                          </svg>
                          <span>{displayError}</span>
                        </div>
                      )}

                      {regSuccess && (
                        <div
                          role="alert"
                          className="mb-3 rounded-md border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-1.5 text-xs text-emerald-300"
                        >
                          {regSuccess}
                        </div>
                      )}

                      <div className="space-y-3">
                        <div>
                          <label
                            htmlFor="reg-name"
                            className="mb-1 block text-xs font-medium text-slate-400"
                          >
                            {isZh ? '姓名 / 昵称' : 'Full Name'}
                          </label>
                          <div className="halo-input-wrapper">
                            <input
                              id="reg-name"
                              type="text"
                              required
                              value={regName}
                              onChange={(e) => setRegName(e.target.value)}
                              className={`halo-input block w-full rounded-lg px-3 py-2.5 text-sm text-white placeholder-slate-500 ${
                                hasRegError ? 'input-error' : ''
                              }`}
                              placeholder={isZh ? '请输入你的姓名' : 'Enter your name'}
                            />
                          </div>
                        </div>

                        <div>
                          <label
                            htmlFor="reg-email"
                            className="mb-1 block text-xs font-medium text-slate-400"
                          >
                            {isZh ? '邮箱地址' : 'Email Address'}
                          </label>
                          <div className="halo-input-wrapper">
                            <input
                              id="reg-email"
                              type="email"
                              autoComplete="email"
                              required
                              value={regEmail}
                              onChange={(e) => setRegEmail(e.target.value)}
                              className={`halo-input block w-full rounded-lg px-3 py-2.5 text-sm text-white placeholder-slate-500 ${
                                hasRegError ? 'input-error' : ''
                              }`}
                              placeholder="name@example.com"
                            />
                          </div>
                        </div>

                        <div>
                          <label
                            htmlFor="reg-password"
                            className="mb-1 block text-xs font-medium text-slate-400"
                          >
                            {isZh ? '密码' : 'Password'}
                          </label>
                          <div className="halo-input-wrapper">
                            <input
                              id="reg-password"
                              type="password"
                              required
                              minLength={6}
                              value={regPassword}
                              onChange={(e) => setRegPassword(e.target.value)}
                              className={`halo-input block w-full rounded-lg px-3 py-2.5 text-sm text-white placeholder-slate-500 ${
                                hasRegError ? 'input-error' : ''
                              }`}
                              placeholder={isZh ? '至少 6 位字符' : 'At least 6 characters'}
                            />
                          </div>
                        </div>
                      </div>

                      <button
                        type="submit"
                        data-testid="register-button"
                        disabled={loading}
                        className="shimmer-button flex w-full items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-semibold text-white transition-all"
                      >
                        <span>
                          {loading
                            ? isZh
                              ? '创建中…'
                              : 'Creating…'
                            : isZh
                              ? '创建账号'
                              : 'Create Account'}
                        </span>
                      </button>
                    </form>
                    )}

                    <p className="mt-6 text-center text-sm text-slate-400">
                      {isZh ? '已有账号？' : 'Already have an account?'}
                      <button
                        type="button"
                        data-testid="auth-tab-login"
                        onClick={() => switchMode(false)}
                        className="ml-1.5 text-white transition-colors hover:text-blue-400"
                      >
                        {isZh ? '返回登录' : 'Sign in'}
                      </button>
                    </p>
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
