import { useEffect, useState } from 'react';
import { CheckCircle2, Cloud, Cpu, Link2, Loader2, RefreshCw, RotateCcw } from 'lucide-react';
import { useToastContext } from '@librechat/client';
import {
  vectorApi,
  type RerankProtocol,
  type VectorRerankerConfig,
} from '~/services/vectorApi';

interface RerankerPreset {
  id: string;
  label: string;
  protocol: RerankProtocol;
  defaultUrl: string;
  urlPlaceholder: string;
  hint: string;
}

const RERANKER_PRESETS: RerankerPreset[] = [
  {
    id: 'dashscope',
    label: '阿里云百炼 (DashScope)',
    protocol: 'dashscope',
    defaultUrl: 'https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/rerank/text-rerank/text-rerank',
    urlPlaceholder: '',
    hint: '内置百炼重排接口与协议，无需填写 URL，输入 API Key 后可直接获取或填写模型名称。',
  },
  {
    id: 'siliconflow',
    label: '硅基流动 (SiliconFlow)',
    protocol: 'openai',
    defaultUrl: 'https://api.siliconflow.cn/v1/rerank',
    urlPlaceholder: '',
    hint: '内置硅基流动 /v1/rerank 接口与协议，无需填写 URL，输入 API Key 后可直接获取 Rerank 模型。',
  },
  {
    id: 'custom',
    label: '自定义兼容接口',
    protocol: 'auto',
    defaultUrl: '',
    urlPlaceholder: 'https://your-rerank-host/v1/rerank',
    hint: '支持自建 llama-server、vLLM、Jina 或任意外部重排端点，可自定义地址与协议。',
  },
];

