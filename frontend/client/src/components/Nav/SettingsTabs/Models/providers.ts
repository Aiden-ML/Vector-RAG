export type ProviderProtocol = 'openai' | 'anthropic' | 'google' | 'ollama';

export interface BuiltinProvider {
  id: string;
  name: string;
  displayName: string;
  baseUrl: string;
  protocol: ProviderProtocol;
  docsUrl: string;
  requiresApiKey: boolean;
  keywords: string[];
}

export interface CustomModelCapabilities {
  toolCalling: boolean;
  imageInput: boolean;
  thinkingMode: boolean;
  customProtocol: boolean;
}

export interface CustomModelItem {
  id: string;
  providerId: string;
  providerName: string;
  baseUrl?: string;
  apiKey: string;
  modelName: string;
  capabilities: CustomModelCapabilities;
  inputContext?: string;
  outputMaxTokens?: string;
  isDefault?: boolean;
  createdAt: number;
}

/**
 * 12 built-in providers strictly sorted A–Z by English name.
 * Built-in providers do NOT require manual URL input.
 */
export const BUILTIN_PROVIDERS: BuiltinProvider[] = [
  {
    id: 'anthropic',
    name: 'Anthropic',
    displayName: 'Anthropic',
    baseUrl: 'https://api.anthropic.com/v1',
    protocol: 'anthropic',
    docsUrl: 'https://docs.anthropic.com/en/api/getting-started',
    requiresApiKey: true,
    keywords: ['anthropic', 'claude'],
  },
  {
    id: 'aws',
    name: 'AWS',
    displayName: 'AWS Bedrock',
    baseUrl: 'https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1',
    protocol: 'openai',
    docsUrl: 'https://docs.aws.amazon.com/bedrock/latest/userguide/what-is-bedrock.html',
    requiresApiKey: true,
    keywords: ['aws', 'amazon', 'bedrock', 'nova'],
  },
  {
    id: 'deepseek',
    name: 'DeepSeek',
    displayName: 'DeepSeek · 深度求索',
    baseUrl: 'https://api.deepseek.com/v1',
    protocol: 'openai',
    docsUrl: 'https://api-docs.deepseek.com/',
    requiresApiKey: true,
    keywords: ['deepseek', '深度求索', 'ds'],
  },
  {
    id: 'glm',
    name: 'GLM',
    displayName: 'GLM · 智谱开放平台',
    baseUrl: 'https://open.bigmodel.cn/api/paas/v4',
    protocol: 'openai',
    docsUrl: 'https://open.bigmodel.cn/dev/api',
    requiresApiKey: true,
    keywords: ['glm', 'zhipu', '智谱', 'chatglm'],
  },
  {
    id: 'google',
    name: 'Google',
    displayName: 'Google Gemini',
    baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai',
    protocol: 'google',
    docsUrl: 'https://ai.google.dev/gemini-api/docs/openai',
    requiresApiKey: true,
    keywords: ['google', 'gemini', '谷歌'],
  },
  {
    id: 'grok',
    name: 'Grok',
    displayName: 'Grok (xAI)',
    baseUrl: 'https://api.x.ai/v1',
    protocol: 'openai',
    docsUrl: 'https://docs.x.ai/api',
    requiresApiKey: true,
    keywords: ['grok', 'xai', 'twitter'],
  },
  {
    id: 'kimi',
    name: 'Kimi',
    displayName: 'Kimi · 月之暗面',
    baseUrl: 'https://api.moonshot.cn/v1',
    protocol: 'openai',
    docsUrl: 'https://platform.moonshot.cn/docs',
    requiresApiKey: true,
    keywords: ['kimi', 'moonshot', '月之暗面'],
  },
  {
    id: 'meta',
    name: 'Meta',
    displayName: 'Meta Llama',
    baseUrl: 'https://api.llama.com/compat/v1',
    protocol: 'openai',
    docsUrl: 'https://llama.developer.meta.com/docs',
    requiresApiKey: true,
    keywords: ['meta', 'llama'],
  },
  {
    id: 'minimax',
    name: 'MiniMax',
    displayName: 'MiniMax',
    baseUrl: 'https://api.minimaxi.com/v1',
    protocol: 'openai',
    docsUrl: 'https://platform.minimaxi.com/document',
    requiresApiKey: true,
    keywords: ['minimax', '稀宇'],
  },
  {
    id: 'ollama',
    name: 'Ollama',
    displayName: 'Ollama (本地)',
    baseUrl: 'http://127.0.0.1:11434/v1',
    protocol: 'ollama',
    docsUrl: 'https://github.com/ollama/ollama/blob/main/docs/openai.md',
    requiresApiKey: false,
    keywords: ['ollama', 'local', '本地'],
  },
  {
    id: 'openai',
    name: 'OpenAI',
    displayName: 'OpenAI',
    baseUrl: 'https://api.openai.com/v1',
    protocol: 'openai',
    docsUrl: 'https://platform.openai.com/docs/api-reference',
    requiresApiKey: true,
    keywords: ['openai', 'gpt', 'chatgpt'],
  },
  {
    id: 'qwen',
    name: 'Qwen',
    displayName: 'Qwen · 通义千问',
    baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    protocol: 'openai',
    docsUrl: 'https://help.aliyun.com/zh/model-studio',
    requiresApiKey: true,
    keywords: ['qwen', 'dashscope', 'aliyun', '通义千问', '阿里'],
  },
];

