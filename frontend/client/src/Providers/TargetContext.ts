import { createContext, useContext } from 'react';
import type { TMessage } from 'librechat-data-provider';
import type useTarget from '~/hooks/Chat/target';

export const TargetContext = createContext<
  Pick<
    ReturnType<typeof useTarget>,
    'ready' | 'pending' | 'failed' | 'denied' | 'missing' | 'retry'
  > & {
    sendVectorMessage?: (text: string) => false | void;
    vectorMessages?: TMessage[];
    vectorDraftId?: string;
    rerunVector?: (messageId: string, text?: string) => false | void;
    stopVectorMessage?: () => void;
    isVectorRunning?: boolean;
    needsDefaultVectorModel?: boolean;
    vectorTargetError?: string;
  }
>({
  ready: false,
  pending: true,
  failed: false,
  denied: false,
  missing: false,
  retry: () => {},
});

export const useTargetContext = () => useContext(TargetContext);
