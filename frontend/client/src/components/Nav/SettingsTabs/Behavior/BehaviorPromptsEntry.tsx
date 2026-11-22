import { Suspense, useState } from 'react';
import { useForm } from 'react-hook-form';
import { NotebookPen } from 'lucide-react';
import {
  Button,
  OGDialog,
  OGDialogContent,
  OGDialogHeader,
  OGDialogTitle,
} from '@librechat/client';
import type { ChatFormValues } from '~/common';
import { lazyWithRecovery } from '~/lib/assets/lazy';
import { ChatFormProvider, PromptGroupsProvider } from '~/Providers';
import { useLocalize } from '~/hooks';

const PromptsPanel = lazyWithRecovery(() => import('~/components/SidePanel/Prompts/Panel'));

export default function BehaviorPromptsEntry() {
  const localize = useLocalize();
  const [open, setOpen] = useState(false);
  const methods = useForm<ChatFormValues>({
    defaultValues: { text: '' },
  });

  return (
    <>
      <div className="flex items-center justify-between gap-4">
        <div className="flex min-w-0 items-start gap-2.5">
          <NotebookPen className="text-text-secondary mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div className="min-w-0">
            <div className="text-text-primary text-sm font-medium">
              {localize('com_ui_prompts')}
            </div>
            <p className="text-text-secondary mt-0.5 text-xs">
              {localize('com_ui_behavior_manage_prompts_desc')}
            </p>
          </div>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => setOpen(true)}
          data-testid="behavior-open-prompts"
          className="shrink-0"
        >
          {localize('com_ui_behavior_manage_prompts')}
        </Button>
      </div>

      {open && (
        <OGDialog open={open} onOpenChange={setOpen}>
          <OGDialogContent className="w-11/12 max-w-3xl shadow-2xl">
            <OGDialogHeader>
              <OGDialogTitle>{localize('com_ui_prompts')}</OGDialogTitle>
            </OGDialogHeader>
            <div className="flex h-[65vh] min-h-[24rem] flex-col overflow-y-auto px-1">
              <ChatFormProvider {...methods}>
                <PromptGroupsProvider>
                  <Suspense fallback={null}>
                    <PromptsPanel />
                  </Suspense>
                </PromptGroupsProvider>
              </ChatFormProvider>
            </div>
          </OGDialogContent>
        </OGDialog>
      )}
    </>
  );
}