export const CUSTOM_PROVIDER_ID = 'custom';
export const STORAGE_KEY = 'vector_custom_models_v1';

export const INPUT_CONTEXT_PRESETS = ['32K', '64K', '128K', '256K'];
export const OUTPUT_TOKEN_PRESETS = ['8K', '16K', '32K', '64K'];

export function getProviderById(providerId: string): BuiltinProvider | undefined {
  return BUILTIN_PROVIDERS.find((p) => p.id === providerId);
}

export function loadSavedModels(): CustomModelItem[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function saveModels(models: CustomModelItem[]): void {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(models));
  window.dispatchEvent(new Event('vector-models-updated'));
}

import { vectorApi, type ModelProtocol, type VectorUserModel } from '~/services/vectorApi';

export interface ProbeResult {
  ok: boolean;
  models: string[];
  latencyMs?: number;
  error?: string;
}

export async function fetchServerModels(): Promise<CustomModelItem[]> {
  const rows: VectorUserModel[] = await vectorApi.listUserModels();
  const mapped: CustomModelItem[] = rows.map((row) => {
    const builtin = getProviderById(row.provider_id);
    const extra = (row.extra || {}) as Record<string, unknown>;
    const caps = (extra.capabilities || {}) as Partial<CustomModelCapabilities>;
    return {
      id: row.id,
      providerId: row.provider_id,
      providerName: builtin?.displayName ?? (String(extra.providerName || row.provider_id)),
      baseUrl: row.base_url,
      apiKey: row.api_key_hint ?? '',
      modelName: row.model_id,
      capabilities: {
        toolCalling: Boolean(caps.toolCalling),
        imageInput: Boolean(caps.imageInput),
        thinkingMode: Boolean(caps.thinkingMode),
        customProtocol: Boolean(caps.customProtocol),
      },
      inputContext: typeof extra.inputContext === 'string' ? extra.inputContext : undefined,
      outputMaxTokens: typeof extra.outputMaxTokens === 'string' ? extra.outputMaxTokens : undefined,
      isDefault: Boolean(row.is_default),
      createdAt: new Date(row.created_at).getTime(),
    };
  });
  saveModels(mapped);
  return mapped;
}

export async function probeProviderModels(params: {
  providerId: string;
  baseUrl?: string;
  apiKey: string;
}): Promise<ProbeResult> {
  const provider = getProviderById(params.providerId);
  const resolvedBaseUrl =
    params.providerId === CUSTOM_PROVIDER_ID
      ? (params.baseUrl ?? '').trim()
      : (provider?.baseUrl ?? '');
  const protocol: ModelProtocol = (provider?.protocol ?? 'openai') as ModelProtocol;

  if (!resolvedBaseUrl) {
    return { ok: false, models: [], error: '请先输入接口地址' };
  }
  if (provider?.requiresApiKey !== false && !params.apiKey.trim()) {
    return { ok: false, models: [], error: '请先输入 API Key' };
  }

  try {
    const data = await vectorApi.probeModelEndpoint({
      provider_id: params.providerId,
      protocol,
      base_url: resolvedBaseUrl,
      api_key: params.apiKey.trim() || undefined,
    });
    return {
      ok: Boolean(data.ok),
      models: Array.isArray(data.models) ? data.models : [],
      latencyMs: data.latency_ms,
      error: data.error,
    };
  } catch (err) {
    return {
      ok: false,
      models: [],
      error: err instanceof Error ? err.message : '网络请求失败',
    };
  }
}
