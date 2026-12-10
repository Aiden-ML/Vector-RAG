import { useRef } from 'react';
import { OGDialog, OGDialogContent, OGDialogHeader, OGDialogTitle } from '@librechat/client';
import type { RefObject } from 'react';
import BookmarkPanel from '~/components/SidePanel/Bookmarks/BookmarkPanel';
import { useLocalize } from '~/hooks';

export function BookmarksModal({
  open,
  onOpenChange,
  triggerRef,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  triggerRef?: RefObject<HTMLButtonElement | HTMLDivElement | null>;
}) {
  const localize = useLocalize();
  const contentRef = useRef<HTMLDivElement>(null);

  const handleOpenAutoFocus = (event: Event) => {
    event.preventDefault();
    contentRef.current?.focus();
  };

  return (
    <OGDialog open={open} onOpenChange={onOpenChange} triggerRef={triggerRef}>
      <OGDialogContent
        focusOutline="hidden"
        ref={contentRef}
        tabIndex={-1}
        onOpenAutoFocus={handleOpenAutoFocus}
        className="w-11/12 max-w-3xl shadow-2xl"
      >
        <OGDialogHeader>
          <OGDialogTitle>{localize('com_sidepanel_conversation_tags')}</OGDialogTitle>
        </OGDialogHeader>
        <div className="max-h-[65vh] min-h-[20rem] overflow-y-auto px-1">
          <BookmarkPanel />
        </div>
      </OGDialogContent>
    </OGDialog>
  );
}
