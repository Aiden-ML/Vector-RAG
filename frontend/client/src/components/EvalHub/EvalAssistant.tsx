import { useEffect, useState } from 'react';
import { atomWithStorage } from 'jotai/utils';
import { ComposerModelPicker } from '~/components/Chat/Input/Composer/VectorPermissionsAndEffort';
import { vectorApi, type EvalRunSummary } from '~/services/vectorApi';

export const EVAL_ASSISTANT_MODEL_KEY = 'vector_eval_assistant_active_model_v1';
export const evalAssistantEnabledAtom = atomWithStorage('vector_eval_assistant_enabled', true);

export default function EvalAssistant({ isZh }: { isZh: boolean }) {
  const [runs, setRuns] = useState<EvalRunSummary[]>([]);
  const [evalId, setEvalId] = useState('');
  const [message, setMessage] = useState('');
  const [answer, setAnswer] = useState('');
  const [error, setError] = useState('');
  const [isSending, setIsSending] = useState(false);

  useEffect(() => {
    let isActive = true;
    void vectorApi.listEvalRuns(20).then(
      (result) => {
        if (isActive) setRuns(result);
      },
      (cause: Error) => {
        if (isActive) setError(cause.message);
      },
    );
    return () => {
      isActive = false;
    };
  }, []);

  async function sendMessage(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!message.trim() || isSending) return;
    setIsSending(true);
    setError('');
    setAnswer('');
    try {
      const result = await vectorApi.analyzeEvaluation({
        message: message.trim(),
        eval_id: evalId || undefined,
        model_id: localStorage.getItem(EVAL_ASSISTANT_MODEL_KEY) || undefined,
      });
      setAnswer(result.answer);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setIsSending(false);
    }
  }

  return (
    <aside className="border-border-light bg-surface-canvas absolute inset-y-0 right-0 z-10 flex w-full max-w-md flex-col gap-3 overflow-y-auto border-l p-4 md:static">
      <form className="flex flex-col gap-3 text-sm" onSubmit={sendMessage}>
        <select
          aria-label={isZh ? '选取评测运行' : 'Select an evaluation run'}
          className="border-border-light bg-surface-primary w-full rounded-lg border p-2"
          value={evalId}
          onChange={(event) => setEvalId(event.target.value)}
        >
          <option value="">{isZh ? '选择要分析的评测运行' : 'Choose a run to analyze'}</option>
          {runs.map((run) => (
            <option key={run.eval_id} value={run.eval_id}>
              {run.name}
            </option>
          ))}
        </select>
        <textarea
          aria-label={isZh ? '向评测助手提问' : 'Ask the evaluation assistant'}
          placeholder={isZh ? '这轮评测有哪些问题？' : 'What issues did this run reveal?'}
          className="border-border-light bg-surface-primary min-h-24 rounded-lg border p-3"
          value={message}
          onChange={(event) => setMessage(event.target.value)}
        />
        <div className="flex items-center justify-between">
          <ComposerModelPicker
            storageKey={EVAL_ASSISTANT_MODEL_KEY}
            fallbackStorageKey={EVAL_ASSISTANT_MODEL_KEY}
            testId="eval-assistant-model-trigger"
            allowDefault
          />
          <button
            type="submit"
            disabled={!message.trim() || isSending}
            className="bg-surface-secondary rounded-lg px-3 py-2 disabled:opacity-50"
          >
            {isSending ? (isZh ? '正在分析…' : 'Analyzing…') : isZh ? '发送' : 'Send'}
          </button>
        </div>
      </form>
      {error && (
        <p role="alert" className="text-sm text-red-500">
          {error}
        </p>
      )}
      {answer && (
        <p aria-live="polite" className="text-sm whitespace-pre-wrap">
          {answer}
        </p>
      )}
    </aside>
  );
}
