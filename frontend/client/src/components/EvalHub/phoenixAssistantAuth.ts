import { getVectorJwtToken } from '~/services/vectorApi';

const assistantTurn = /^\/phoenix\/v1\/agent_sessions\/[^/]+\/(chat|compact)$/;
const installedFrames = new WeakSet<Document>();
export const EVAL_ASSISTANT_MODEL_STORAGE_KEY = 'vector_eval_assistant_active_model_v1';

/** Use the same signed-in Vector identity for the embedded assistant and model catalog. */
export function installPhoenixAssistantAuth(
  iframe: HTMLIFrameElement,
  getModelConfiguration: () => string | undefined,
) {
  const frame = iframe.contentWindow;
  const doc = iframe.contentDocument;
  if (!frame || !doc || installedFrames.has(doc)) return;
  installedFrames.add(doc);

  const nativeFetch = frame.fetch.bind(frame);
  frame.fetch = (input, init) => {
    const url = new URL(
      typeof input === 'object' && 'url' in input ? input.url : String(input),
      doc.baseURI,
    );
    if (url.origin !== window.location.origin || !assistantTurn.test(url.pathname)) {
      return nativeFetch(input, init);
    }
    const requestHeaders =
      typeof input === 'object' && 'headers' in input ? input.headers : undefined;
    const headers = new Headers(init?.headers ?? requestHeaders);
    const turnToken = getVectorJwtToken();
    const modelConfiguration = getModelConfiguration();
    if (turnToken) headers.set('Authorization', `Bearer ${turnToken}`);
    if (modelConfiguration) headers.set('X-Vector-Assistant-Model', modelConfiguration);
    return nativeFetch(input, { ...init, headers });
  };
}