export function RerankerPanel() {
  const { showToast } = useToastContext();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [probing, setProbing] = useState(false);
  const [discovering, setDiscovering] = useState(false);
  const [resetting, setResetting] = useState(false);

  const [config, setConfig] = useState<VectorRerankerConfig | null>(null);
  const [mode, setMode] = useState<'local' | 'external'>('local');
  const [providerId, setProviderId] = useState('dashscope');
  const [protocol, setProtocol] = useState<RerankProtocol>('dashscope');
  const [baseUrl, setBaseUrl] = useState(RERANKER_PRESETS[0].defaultUrl);
  const [apiKey, setApiKey] = useState('');
  const [modelId, setModelId] = useState('');
  const [discoveredModels, setDiscoveredModels] = useState<string[]>([]);
  const [probeResult, setProbeResult] = useState<{
    ok: boolean;
    latencyMs?: number;
    topScore?: number | null;
    error?: string;
  } | null>(null);

  const loadConfig = async () => {
    setLoading(true);
    try {
      const data = await vectorApi.getRerankerConfig();
      setConfig(data);
      setMode(data.mode);
      if (data.external) {
        setProviderId(data.external.provider_id || 'custom');
        setProtocol(data.external.protocol || 'auto');
        setBaseUrl(data.external.base_url);
        setModelId(data.external.model_id);
        setApiKey('');
      }
    } catch (err) {
      showToast({
        message: `加载重排模型配置失败：${err instanceof Error ? err.message : String(err)}`,
        status: 'error',
      });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadConfig();
  }, []);

  const handleSelectPreset = (preset: RerankerPreset) => {
    setProviderId(preset.id);
    setProtocol(preset.protocol);
    setBaseUrl(preset.defaultUrl);
    setDiscoveredModels([]);
    setProbeResult(null);
  };

  const handleDiscoverModels = async () => {
    if (!baseUrl.trim()) {
      showToast({ message: '请先填写接口地址', status: 'warning' });
      return;
    }
    setDiscovering(true);
    try {
      const res = await vectorApi.discoverRerankerModels({
        base_url: baseUrl.trim(),
        api_key: apiKey.trim() || undefined,
        protocol,
      });
      if (res.ok && res.models.length > 0) {
        setDiscoveredModels(res.models);
        if (!modelId.trim()) {
          setModelId(res.models[0]);
        }
        showToast({
          message: `已发现 ${res.models.length} 个可用 Rerank 模型`,
          status: 'success',
        });
      } else if (res.ok) {
        setDiscoveredModels([]);
        showToast({
          message: '接口未返回名称含 rerank 的模型，请直接手动输入模型名称',
          status: 'info',
        });
      } else {
        setDiscoveredModels([]);
        showToast({
          message: `未能自动获取模型列表（${res.error || '服务端不支持列表接口'}），请直接手动输入模型名称`,
          status: 'warning',
        });
      }
    } catch (err) {
      setDiscoveredModels([]);
      showToast({
        message: `获取模型列表失败：${err instanceof Error ? err.message : String(err)}`,
        status: 'error',
      });
    } finally {
      setDiscovering(false);
    }
  };

  const handleProbe = async () => {
    if (!baseUrl.trim() || !modelId.trim()) {
      showToast({ message: '请先填写接口地址和模型名称', status: 'warning' });
      return;
    }
    setProbing(true);
    setProbeResult(null);
    try {
      const res = await vectorApi.probeRerankerEndpoint({
        base_url: baseUrl.trim(),
        model_id: modelId.trim(),
        api_key: apiKey.trim() || undefined,
        protocol,
      });
      setProbeResult({
        ok: res.ok,
        latencyMs: res.latency_ms,
        topScore: res.top_score,
        error: res.error,
      });
      if (res.ok) {
        showToast({
          message: `${modelId} 连通正常 (${res.latency_ms}ms)`,
          status: 'success',
        });
      } else {
        showToast({
          message: `${modelId} 连通失败：${res.error || '请检查地址、模型名或 API Key'}`,
          status: 'error',
        });
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setProbeResult({ ok: false, error: msg });
      showToast({ message: `连通测试失败：${msg}`, status: 'error' });
    } finally {
      setProbing(false);
    }
  };

  const handleSave = async () => {
    if (!baseUrl.trim() || !modelId.trim()) {
      showToast({ message: '请填写完整的接口地址与模型名称', status: 'warning' });
      return;
    }
    if (!apiKey.trim() && !config?.external?.has_api_key) {
      showToast({ message: '首次启用外部重排 API 时请填写 API Key', status: 'warning' });
      return;
    }
    setSaving(true);
    try {
      const updated = await vectorApi.saveRerankerConfig({
        provider_id: providerId,
        model_id: modelId.trim(),
        base_url: baseUrl.trim(),
        api_key: apiKey.trim() || undefined,
        protocol,
      });
      setConfig(updated);
      setMode('external');
      setApiKey('');
      showToast({ message: `已保存并启用外部重排模型 ${modelId.trim()}`, status: 'success' });
    } catch (err) {
      showToast({
        message: `保存重排配置失败：${err instanceof Error ? err.message : String(err)}`,
        status: 'error',
      });
    } finally {
      setSaving(false);
    }
  };

  const handleResetLocal = async () => {
    setResetting(true);
    try {
      const updated = await vectorApi.resetRerankerConfig();
      setConfig(updated);
      setMode('local');
      setProbeResult(null);
      showToast({ message: '已切换回本地默认重排模型 (Qwen3-Reranker-0.6B)', status: 'info' });
    } catch (err) {
      showToast({
        message: `恢复本地默认失败：${err instanceof Error ? err.message : String(err)}`,
        status: 'error',
      });
    } finally {
      setResetting(false);
    }
  };

  const activePreset = RERANKER_PRESETS.find((p) => p.id === providerId) ?? RERANKER_PRESETS[2];

  if (loading) {
    return <p className="text-text-secondary py-6 text-sm">正在加载重排模型配置...</p>;
  }

  return (
    <div className="flex flex-col gap-4" data-testid="reranker-settings-panel">
      <div>
        <h3 className="text-text-primary text-sm font-semibold">重排模型（Reranker）</h3>
        <p className="text-text-secondary mt-1 text-xs leading-relaxed">
          默认使用本地轻量 <code className="text-text-primary">Qwen3-Reranker-0.6B</code>，普通设备零压力运行；生产或高混淆场景可接入外部云端重排 API。
        </p>
      </div>

      {/* 模式选择卡片 */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <button
          type="button"
          onClick={() => setMode('local')}
          data-testid="reranker-mode-local"
          className={`flex flex-col items-start gap-1.5 rounded-xl border p-3.5 text-left transition-colors ${
            mode === 'local'
              ? 'border-emerald-500/60 bg-emerald-500/10'
              : 'border-border-medium bg-surface-secondary/50 hover:bg-surface-hover'
          }`}
        >
          <div className="flex w-full items-center justify-between">
            <span className="text-text-primary flex items-center gap-1.5 text-sm font-medium">
              <Cpu className="h-4 w-4" />
              本地默认模型
            </span>
            {config?.mode === 'local' && (
              <span className="rounded-md bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-400">
                当前生效
              </span>
            )}
          </div>
          <span className="text-text-secondary text-xs">
            {config?.default_model || 'Qwen/Qwen3-Reranker-0.6B'} · 无需外部密钥
          </span>
        </button>

        <button
          type="button"
          onClick={() => setMode('external')}
          data-testid="reranker-mode-external"
          className={`flex flex-col items-start gap-1.5 rounded-xl border p-3.5 text-left transition-colors ${
            mode === 'external'
              ? 'border-emerald-500/60 bg-emerald-500/10'
              : 'border-border-medium bg-surface-secondary/50 hover:bg-surface-hover'
          }`}
        >
          <div className="flex w-full items-center justify-between">
            <span className="text-text-primary flex items-center gap-1.5 text-sm font-medium">
              <Cloud className="h-4 w-4" />
              外部重排 API 接入
            </span>
            {config?.mode === 'external' && (
              <span className="rounded-md bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-400">
                当前生效
              </span>
            )}
          </div>
          <span className="text-text-secondary truncate text-xs">
            {config?.external
              ? `${config.external.model_id} (${config.external.api_key_hint || '已配置密钥'})`
              : '支持阿里云百炼 / 硅基流动 / 自定义端点'}
          </span>
        </button>
      </div>

      {mode === 'local' ? (
        <div className="border-border-medium bg-surface-secondary/40 flex items-center justify-between gap-4 rounded-xl border p-4">
          <div className="min-w-0">
            <p className="text-text-primary text-sm font-medium">
              本地默认：{config?.default_model || 'Qwen/Qwen3-Reranker-0.6B'}
            </p>
            <p className="text-text-secondary mt-1 text-xs">
              使用服务端环境变量配置的本地重排端点，零外部调用成本。
            </p>
          </div>
          {config?.mode === 'external' && (
            <button
              type="button"
              onClick={() => void handleResetLocal()}
              disabled={resetting}
              data-testid="reranker-reset-local-button"
              className="border-border-medium bg-surface-secondary hover:bg-surface-hover text-text-primary flex shrink-0 items-center gap-1.5 rounded-xl border px-3.5 py-2 text-xs font-medium disabled:opacity-50"
            >
              {resetting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RotateCcw className="h-3.5 w-3.5" />
              )}
              切回本地默认
            </button>
          )}
        </div>
      ) : (
        <div className="border-border-medium bg-surface-secondary/30 flex flex-col gap-3.5 rounded-xl border p-4">
          {/* 服务商预设 */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap gap-2">
              {RERANKER_PRESETS.map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => handleSelectPreset(preset)}
                  className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
                    providerId === preset.id
                      ? 'border-text-primary bg-surface-hover text-text-primary'
                      : 'border-border-medium text-text-secondary hover:bg-surface-hover hover:text-text-primary'
                  }`}
                >
                  {preset.label}
                </button>
              ))}
            </div>
            {/* 仅自定义兼容接口显示紧凑协议选择 */}
            {providerId === 'custom' && (
              <div className="flex items-center gap-1.5">
                <span className="text-text-tertiary text-[11px]">协议</span>
                <select
                  value={protocol}
                  onChange={(e) => setProtocol(e.target.value as RerankProtocol)}
                  data-testid="reranker-protocol-select"
                  className="border-border-medium bg-surface-primary text-text-primary rounded-md border px-2 py-1 text-xs outline-none focus:border-emerald-500"
                >
                  <option value="auto">自动</option>
                  <option value="openai">OpenAI / Jina</option>
                  <option value="dashscope">DashScope</option>
                </select>
              </div>
            )}
          </div>
          <p className="text-text-tertiary -mt-1.5 text-[11px]">{activePreset.hint}</p>

          {/* 仅自定义兼容接口显示接口地址输入框 */}
          {providerId === 'custom' && (
            <div>
              <label className="text-text-secondary mb-1 block text-xs font-medium">
                接口地址 (Endpoint / Base URL)
              </label>
              <input
                type="url"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder={activePreset.urlPlaceholder}
                data-testid="reranker-url-input"
                className="border-border-medium bg-surface-primary text-text-primary w-full rounded-lg border px-3 py-2 text-sm outline-none focus:border-emerald-500"
              />
            </div>
          )}

          {/* API Key */}
          <div>
            <label className="text-text-secondary mb-1 block text-xs font-medium">
              API Key{' '}
              {config?.external?.has_api_key && (
                <span className="text-text-tertiary font-normal">
                  （已加密保存：{config.external.api_key_hint}，留空沿用原密钥）
                </span>
              )}
            </label>
            <input
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder={
                config?.external?.has_api_key
                  ? '留空保留已保存密钥，或输入新密钥覆盖'
                  : '输入外部重排服务 API Key（后端加密存储）'
              }
              data-testid="reranker-apikey-input"
              className="border-border-medium bg-surface-primary text-text-primary w-full rounded-lg border px-3 py-2 text-sm outline-none focus:border-emerald-500"
            />
          </div>

          {/* 3. 模型名称（支持自动探测 Rerank 模型列表 + 自由自定义） */}
          <div>
            <div className="mb-1 flex items-center justify-between gap-2">
              <label className="text-text-secondary text-xs font-medium">
                模型名称 (Model ID)
              </label>
              <button
                type="button"
                onClick={() => void handleDiscoverModels()}
                disabled={discovering}
                data-testid="reranker-discover-button"
                className="text-text-secondary hover:text-text-primary flex items-center gap-1 text-[11px] font-medium disabled:opacity-50"
              >
                {discovering ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <RefreshCw className="h-3 w-3" />
                )}
                自动获取 Rerank 模型
              </button>
            </div>
            <input
              type="text"
              value={modelId}
              onChange={(e) => setModelId(e.target.value)}
              placeholder="输入自定义模型名，或点击右上角自动获取"
              data-testid="reranker-model-input"
              className="border-border-medium bg-surface-primary text-text-primary w-full rounded-lg border px-3 py-2 text-sm outline-none focus:border-emerald-500"
            />
            {discoveredModels.length > 0 && (
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {discoveredModels.map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setModelId(m)}
                    className={`rounded-md border px-2 py-0.5 text-[11px] transition-colors ${
                      modelId === m
                        ? 'border-emerald-500/60 bg-emerald-500/15 text-emerald-400'
                        : 'border-border-light text-text-tertiary hover:text-text-primary'
                    }`}
                  >
                    {m}
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* 连通探测结果 */}
          {probeResult && (
            <div
              className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-xs ${
                probeResult.ok
                  ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-400'
                  : 'border-red-500/40 bg-red-500/10 text-red-400'
              }`}
            >
              {probeResult.ok && <CheckCircle2 className="h-4 w-4 shrink-0" />}
              <span>
                {probeResult.ok
                  ? `连通成功 · 延迟 ${probeResult.latencyMs}ms${probeResult.topScore != null ? ` · 相关性分 ${probeResult.topScore}` : ''}`
                  : `连通失败：${probeResult.error}`}
              </span>
            </div>
          )}

          {/* 操作栏 */}
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <div>
              {config?.mode === 'external' && (
                <button
                  type="button"
                  onClick={() => void handleResetLocal()}
                  disabled={resetting}
                  className="text-text-secondary hover:text-text-primary flex items-center gap-1 text-xs"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  恢复本地默认 (0.6B)
                </button>
              )}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void handleProbe()}
                disabled={probing}
                data-testid="reranker-probe-button"
                className="border-border-medium bg-surface-secondary hover:bg-surface-hover text-text-primary flex items-center gap-1.5 rounded-xl border px-3.5 py-2 text-xs font-medium disabled:opacity-50"
              >
                {probing ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Link2 className="h-3.5 w-3.5" />
                )}
                测试连通
              </button>
              <button
                type="button"
                onClick={() => void handleSave()}
                disabled={saving}
                data-testid="reranker-save-button"
                className="bg-emerald-600 hover:bg-emerald-500 flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-medium text-white disabled:opacity-50"
              >
                {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                保存并启用
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
