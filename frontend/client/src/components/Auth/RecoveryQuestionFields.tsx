import { useTranslation } from 'react-i18next';

// IDs match the server's fixed question catalog. Keep stored IDs stable when editing copy.
const questions = [
  ['你为一座虚构岛屿起的全名是什么？', 'What full name did you give an imaginary island?'],
  ['你为一本不存在的小说起的书名是什么？', 'What title did you give a book that does not exist?'],
  ['你为一支虚构乐队起的全名是什么？', 'What full name did you give an imaginary band?'],
  ['你为一颗虚构行星起的全名是什么？', 'What full name did you give an imaginary planet?'],
  ['你为一家虚构书店设计的招牌是什么？', 'What does the sign for your imaginary bookstore say?'],
  ['你为一艘虚构飞船起的全名是什么？', 'What full name did you give an imaginary spaceship?'],
  ['你为一座虚构图书馆写的标语是什么？', 'What motto did you write for an imaginary library?'],
  ['你为一种虚构植物起的全名是什么？', 'What full name did you give an imaginary plant?'],
  ['你为一场虚构探险起的代号是什么？', 'What code name did you give an imaginary expedition?'],
  ['你为一部虚构电影写的片名是什么？', 'What title did you write for an imaginary movie?'],
] as const;

export type RecoveryAnswer = { questionId: string; answer: string };

export const emptyRecoveryAnswers = (count: number): RecoveryAnswer[] =>
  Array.from({ length: count }, () => ({ questionId: '', answer: '' }));

/** Renders distinct preset questions and masks their answers as recovery secrets. */
export default function RecoveryQuestionFields({
  answers,
  onChange,
  fieldClass,
}: {
  answers: RecoveryAnswer[];
  onChange: (answers: RecoveryAnswer[]) => void;
  fieldClass: string;
}) {
  const { i18n } = useTranslation();
  const isZh = i18n.language.startsWith('zh');
  return answers.map((row, index) => (
    <fieldset key={index} className="min-w-0 space-y-2">
      <legend className="mb-1 text-sm font-medium">
        {isZh ? `密保问题 ${index + 1}` : `Recovery question ${index + 1}`}
      </legend>
      <select
        value={row.questionId}
        required
        aria-label={isZh ? `选择第 ${index + 1} 道密保题` : `Choose recovery question ${index + 1}`}
        className={fieldClass}
        onChange={(event) =>
          onChange(
            answers.map((entry, position) =>
              position === index ? { questionId: event.target.value, answer: '' } : entry,
            ),
          )
        }
      >
        <option value="">{isZh ? '选择一道题目' : 'Choose a question'}</option>
        {questions.map(([zh, en], questionIndex) => {
          const questionId = String(questionIndex + 1);
          return (
            <option
              key={questionId}
              value={questionId}
              disabled={answers.some(
                (entry, position) => position !== index && entry.questionId === questionId,
              )}
            >
              {isZh ? zh : en}
            </option>
          );
        })}
      </select>
      <input
        aria-label={isZh ? `第 ${index + 1} 道题的答案` : `Answer to question ${index + 1}`}
        placeholder={isZh ? '输入答案' : 'Enter your answer'}
        type="password"
        autoComplete="off"
        minLength={12}
        maxLength={128}
        required
        value={row.answer}
        className={fieldClass}
        onChange={(event) =>
          onChange(
            answers.map((entry, position) =>
              position === index ? { ...entry, answer: event.target.value } : entry,
            ),
          )
        }
      />
    </fieldset>
  ));
}
