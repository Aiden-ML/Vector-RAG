import { memo } from 'react';
import { useSetRecoilState, useRecoilValue } from 'recoil';
import VectorCommandMenu from './VectorCommandMenu';
import store from '~/store';

function PromptsCommand({
  index,
  textAreaRef,
}: {
  index: number;
  textAreaRef: React.MutableRefObject<HTMLTextAreaElement | null>;
  submitPrompt: (textPrompt: string) => void;
}) {
  const showPromptsPopover = useRecoilValue(store.showPromptsPopoverFamily(index));
  const setShowPromptsPopover = useSetRecoilState(store.showPromptsPopoverFamily(index));

  if (!showPromptsPopover) {
    return null;
  }

  return (
    <VectorCommandMenu
      mode="slash"
      textAreaRef={textAreaRef}
      onClose={() => setShowPromptsPopover(false)}
    />
  );
}

export default memo(PromptsCommand);
