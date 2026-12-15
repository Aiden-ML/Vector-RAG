import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import copy from 'copy-to-clipboard';
import { ArrowUpRight, Github, MessageSquare } from 'lucide-react';
import { CopyButton } from '@librechat/chat/components';
import type { TStartupConfig } from 'librechat-data-provider';
import { useGetStartupConfig } from '~/data-provider';
import { useLocalize } from '~/hooks';

const UNKNOWN_PLACEHOLDER = '—';
const PROJECT_REPOSITORY = 'https://github.com/Aiden-ML/Vector-RAG';

const PROJECT_LINKS = [
  { href: PROJECT_REPOSITORY, label: 'com_nav_about_repository', Icon: Github },
  {
    href: `${PROJECT_REPOSITORY}/issues`,
    label: 'com_nav_about_report_issue',
    Icon: MessageSquare,
  },
] as const;

function formatBuildDate(raw: string | null | undefined): string {
  if (!raw) {
    return UNKNOWN_PLACEHOLDER;
  }
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) {
    return raw;
  }
  return date
    .toISOString()
    .replace('T', ' ')
    .replace(/\.\d{3}Z$/, ' UTC');
}

function buildDiagnosticsBlob(buildInfo: TStartupConfig['buildInfo'] | undefined): string {
  const lines: string[] = [
    'Vector RAG',
    `Commit: ${buildInfo?.commit ?? UNKNOWN_PLACEHOLDER}`,
    `Branch: ${buildInfo?.branch ?? UNKNOWN_PLACEHOLDER}`,
    `Build date: ${formatBuildDate(buildInfo?.buildDate)}`,
    `User agent: ${typeof navigator !== 'undefined' ? navigator.userAgent : UNKNOWN_PLACEHOLDER}`,
  ];
  return lines.join('\n');
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-4 py-2.5 first:pt-0 last:pb-0">
      <dt className="text-text-secondary">{label}</dt>
      <dd className="text-text-primary text-end font-mono text-xs break-all">{value}</dd>
    </div>
  );
}

function About() {
  const localize = useLocalize();
  const { data: startupConfig } = useGetStartupConfig();
  const [isCopied, setIsCopied] = useState(false);
  const copyResetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const buildInfo = startupConfig?.buildInfo;

  const diagnosticsBlob = useMemo(() => buildDiagnosticsBlob(buildInfo), [buildInfo]);

  useEffect(
    () => () => {
      if (copyResetTimerRef.current) {
        clearTimeout(copyResetTimerRef.current);
      }
    },
    [],
  );

  const handleCopy = useCallback(() => {
    const succeeded = copy(diagnosticsBlob, { format: 'text/plain' });
    if (!succeeded) {
      return;
    }
    setIsCopied(true);
    if (copyResetTimerRef.current) {
      clearTimeout(copyResetTimerRef.current);
    }
    copyResetTimerRef.current = setTimeout(() => setIsCopied(false), 2000);
  }, [diagnosticsBlob]);

  return (
    <div className="text-text-primary flex flex-col text-sm">
      <div className="border-border-light mb-5 flex flex-col items-center gap-5 border-b px-2 pt-3 pb-6">
        <div className="flex w-full flex-col items-center gap-1.5">
          <img
            src="assets/vector-rag-icon.svg"
            alt=""
            width={64}
            height={64}
            className="dark:hidden"
          />
          <img
            src="assets/vector-rag-icon-dark.svg"
            alt=""
            width={64}
            height={64}
            className="hidden dark:block"
          />
          <h3 className="w-52 max-w-full">
            <span className="sr-only">Vector RAG</span>
            <img
              src="assets/vector-rag-wordmark.svg"
              alt=""
              width={514}
              height={90}
              className="h-auto w-full dark:hidden"
            />
            <img
              src="assets/vector-rag-wordmark-dark.svg"
              alt=""
              width={514}
              height={90}
              className="hidden h-auto w-full dark:block"
            />
          </h3>
        </div>

        <div className="flex flex-wrap justify-center gap-2">
          {PROJECT_LINKS.map(({ href, label, Icon }) => (
            <a
              key={href}
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="border-border-light bg-surface-secondary text-text-primary hover:bg-surface-tertiary focus-visible:ring-border-heavy inline-flex min-h-9 items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none"
            >
              <Icon aria-hidden="true" className="size-4 shrink-0" />
              {localize(label)}
              <ArrowUpRight aria-hidden="true" className="text-text-secondary size-3 shrink-0" />
            </a>
          ))}
        </div>
      </div>

      <dl className="divide-border-light flex flex-col divide-y">
        <Row
          label={localize('com_nav_about_commit')}
          value={buildInfo?.commitShort ?? UNKNOWN_PLACEHOLDER}
        />
        <Row
          label={localize('com_nav_about_branch')}
          value={buildInfo?.branch ?? UNKNOWN_PLACEHOLDER}
        />
        <Row
          label={localize('com_nav_about_build_date')}
          value={formatBuildDate(buildInfo?.buildDate)}
        />
      </dl>

      <div className="border-border-light mt-4 flex flex-col items-start gap-3 border-t pt-4 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
        <p className="text-text-secondary min-w-0 flex-1 text-xs">
          {localize('com_nav_about_diagnostics_description')}
        </p>
        <CopyButton
          isCopied={isCopied}
          onClick={handleCopy}
          label={localize('com_nav_about_diagnostics_copy')}
          className="border-border-light bg-surface-secondary text-text-primary hover:bg-surface-tertiary ms-0 shrink-0 gap-2 self-start rounded-lg border px-3 py-1.5 text-xs font-medium sm:self-auto"
        />
        <span className="sr-only" role="status" aria-live="polite" aria-atomic="true">
          {isCopied ? localize('com_ui_copied') : ''}
        </span>
      </div>
    </div>
  );
}

export default memo(About);
