import { useState } from 'react';
import { Brain } from 'lucide-react';
import {
  Button,
  OGDialog,
  OGDialogContent,
  OGDialogHeader,
  OGDialogTitle,
} from '@librechat/client';
import MemoryPanel from '~/components/SidePanel/Memories/MemoryPanel';
import { useMemoriesQuery } from '~/data-provider';
import { useLocalize } from '~/hooks';

export default function BehaviorMemoryEntry() {
  const localize = useLocalize();
  const [open, setOpen] = useState(false);
  const { data: memData } = useMemoriesQuery();
  const count = memData?.memories?.length ?? 0;

  return (
    <>
      <div className="flex items-center justify-between gap-4">
        <div className="flex min-w-0 items-start gap-2.5">
          <Brain className="text-text-secondary mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="text-text-primary text-sm font-medium">
                {localize('com_ui_memories')}
              </span>
              <span className="bg-surface-tertiary text-text-secondary rounded-full px-2 py-0.5 text-xs">
                {count}
              </span>
            </div>
            <p className="text-text-secondary mt-0.5 text-xs">
              {localize('com_ui_behavior_manage_memories_desc')}
            </p>
          </div>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => setOpen(true)}
          data-testid="behavior-open-memories"
          className="shrink-0"
        >
          {localize('com_ui_behavior_manage_memories')}
        </Button>
      </div>

      {open && (
        <OGDialog open={open} onOpenChange={setOpen}>
          <OGDialogContent className="w-11/12 max-w-3xl shadow-2xl">
            <OGDialogHeader>
              <OGDialogTitle>{localize('com_ui_memories')}</OGDialogTitle>
            </OGDialogHeader>
            <div className="flex h-[65vh] min-h-[24rem] flex-col overflow-hidden">
              <MemoryPanel />
            </div>
          </OGDialogContent>
        </OGDialog>
      )}
    </>
  );
}
