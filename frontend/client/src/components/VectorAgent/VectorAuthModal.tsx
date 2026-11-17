import { useState } from 'react';
import { LogIn, LogOut, UserPlus, X } from 'lucide-react';
import {
  getVectorJwtToken,
  setVectorJwtToken,
  setVectorUserId,
  vectorApi,
} from '~/services/vectorApi';

interface VectorAuthModalProps {
  open: boolean;
  onClose: () => void;
  onAuthenticated: (userId: string) => void;
}

export function VectorAuthModal({ open, onClose, onAuthenticated }: VectorAuthModalProps) {
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const hasJwt = Boolean(getVectorJwtToken());

  if (!open) return null;

  const handleSubmit = async () => {
    setError(null);
    setLoading(true);
    try {
      if (mode === 'register') {
        const res = await vectorApi.authRegister({
          username: username.trim(),
          email: email.trim(),
          password,
          display_name: displayName.trim() || undefined,
        });
        setVectorJwtToken(res.access_token);
        setVectorUserId(res.user.user_id);
        onAuthenticated(res.user.user_id);
        onClose();
      } else {
        const res = await vectorApi.authLogin({
          identifier: username.trim(),
          password,
        });
        setVectorJwtToken(res.access_token);
        setVectorUserId(res.user.user_id);
        onAuthenticated(res.user.user_id);
        onClose();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '认证失败');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="w-full max-w-sm rounded-2xl border border-border-medium bg-surface-secondary p-5 text-xs text-text-primary shadow-xl">
        <div className="mb-3 flex items-center justify-between">
          <h3 className="text-sm font-semibold">
            {mode === 'login' ? 'Vector JWT 账号登录' : '注册新租户账号'}
          </h3>
          <button type="button" onClick={onClose} className="text-text-secondary hover:text-text-primary">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mb-3 grid grid-cols-2 gap-1 rounded-lg bg-surface-primary p-1">
          <button
            type="button"
            onClick={() => setMode('login')}
            className={`rounded-md py-1 font-medium ${
              mode === 'login' ? 'bg-surface-hover text-[#6EEDDE]' : 'text-text-secondary'
            }`}
          >
            登录
          </button>
          <button
            type="button"
            onClick={() => setMode('register')}
            className={`rounded-md py-1 font-medium ${
              mode === 'register' ? 'bg-surface-hover text-[#6EEDDE]' : 'text-text-secondary'
            }`}
          >
            注册
          </button>
        </div>

        {error && <div className="mb-2 rounded bg-red-500/10 p-2 text-red-400">{error}</div>}

        <div className="space-y-2.5">
          <input
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder={mode === 'login' ? '用户名或邮箱' : '用户名 (字母/数字/_/-)'}
            className="w-full rounded-lg border border-border-medium bg-surface-primary px-3 py-2"
          />
          {mode === 'register' && (
            <>
              <input
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="邮箱"
                className="w-full rounded-lg border border-border-medium bg-surface-primary px-3 py-2"
              />
              <input
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder="显示名称（可选）"
                className="w-full rounded-lg border border-border-medium bg-surface-primary px-3 py-2"
              />
            </>
          )}
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="密码（至少 6 位）"
            className="w-full rounded-lg border border-border-medium bg-surface-primary px-3 py-2"
          />
          <button
            type="button"
            disabled={loading}
            onClick={handleSubmit}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-emerald-600 py-2 font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            {mode === 'login' ? <LogIn className="h-3.5 w-3.5" /> : <UserPlus className="h-3.5 w-3.5" />}
            {loading ? '提交中...' : mode === 'login' ? '登录并签发 JWT' : '注册并登录'}
          </button>
          {hasJwt && (
            <button
              type="button"
              onClick={() => {
                setVectorJwtToken(null);
                onAuthenticated('demo-user');
                onClose();
              }}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-border-medium py-1.5 text-text-secondary hover:bg-surface-hover"
            >
              <LogOut className="h-3.5 w-3.5" /> 退出 JWT 登录（切回开发态）
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
