import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Check,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Eye,
  EyeOff,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  X,
} from 'lucide-react';
import { OGDialog, OGDialogContent } from '@librechat/client';
import {
  BUILTIN_PROVIDERS,
  CUSTOM_PROVIDER_ID,
  INPUT_CONTEXT_PRESETS,
  OUTPUT_TOKEN_PRESETS,
  getProviderById,
  probeProviderModels,
  type CustomModelCapabilities,
  type CustomModelItem,
} from './providers';
import { ProviderIcon } from './ProviderIcon';
import { cn } from '~/utils';

interface ModelModalProps {
  open: boolean;
  editingModel: CustomModelItem | null;
  existingModels: CustomModelItem[];
  onClose: () => void;
  onSave: (items: CustomModelItem[], editingId?: string) => void;
}

const DEFAULT_CAPABILITIES: CustomModelCapabilities = {
  toolCalling: true,
  imageInput: false,
  thinkingMode: false,
  customProtocol: false,
};

export function ModelModal({
  open,
  editingModel,
  existingModels,
  onClose,
  onSave,
}: ModelModalProps) {
  const isEditing = editingModel != null;

  const [providerId, setProviderId] = useState<string>(editingModel?.providerId ?? '');
  const [providerMenuOpen, setProviderMenuOpen] = useState(false);
  const [providerSearch, setProviderSearch] = useState('');

  const [baseUrl, setBaseUrl] = useState(editingModel?.baseUrl ?? '');
  const [apiKey, setApiKey] = useState(editingModel?.apiKey ?? '');
  const [showApiKey, setShowApiKey] = useState(false);

  // Single model name (edit mode or manual entry in add mode)
  const [manualModelName, setManualModelName] = useState(editingModel?.modelName ?? '');
  // Multi-select models (add mode)
  const [selectedModels, setSelectedModels] = useState<string[]>(
    editingModel ? [editingModel.modelName] : [],
  );
  const [probedModels, setProbedModels] = useState<string[]>([]);
  const [modelSearch, setModelSearch] = useState('');

  const [probing, setProbing] = useState(false);
  const [probeStatus, setProbeStatus] = useState<{
    type: 'idle' | 'success' | 'error';
    message: string;
  }>({ type: 'idle', message: '' });

  const [capabilities, setCapabilities] = useState<CustomModelCapabilities>(
    editingModel?.capabilities ?? DEFAULT_CAPABILITIES,
  );
  const [inputContext, setInputContext] = useState(editingModel?.inputContext ?? '');
  const [outputMaxTokens, setOutputMaxTokens] = useState(editingModel?.outputMaxTokens ?? '');

  const dropdownRef = useRef<HTMLDivElement>(null);
  const lastAutoProbedKeyRef = useRef<string>('');

  const selectedProvider = useMemo(
    () => (providerId && providerId !== CUSTOM_PROVIDER_ID ? getProviderById(providerId) : undefined),
    [providerId],
  );
  const isCustom = providerId === CUSTOM_PROVIDER_ID;

  useEffect(() => {
    if (!open) return;
    setProviderId(editingModel?.providerId ?? '');
    setProviderMenuOpen(false);
    setProviderSearch('');
    setBaseUrl(editingModel?.baseUrl ?? '');
    setApiKey(editingModel?.apiKey ?? '');
    setShowApiKey(false);
    setManualModelName(editingModel?.modelName ?? '');
    setSelectedModels(editingModel ? [editingModel.modelName] : []);
    setProbedModels([]);
    setModelSearch('');
    setProbing(false);
    setProbeStatus({ type: 'idle', message: '' });
    setCapabilities(editingModel?.capabilities ?? DEFAULT_CAPABILITIES);
    setInputContext(editingModel?.inputContext ?? '');
    setOutputMaxTokens(editingModel?.outputMaxTokens ?? '');
    lastAutoProbedKeyRef.current = '';
  }, [open, editingModel]);

  useEffect(() => {
    if (!providerMenuOpen) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setProviderMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [providerMenuOpen]);

  const filteredProviders = useMemo(() => {
    const q = providerSearch.trim().toLowerCase();
    if (!q) return BUILTIN_PROVIDERS;
    return BUILTIN_PROVIDERS.filter(
      (p) =>
        p.name.toLowerCase().includes(q) ||
        p.displayName.toLowerCase().includes(q) ||
        p.keywords.some((k) => k.toLowerCase().includes(q)),
    );
  }, [providerSearch]);

  const existingModelSet = useMemo(() => {
    const set = new Set<string>();
    for (const m of existingModels) {
      if (m.providerId === providerId && m.id !== editingModel?.id) {
        set.add(m.modelName);
      }
    }
    return set;
  }, [existingModels, providerId, editingModel?.id]);

  // Only real probed models (plus user-added/selected models), never fake hardcoded presets
  const candidateModels = useMemo(() => {
    const unique = Array.from(new Set([...selectedModels, ...probedModels]));
    const q = modelSearch.trim().toLowerCase();
    if (!q) return unique;
    return unique.filter((m) => m.toLowerCase().includes(q));
  }, [probedModels, selectedModels, modelSearch]);

  const runProbe = async (targetProviderId = providerId, targetKey = apiKey, targetUrl = baseUrl) => {
    if (!targetProviderId) {
      setProbeStatus({ type: 'error', message: '请先选择厂商' });
      return;
    }
    setProbing(true);
    setProbeStatus({ type: 'idle', message: '' });

    const result = await probeProviderModels({
      providerId: targetProviderId,
      baseUrl: targetUrl,
      apiKey: targetKey,
    });

    setProbing(false);
    if (result.ok) {
      setProbedModels(result.models);
      const countText =
        result.models.length > 0
          ? `连接成功${result.latencyMs ? ` (${result.latencyMs}ms)` : ''}，已探测到 ${result.models.length} 个可用模型`
          : `连接成功${result.latencyMs ? ` (${result.latencyMs}ms)` : ''}，未返回模型列表，可手动输入模型名称`;
      setProbeStatus({ type: 'success', message: countText });
      if (isEditing && !manualModelName && result.models.length > 0) {
        setManualModelName(result.models[0]);
      }
    } else {
      setProbedModels([]);
      if (!isEditing) {
        setSelectedModels([]);
      }
      setProbeStatus({
        type: 'error',
        message: result.error || '连接探测失败，请检查密钥或网络配置',
      });
    }
  };

  // Built-in provider auto-probe once user inputs a plausible API key (debounced) or switches to Ollama
  useEffect(() => {
    if (!open || !providerId || isCustom) return;
    const provider = getProviderById(providerId);
    if (!provider) return;

    const trimmedKey = apiKey.trim();
    const shouldAutoProbe = !provider.requiresApiKey || trimmedKey.length >= 16;
    if (!shouldAutoProbe) return;

    const probeSignature = `${providerId}:${trimmedKey}`;
    if (lastAutoProbedKeyRef.current === probeSignature) return;

    const timer = window.setTimeout(() => {
      lastAutoProbedKeyRef.current = probeSignature;
      void runProbe(providerId, trimmedKey, '');
    }, 700);

    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, providerId, apiKey, isCustom]);

  const handleSelectProvider = (nextId: string) => {
    setProviderId(nextId);
    setProviderMenuOpen(false);
    setProviderSearch('');
    setProbedModels([]);
    setProbeStatus({ type: 'idle', message: '' });
    if (!isEditing) {
      setSelectedModels([]);
      setManualModelName('');
    }
    lastAutoProbedKeyRef.current = '';
  };

  const toggleModelSelection = (modelId: string) => {
    if (isEditing) {
      setManualModelName(modelId);
      return;
    }
    setSelectedModels((prev) =>
      prev.includes(modelId) ? prev.filter((id) => id !== modelId) : [...prev, modelId],
    );
  };

  const handleAddManualModel = () => {
    const trimmed = manualModelName.trim();
    if (!trimmed) return;
    if (isEditing) {
      setManualModelName(trimmed);
      return;
    }
    setSelectedModels((prev) => (prev.includes(trimmed) ? prev : [...prev, trimmed]));
    setManualModelName('');
  };

  const handleSelectAllVisible = () => {
    const visibleSelectable = candidateModels.filter((m) => !existingModelSet.has(m));
    const allChecked =
      visibleSelectable.length > 0 && visibleSelectable.every((m) => selectedModels.includes(m));
    if (allChecked) {
      setSelectedModels((prev) => prev.filter((m) => !visibleSelectable.includes(m)));
    } else {
      setSelectedModels((prev) => Array.from(new Set([...prev, ...visibleSelectable])));
    }
  };

  const effectiveSaveModels = useMemo(() => {
    if (isEditing) {
      return manualModelName.trim() ? [manualModelName.trim()] : [];
    }
    const extra = manualModelName.trim();
    return extra ? Array.from(new Set([...selectedModels, extra])) : selectedModels;
  }, [isEditing, manualModelName, selectedModels]);

  const canSave =
    Boolean(providerId) &&
    (!isCustom || Boolean(baseUrl.trim())) &&
    (selectedProvider?.requiresApiKey === false || Boolean(apiKey.trim())) &&
    effectiveSaveModels.length > 0;

  const handleSubmit = () => {
    if (!canSave) return;
    const providerLabel = isCustom ? '自定义' : (selectedProvider?.name ?? providerId);
    const now = Date.now();
    const items: CustomModelItem[] = effectiveSaveModels.map((name, idx) => ({
      id:
        isEditing && editingModel
          ? editingModel.id
          : `${providerId}-${name}-${now}-${idx}`,
      providerId,
      providerName: providerLabel,
      baseUrl: isCustom ? baseUrl.trim() : undefined,
      apiKey: apiKey.trim(),
      modelName: name,
      capabilities: { ...capabilities },
      inputContext: inputContext.trim() || undefined,
      outputMaxTokens: outputMaxTokens.trim() || undefined,
      createdAt: isEditing && editingModel ? editingModel.createdAt : now + idx,
    }));
    onSave(items, editingModel?.id);
  };

  return (
    <OGDialog open={open} onOpenChange={(next) => !next && onClose()}>
      <OGDialogContent
        showCloseButton={false}
        className="bg-surface-dialog border-border-light flex max-h-[88vh] min-h-[34rem] w-[92vw] max-w-[42rem] flex-col gap-0 overflow-visible rounded-2xl border p-0 shadow-2xl"
      >
        {/* Header */}
        <div className="flex items-center justify-between px-7 pt-6 pb-4">
          <h3 className="text-text-primary text-lg font-semibold">
            {isEditing ? '编辑模型' : '添加模型'}
          </h3>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="text-text-secondary hover:bg-surface-hover hover:text-text-primary rounded-lg p-1.5 transition-colors"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div
          className={cn(
            'flex flex-1 flex-col gap-5 px-7 py-2',
            providerMenuOpen ? 'overflow-visible' : 'overflow-y-auto',
          )}
        >
          {/* Provider Selector */}
          <div className="flex flex-col gap-2" ref={dropdownRef}>
            <div className="flex items-center justify-between gap-2">
              <label className="text-text-secondary text-sm font-medium">模型厂商</label>
              {selectedProvider?.docsUrl && (
                <a
                  href={selectedProvider.docsUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-text-secondary hover:text-text-primary inline-flex items-center gap-1 text-xs transition-colors"
                >
                  <span>查看文档</span>
                  <ExternalLink className="h-3 w-3" />
                </a>
              )}
            </div>

            <div className="relative">
              <button
                type="button"
                data-testid="model-provider-trigger"
                onClick={() => setProviderMenuOpen((v) => !v)}
                className="border-border-medium bg-surface-secondary/60 hover:border-border-heavy text-text-primary flex w-full items-center justify-between rounded-xl border px-3.5 py-2.5 text-sm transition-colors"
              >
                {providerId ? (
                  <span className="flex items-center gap-2.5">
                    <ProviderIcon providerId={providerId} className="h-4 w-4" />
                    <span className="font-medium">
                      {isCustom ? '自定义' : selectedProvider?.displayName}
                    </span>
                  </span>
                ) : (
                  <span className="text-text-tertiary">请选择厂商</span>
                )}
                {providerMenuOpen ? (
                  <ChevronUp className="text-text-secondary h-4 w-4" />
                ) : (
                  <ChevronDown className="text-text-secondary h-4 w-4" />
                )}
              </button>

              {providerMenuOpen && (
                <div
                  data-testid="model-provider-menu"
                  className="bg-surface-dialog border-border-medium absolute top-full right-0 left-0 z-50 mt-2 overflow-hidden rounded-xl border shadow-2xl"
                >
                  <div className="border-border-light border-b p-3">
                    <div className="border-border-medium bg-surface-secondary/70 flex items-center gap-2 rounded-lg border px-3 py-2">
                      <Search className="text-text-tertiary h-4 w-4 shrink-0" />
                      <input
                        type="text"
                        value={providerSearch}
                        onChange={(e) => setProviderSearch(e.target.value)}
                        placeholder="搜索"
                        autoFocus
                        className="text-text-primary placeholder:text-text-tertiary w-full bg-transparent text-sm focus:outline-hidden"
                      />
                    </div>
                  </div>
                  <div className="max-h-72 overflow-y-auto p-2">
                    {filteredProviders.map((provider) => {
                      const active = providerId === provider.id;
                      return (
                        <button
                          key={provider.id}
                          type="button"
                          data-testid={`provider-option-${provider.id}`}
                          onClick={() => handleSelectProvider(provider.id)}
                          className={cn(
                            'hover:bg-surface-hover flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left text-sm transition-colors',
                            active && 'bg-surface-tertiary',
                          )}
                        >
                          <span className="flex items-center gap-3">
                            <ProviderIcon providerId={provider.id} className="h-5 w-5" />
                            <span className="text-text-primary font-medium">{provider.name}</span>
                            {provider.displayName !== provider.name && (
                              <span className="text-text-tertiary text-xs">
                                {provider.displayName.replace(`${provider.name} · `, '').replace(`${provider.name} `, '')}
                              </span>
                            )}
                          </span>
                          {active && <Check className="text-text-primary h-4 w-4" />}
                        </button>
                      );
                    })}

                    <div className="border-border-light my-2 border-t pt-2">
                      <div className="text-text-tertiary px-3 py-1 text-xs">其他</div>
                      <button
                        type="button"
                        data-testid="provider-option-custom"
                        onClick={() => handleSelectProvider(CUSTOM_PROVIDER_ID)}
                        className={cn(
                          'hover:bg-surface-hover flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left text-sm transition-colors',
                          isCustom && 'bg-surface-tertiary',
                        )}
                      >
                        <span className="flex items-center gap-3">
                          <ProviderIcon providerId={CUSTOM_PROVIDER_ID} className="h-5 w-5" />
                          <span className="text-text-primary font-medium">自定义</span>
                        </span>
                        {isCustom && <Check className="text-text-primary h-4 w-4" />}
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Base URL: ONLY shown for Custom provider */}
          {isCustom && (
            <div className="flex flex-col gap-2">
              <label className="text-text-secondary text-sm font-medium">接口地址</label>
              <input
                type="url"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="https://api.example.com/v1"
                data-testid="model-base-url-input"
                className="border-border-medium bg-surface-secondary/60 text-text-primary placeholder:text-text-tertiary focus:border-border-heavy w-full rounded-xl border px-3.5 py-2.5 text-sm focus:outline-hidden"
              />
            </div>
          )}

          {/* API Key + Test & Probe */}
          <div className="flex flex-col gap-2">
            <label className="text-text-secondary text-sm font-medium">
              API Key
              {selectedProvider && !selectedProvider.requiresApiKey && (
                <span className="text-text-tertiary ms-1.5 text-xs font-normal">
                  （本地服务可留空）
                </span>
              )}
            </label>

            <div className="flex items-center gap-2">
              <div className="border-border-medium bg-surface-secondary/60 focus-within:border-border-heavy flex flex-1 items-center rounded-xl border px-3.5">
                <input
                  type={showApiKey ? 'text' : 'password'}
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={
                    selectedProvider && !selectedProvider.requiresApiKey
                      ? '选填，例如 ollama'
                      : '输入你的 API Key'
                  }
                  data-testid="model-api-key-input"
                  className="text-text-primary placeholder:text-text-tertiary w-full bg-transparent py-2.5 text-sm focus:outline-hidden"
                />
                <button
                  type="button"
                  onClick={() => setShowApiKey((v) => !v)}
                  aria-label={showApiKey ? '隐藏密钥' : '显示密钥'}
                  className="text-text-tertiary hover:text-text-primary ms-2 p-1 transition-colors"
                >
                  {showApiKey ? <Eye className="h-4 w-4" /> : <EyeOff className="h-4 w-4" />}
                </button>
              </div>
              <button
                type="button"
                disabled={probing || !providerId}
                onClick={() => void runProbe()}
                data-testid="model-test-probe-button"
                className="border-border-medium bg-surface-secondary/60 hover:bg-surface-hover text-text-primary inline-flex shrink-0 items-center gap-1.5 rounded-xl border px-3.5 py-2.5 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50"
              >
                {probing ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <RefreshCw className="h-3.5 w-3.5" />
                )}
                <span>{probing ? '获取中...' : '获取模型'}</span>
              </button>
            </div>

            {probeStatus.type !== 'idle' && (
              <p
                data-testid="model-probe-status"
                className={cn(
                  'text-xs',
                  probeStatus.type === 'success' ? 'text-green-500' : 'text-red-400',
                )}
              >
                {probeStatus.message}
              </p>
            )}
          </div>

          {/* Model Name + Multi-Select Picker */}
          <div className="flex flex-col gap-2">
            <div className="flex items-center justify-between">
              <label className="text-text-secondary text-sm font-medium">模型名称</label>
              {!isEditing && selectedModels.length > 0 && (
                <span className="text-text-secondary text-xs">
                  已选 <strong className="text-text-primary">{selectedModels.length}</strong> 个
                </span>
              )}
            </div>

            {/* Custom provider or editing mode or no provider yet: show text input */}
            {(isCustom || isEditing || !providerId) && (
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  value={manualModelName}
                  onChange={(e) => setManualModelName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !isEditing) {
                      e.preventDefault();
                      handleAddManualModel();
                    }
                  }}
                  placeholder="输入模型参数值，例如 gpt-4o 或 openai/gpt-4o"
                  data-testid="model-name-input"
                  className="border-border-medium bg-surface-secondary/60 text-text-primary placeholder:text-text-tertiary focus:border-border-heavy flex-1 rounded-xl border px-3.5 py-2.5 text-sm focus:outline-hidden"
                />
                {!isEditing && isCustom && (
                  <button
                    type="button"
                    onClick={handleAddManualModel}
                    disabled={!manualModelName.trim()}
                    className="border-border-medium bg-surface-secondary/60 hover:bg-surface-hover text-text-primary inline-flex shrink-0 items-center gap-1 rounded-xl border px-3 py-2.5 text-sm transition-colors disabled:opacity-40"
                  >
                    <Plus className="h-4 w-4" />
                    <span>加入</span>
                  </button>
                )}
              </div>
            )}

            {/* Multi-select / Probed Model List */}
            {providerId && candidateModels.length > 0 ? (
              <div
                data-testid="model-list-box"
                className="border-border-medium bg-surface-secondary/40 overflow-hidden rounded-xl border"
              >
                <div className="border-border-light flex items-center justify-between gap-2 border-b px-3 py-2">
                  <div className="flex flex-1 items-center gap-1.5">
                    <Search className="text-text-tertiary h-3.5 w-3.5 shrink-0" />
                    <input
                      type="text"
                      value={modelSearch}
                      onChange={(e) => setModelSearch(e.target.value)}
                      placeholder={`筛选已获取的 ${probedModels.length || candidateModels.length} 个模型...`}
                      className="text-text-primary placeholder:text-text-tertiary w-full bg-transparent text-xs focus:outline-hidden"
                    />
                  </div>
                  {!isEditing && (
                    <button
                      type="button"
                      onClick={handleSelectAllVisible}
                      className="text-text-secondary hover:text-text-primary shrink-0 text-xs transition-colors"
                    >
                      全选/取消
                    </button>
                  )}
                </div>

                <div className="max-h-60 overflow-y-auto p-2">
                  {candidateModels.map((modelId) => {
                    const alreadyAdded = existingModelSet.has(modelId);
                    const checked = isEditing
                      ? manualModelName === modelId
                      : selectedModels.includes(modelId);
                    return (
                      <button
                        key={modelId}
                        type="button"
                        disabled={alreadyAdded}
                        onClick={() => toggleModelSelection(modelId)}
                        className={cn(
                          'hover:bg-surface-hover flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm transition-colors',
                          checked && 'bg-surface-tertiary',
                          alreadyAdded && 'cursor-not-allowed opacity-50',
                        )}
                      >
                        <span className="flex min-w-0 items-center gap-2">
                          <span
                            className={cn(
                              'flex h-4 w-4 shrink-0 items-center justify-center rounded border',
                              checked
                                ? 'border-text-primary bg-text-primary text-surface-primary'
                                : 'border-border-heavy bg-transparent',
                            )}
                          >
                            {checked && <Check className="h-3 w-3" />}
                          </span>
                          <span className="text-text-primary truncate font-mono">{modelId}</span>
                        </span>
                        {alreadyAdded && (
                          <span className="text-text-tertiary shrink-0 text-[11px]">已添加</span>
                        )}
                      </button>
                    );
                  })}
                </div>
              </div>
            ) : (
              providerId &&
              !isCustom &&
              !isEditing && (
                <div
                  data-testid="model-probe-empty-hint"
                  className="border-border-medium bg-surface-secondary/30 text-text-tertiary rounded-xl border border-dashed px-3.5 py-4 text-center text-xs"
                >
                  {probing
                    ? '正在探测可用模型...'
                    : selectedProvider?.requiresApiKey === false
                      ? '点击「获取模型」以探测本地 Ollama 已安装的可用模型'
                      : '输入 API Key 后将自动获取，或点击「获取模型」拉取可用模型列表'}
                </div>
              )
            )}
          </div>

          {/* Advanced Configuration: ONLY for Custom provider (matching WorkBuddy) */}
          {isCustom && (
            <div data-testid="model-advanced-config" className="flex flex-col gap-3 pt-1">
              <div className="text-text-secondary text-sm font-medium">高级配置</div>

              <div className="flex flex-wrap items-center gap-x-5 gap-y-2.5">
                {(
                  [
                    ['toolCalling', '工具调用'],
                    ['imageInput', '图片输入'],
                    ['thinkingMode', '思考模式'],
                    ['customProtocol', '自定义协议'],
                  ] as const
                ).map(([key, label]) => {
                  const checked = capabilities[key];
                  return (
                    <label
                      key={key}
                      className="text-text-primary flex cursor-pointer items-center gap-2 text-sm select-none"
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) =>
                          setCapabilities((prev) => ({ ...prev, [key]: e.target.checked }))
                        }
                        className="accent-text-primary h-4 w-4 rounded"
                      />
                      <span>{label}</span>
                    </label>
                  );
                })}
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="flex flex-col gap-1.5">
                  <label className="text-text-secondary text-xs font-medium">输入</label>
                  <input
                    type="text"
                    value={inputContext}
                    onChange={(e) => setInputContext(e.target.value)}
                    placeholder="使用默认值"
                    className="border-border-medium bg-surface-secondary/60 text-text-primary placeholder:text-text-tertiary focus:border-border-heavy w-full rounded-xl border px-3 py-2 text-sm focus:outline-hidden"
                  />
                  <div className="flex flex-wrap gap-2 pt-0.5">
                    {INPUT_CONTEXT_PRESETS.map((preset) => (
                      <button
                        key={preset}
                        type="button"
                        onClick={() => setInputContext(preset)}
                        className={cn(
                          'text-xs transition-colors',
                          inputContext === preset
                            ? 'text-text-primary font-semibold underline'
                            : 'text-text-secondary hover:text-text-primary',
                        )}
                      >
                        {preset}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex flex-col gap-1.5">
                  <label className="text-text-secondary text-xs font-medium">输出</label>
                  <input
                    type="text"
                    value={outputMaxTokens}
                    onChange={(e) => setOutputMaxTokens(e.target.value)}
                    placeholder="使用默认值"
                    className="border-border-medium bg-surface-secondary/60 text-text-primary placeholder:text-text-tertiary focus:border-border-heavy w-full rounded-xl border px-3 py-2 text-sm focus:outline-hidden"
                  />
                  <div className="flex flex-wrap gap-2 pt-0.5">
                    {OUTPUT_TOKEN_PRESETS.map((preset) => (
                      <button
                        key={preset}
                        type="button"
                        onClick={() => setOutputMaxTokens(preset)}
                        className={cn(
                          'text-xs transition-colors',
                          outputMaxTokens === preset
                            ? 'text-text-primary font-semibold underline'
                            : 'text-text-secondary hover:text-text-primary',
                        )}
                      >
                        {preset}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="border-border-light flex items-center justify-end gap-3 border-t px-7 py-4">
          <button
            type="button"
            onClick={onClose}
            className="border-border-medium bg-surface-secondary/60 hover:bg-surface-hover text-text-primary rounded-xl border px-4 py-2 text-sm font-medium transition-colors"
          >
            取消
          </button>
          <button
            type="button"
            disabled={!canSave}
            onClick={handleSubmit}
            data-testid="model-modal-save"
            className="bg-text-primary text-surface-primary hover:opacity-90 rounded-xl px-5 py-2 text-sm font-medium transition-opacity disabled:cursor-not-allowed disabled:opacity-40"
          >
            {isEditing
              ? '保存'
              : effectiveSaveModels.length > 1
                ? `保存 (${effectiveSaveModels.length})`
                : '保存'}
          </button>
        </div>
      </OGDialogContent>
    </OGDialog>
  );
}
