import { memo } from 'react';
import { useRecoilValue, useSetRecoilState } from 'recoil';
import type { RecoilState } from 'recoil';
import type { ConvoGenerator } from '~/common';
import type { TranslationKeys } from '~/hooks';
import VectorCommandMenu from './VectorCommandMenu';

type MentionProps = {
  index: number;
  popoverAtom: RecoilState<boolean>;
  newConversation: ConvoGenerator;
  textAreaRef: React.MutableRefObject<HTMLTextAreaElement | null>;
  commandChar?: string;
  placeholder?: TranslationKeys;
  includeAssistants?: boolean;
  inPlace?: boolean;
};

const MentionPopoverContainer = memo(function MentionPopoverContainer({
  popoverAtom,
  textAreaRef,
  commandChar = '@',
}: MentionProps) {
  const show = useRecoilValue(popoverAtom);
  const setShowPopover = useSetRecoilState(popoverAtom);

  // Only render the new `@` popover (SubAgent / 知识库 / 数据库); disable legacy `+` model-switch popup
  if (!show || commandChar !== '@') {
    return null;
  }

  return (
    <VectorCommandMenu
      mode="at"
      textAreaRef={textAreaRef}
      onClose={() => setShowPopover(false)}
    />
  );
});

export default MentionPopoverContainer;
