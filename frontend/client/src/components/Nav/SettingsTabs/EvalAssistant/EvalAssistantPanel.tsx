import { useAtom } from 'jotai';
import { useTranslation } from 'react-i18next';
import { ComposerModelPicker } from '~/components/Chat/Input/Composer/VectorPermissionsAndEffort';
import {
  EVAL_ASSISTANT_MODEL_KEY,
  evalAssistantEnabledAtom,
} from '~/components/EvalHub/EvalAssistant';

export default function EvalAssistantPanel() {
  const { i18n } = useTranslation();
  const isZh = (i18n.resolvedLanguage || i18n.language || 'zh').startsWith('zh');
  const [isEnabled, setIsEnabled] = useAtom(evalAssistantEnabledAtom);
  return (
    <div className="space-y-3 text-sm">
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={isEnabled}
          onChange={(event) => setIsEnabled(event.target.checked)}
        />
        {isZh ? '在评测看板显示助手' : 'Show the assistant in Evaluation Hub'}
      </label>
      <h3 className="font-medium">{isZh ? '评测助手模型' : 'Evaluation assistant model'}</h3>
      <ComposerModelPicker
        storageKey={EVAL_ASSISTANT_MODEL_KEY}
        fallbackStorageKey={EVAL_ASSISTANT_MODEL_KEY}
        testId="eval-assistant-settings-model-trigger"
        allowDefault
      />
      <p className="text-text-secondary">
        {isZh
          ? '助手使用统一模型目录。选择评测运行后，助手可读取该账户的指标、样本计数和阈值进行分析。'
          : 'The assistant uses your shared model catalog. Select a run to analyze its metrics, sample counts, and thresholds.'}
      </p>
    </div>
  );
}
