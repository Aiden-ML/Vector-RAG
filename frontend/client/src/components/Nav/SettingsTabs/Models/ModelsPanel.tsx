import { useCallback, useEffect, useState } from 'react';
import { Link2, Loader2, Pencil, Trash2 } from 'lucide-react';
import { useToastContext } from '@librechat/client';
import { vectorApi, type ModelProtocol } from '~/services/vectorApi';
import {
  fetchServerModels,
  getProviderById,
  type CustomModelItem,
} from './providers';
import { ProviderIcon } from './ProviderIcon';
import { ModelModal } from './ModelModal';

export default function ModelsPanel() {
  const { showToast } = useToastContext();
  const [models, setModels] = useState<CustomModelItem[]>([]);
  const [modalOpen, setModalOpen] = useState(false);
  const [editingModel, setEditingModel] = useState<CustomModelItem | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [backendOffline, setBackendOffline] = useState(false);
  const [waking, setWaking] = useState(false);

  const reloadModels = useCallback(async (triggerWake = false) => {
    try {
      if (triggerWake) {
        setWaking(true);
        await fetch('/api/services/vector-api/wake', { method: 'POST' }).catch(() => undefined);
      }
      const list = await fetchServerModels();
      setModels(list);
      setBackendOffline(false);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (msg.includes('502') || msg.includes('503') || msg.includes('Failed to fetch')) {
        setBackendOffline(true);
      } else {
        showToast({
          message: `加载模型列表失败：${msg}`,
          status: 'error',
        });
      }
    } finally {
      setWaking(false);
    }
  }, [showToast]);

  useEffect(() => {
    void reloadModels();
  }, [reloadModels]);

  const handleOpenAdd = () => {
    setEditingModel(null);
    setModalOpen(true);
  };

  const handleOpenEdit = (item: CustomModelItem) => {
    setEditingModel(item);
    setModalOpen(true);
  };

  const handleSave = async (items: CustomModelItem[], editingId?: string) => {
    try {
      if (editingId) {
        const updated = items[0];
        const builtin = getProviderById(updated.providerId);
        await vectorApi.updateUserModel(editingId, {
          name: updated.modelName,
          provider_id: updated.providerId,
          protocol: (builtin?.protocol ?? 'openai') as ModelProtocol,
          model_id: updated.modelName,
          base_url: updated.baseUrl || builtin?.baseUrl || 'https://api.openai.com/v1',
          api_key: updated.apiKey && !updated.apiKey.includes('...') ? updated.apiKey : undefined,
          extra: {
            providerName: updated.providerName,
            capabilities: updated.capabilities,
            inputContext: updated.inputContext,
            outputMaxTokens: updated.outputMaxTokens,
          },
        });
        showToast({ message: `已更新模型 ${updated.modelName}`, status: 'success' });
      } else {
        const existingKeys = new Set(models.map((m) => `${m.providerId}::${m.modelName}`));
        const uniqueNew = items.filter((m) => !existingKeys.has(`${m.providerId}::${m.modelName}`));
        for (const item of uniqueNew) {
          const builtin = getProviderById(item.providerId);
          await vectorApi.createUserModel({
            name: item.modelName,
            provider_id: item.providerId,
            protocol: (builtin?.protocol ?? 'openai') as ModelProtocol,
            model_id: item.modelName,
            base_url: item.baseUrl || builtin?.baseUrl || 'https://api.openai.com/v1',
            api_key: item.apiKey || undefined,
            extra: {
              providerName: item.providerName,
              capabilities: item.capabilities,
              inputContext: item.inputContext,
              outputMaxTokens: item.outputMaxTokens,
            },
          });
        }
        showToast({
          message:
            uniqueNew.length > 1
              ? `已添加 ${uniqueNew.length} 个模型`
              : `已添加模型 ${uniqueNew[0]?.modelName ?? ''}`,
          status: 'success',
        });
      }
      await reloadModels();
      setModalOpen(false);
      setEditingModel(null);
    } catch (err) {
      showToast({
        message: `保存模型失败：${err instanceof Error ? err.message : String(err)}`,
        status: 'error',
      });
    }
  };

  const handleDelete = async (item: CustomModelItem) => {
    try {
      await vectorApi.deleteUserModel(item.id);
      await reloadModels();
      showToast({ message: `已删除模型 ${item.modelName}`, status: 'info' });
    } catch (err) {
      showToast({
        message: `删除模型失败：${err instanceof Error ? err.message : String(err)}`,
        status: 'error',
      });
    }
  };

  const handleTestConnection = async (item: CustomModelItem) => {
    setTestingId(item.id);
    try {
      const data = await vectorApi.probeSavedModel(item.id);
      if (data.ok) {
        showToast({
          message: `${item.modelName} 连接正常${data.latency_ms ? ` (${data.latency_ms}ms)` : ''}`,
          status: 'success',
        });
      } else {
        showToast({
          message: `${item.modelName} 连接失败：${data.error || '请检查配置'}`,
          status: 'error',
        });
      }
    } catch (err) {
      showToast({
        message: `${item.modelName} 连接失败：${err instanceof Error ? err.message : '请检查配置'}`,
        status: 'error',
      });
    } finally {
      setTestingId(null);
    }
  };

  const handleSetDefault = async (item: CustomModelItem) => {
    try {
      await vectorApi.updateUserModel(item.id, { is_default: true });
      await reloadModels();
      window.dispatchEvent(new CustomEvent('vector-models-updated'));
      showToast({ message: `已将 ${item.modelName} 设为当前默认对话模型`, status: 'success' });
    } catch (err) {
      showToast({
        message: `设置默认模型失败：${err instanceof Error ? err.message : String(err)}`,
        status: 'error',
      });
    }
  };

  return (
    <div className="flex flex-col">
      {/* Header matching WorkBuddy style */}
      <div className="flex items-start justify-between gap-4 pb-4">
        <div className="min-w-0">
          <h3 className="text-text-primary text-sm font-semibold">自定义模型</h3>
          <p className="text-text-secondary mt-1 text-xs leading-relaxed">
            内置厂商无需填写接口地址，输入 API Key 后支持自动探测可用模型并多选添加；也支持自定义 OpenAI 兼容接口。
          </p>
        </div>
        <button
          type="button"
          onClick={handleOpenAdd}
          data-testid="models-add-button"
          className="border-border-medium bg-surface-secondary/70 hover:bg-surface-hover text-text-primary shrink-0 rounded-xl border px-3.5 py-2 text-sm font-medium transition-colors"
        >
          添加模型
        </button>
      </div>

      {backendOffline && (
        <div className="mb-4 flex items-center justify-between gap-3 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2.5 text-xs">
          <div className="text-text-primary">
            <span className="font-medium">Vector 后端模型服务当前未连接或处于休眠状态</span>
            <span className="text-text-secondary ml-1.5">
              （需启动 8000 端口后端服务以读写持久化模型列表）
            </span>
          </div>
          <button
            type="button"
            disabled={waking}
            onClick={() => void reloadModels(true)}
            className="shrink-0 rounded-lg bg-emerald-600 px-3 py-1 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            {waking ? '唤醒中…' : '唤醒并重试'}
          </button>
        </div>
      )}

      {/* Model List */}
      <div className="border-border-light border-t">
        {models.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2 py-10 text-center">
            <p className="text-text-secondary text-sm">暂未添加自定义模型</p>
            <p className="text-text-tertiary text-xs">
              点击右上角「添加模型」，选择厂商并输入密钥即可自动探测可用模型。
            </p>
          </div>
        ) : (
          <ul className="divide-border-light divide-y">
            {models.map((item) => {
              const builtin = getProviderById(item.providerId);
              const subtitle = builtin?.displayName ?? item.providerName;
              const isTesting = testingId === item.id;
              return (
                <li
                  key={item.id}
                  data-testid={`custom-model-row-${item.modelName}`}
                  className="flex items-center justify-between gap-3 py-3.5"
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <ProviderIcon providerId={item.providerId} className="h-5 w-5" />
                    <span className="text-text-primary truncate text-sm font-semibold">
                      {item.modelName}
                    </span>
                    <span className="text-text-tertiary truncate text-sm">{subtitle}</span>
                  </div>

                  <div className="flex shrink-0 items-center gap-1">
                    {item.isDefault ? (
                      <span className="rounded-md bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-400">
                        当前默认
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => void handleSetDefault(item)}
                        className="rounded-md border border-border-medium px-2 py-0.5 text-[11px] text-text-secondary hover:bg-surface-hover hover:text-text-primary"
                      >
                        应用到对话
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => handleOpenEdit(item)}
                      title="编辑模型"
                      aria-label={`编辑 ${item.modelName}`}
                      className="text-text-secondary hover:bg-surface-hover hover:text-text-primary rounded-lg p-1.5 transition-colors"
                    >
                      <Pencil className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      disabled={isTesting}
                      onClick={() => void handleTestConnection(item)}
                      title="测试连接"
                      aria-label={`测试 ${item.modelName} 连接`}
                      className="text-text-secondary hover:bg-surface-hover hover:text-text-primary rounded-lg p-1.5 transition-colors disabled:opacity-50"
                    >
                      {isTesting ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Link2 className="h-4 w-4" />
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDelete(item)}
                      title="删除模型"
                      aria-label={`删除 ${item.modelName}`}
                      className="text-text-secondary hover:bg-surface-hover rounded-lg p-1.5 transition-colors hover:text-red-400"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <ModelModal
        open={modalOpen}
        editingModel={editingModel}
        existingModels={models}
        onClose={() => {
          setModalOpen(false);
          setEditingModel(null);
        }}
        onSave={handleSave}
      />
    </div>
  );
}
