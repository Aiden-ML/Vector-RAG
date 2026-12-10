import { cn } from '~/utils';
import { PROVIDER_ICON_SVGS } from './providerIcons';

interface ProviderIconProps {
  providerId: string;
  className?: string;
}

export function ProviderIcon({ providerId, className }: ProviderIconProps) {
  const svg = PROVIDER_ICON_SVGS[providerId];

  if (!svg) {
    return (
      <span
        className={cn(
          'text-text-primary inline-flex h-5 w-5 shrink-0 items-center justify-center',
          className,
        )}
        aria-hidden="true"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-full w-full">
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M12 3l2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4L12 3z"
          />
        </svg>
      </span>
    );
  }

  return (
    <span
      className={cn(
        'text-text-primary inline-flex h-5 w-5 shrink-0 items-center justify-center overflow-hidden',
        className,
      )}
      aria-hidden="true"
      dangerouslySetInnerHTML={{ __html: svg }}
    />
  );
}
