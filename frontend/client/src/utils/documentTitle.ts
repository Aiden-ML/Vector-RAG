export const CHAT_TITLE_IN_TAB_KEY = 'chatTitleInTab';
export const DEFAULT_APP_TITLE = 'Vector RAG';
let documentTitleRevision = 0;

export const getDocumentTitleRevision = (): number => documentTitleRevision;

export { hasRealTitle } from '@librechat/chat';

/** Reads the setting straight from localStorage so non-React callers stay in sync with the atom. */
export const isChatTitleInTabEnabled = (): boolean => false;

/**
 * Keeps the browser tab title permanently fixed to "Vector RAG" across all conversations and routes.
 */
export const setDocumentTitle = (_title?: string | null, _enabled?: boolean): void => {
  if (document.title !== DEFAULT_APP_TITLE) {
    document.title = DEFAULT_APP_TITLE;
  }
  documentTitleRevision += 1;
};
