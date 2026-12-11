import { useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, Edit3 } from 'lucide-react';
import { cn } from '~/utils';

/**
 * Custom dark-native Select Popover (replaces ugly native Windows white <select> & double arrows).
 */
export function DarkSelect({
  value,
  onChange,
  options,
  testId,
  align = 'left',
  className,
}: {
  value: string;
  onChange: (val: string) => void;
  options: Array<{ value: string; label: string }>;
  testId?: string;
  align?: 'left' | 'right';
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const activeLabel = options.find((o) => o.value === value)?.label ?? value;

  return (
    <div ref={rootRef} className={cn('relative inline-block', className)}>
      <button
        type="button"
        data-testid={testId}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="border-border-light bg-surface-primary/70 hover:bg-surface-hover text-text-primary inline-flex h-7 w-full items-center justify-between gap-2 rounded-lg border px-2.5 text-xs transition-colors"
      >
        <span className="truncate">{activeLabel}</span>
        <ChevronDown
          className={cn(
            'text-text-tertiary h-3.5 w-3.5 shrink-0 transition-transform',
            open && 'rotate-180',
          )}
        />
      </button>

      {open && (
        <div
          role="listbox"
          className={cn(
            'border-border-light bg-[rgb(var(--surface-popover))] absolute top-full z-50 mt-1 min-w-full rounded-xl border p-1 shadow-2xl',
            align === 'right' ? 'right-0' : 'left-0',
          )}
        >
          {options.map((opt) => {
            const selected = opt.value === value;
            return (
              <button
                key={opt.value}
                type="button"
                role="option"
                aria-selected={selected}
                onClick={() => {
                  onChange(opt.value);
                  setOpen(false);
                }}
                className={cn(
                  'flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors',
                  selected
                    ? 'bg-surface-hover text-text-primary font-medium'
                    : 'text-text-secondary hover:bg-surface-hover/60 hover:text-text-primary',
                )}
              >
                <span className="whitespace-nowrap">{opt.label}</span>
                {selected && <Check className="h-3.5 w-3.5 shrink-0 text-[#6EEDDE]" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

/**
 * Custom dark-native Checkbox (replaces harsh native white Windows checkbox squares).
 */
export function DarkCheckbox({
  checked,
  onChange,
  accent = 'cyan',
  ariaLabel,
  testId,
  className,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  accent?: 'cyan' | 'blue';
  ariaLabel?: string;
  testId?: string;
  className?: string;
}) {
  return (
    <button
      type="button"
      role="checkbox"
      data-testid={testId}
      aria-checked={checked}
      aria-label={ariaLabel}
      onClick={(e) => {
        e.stopPropagation();
        onChange(!checked);
      }}
      className={cn(
        'inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-[5px] border transition-colors',
        checked
          ? accent === 'cyan'
            ? 'border-[#6EEDDE] bg-[#6EEDDE] text-zinc-950'
            : 'border-[#60A5FA] bg-[#60A5FA] text-zinc-950'
          : 'border-border-medium bg-surface-primary/60 hover:border-text-secondary',
        className,
      )}
    >
      {checked && <Check className="h-3 w-3 stroke-[2.75]" />}
    </button>
  );
}

/**
 * Read-first inline editable text cell (renders clean text by default; click to edit).
 */
export function InlineEditableText({
  value,
  placeholder = '点击补充',
  onSave,
  mono = false,
  className,
}: {
  value: string;
  placeholder?: string;
  onSave: (next: string) => void;
  mono?: boolean;
  className?: string;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setDraft(value);
  }, [value]);

  useEffect(() => {
    if (editing) {
      inputRef.current?.focus();
      inputRef.current?.select();
    }
  }, [editing]);

  const commit = () => {
    setEditing(false);
    if (draft !== value) {
      onSave(draft.trim());
    }
  };

  if (editing) {
    return (
      <input
        ref={inputRef}
        type="text"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') commit();
          if (e.key === 'Escape') {
            setDraft(value);
            setEditing(false);
          }
        }}
        className={cn(
          'border-[#60A5FA]/60 bg-surface-primary text-text-primary h-7 w-full min-w-[7rem] rounded-md border px-2 text-xs focus:outline-none',
          mono && 'font-mono text-[11px]',
          className,
        )}
      />
    );
  }

  return (
    <button
      type="button"
      onClick={() => setEditing(true)}
      className={cn(
        'group hover:bg-surface-hover/60 inline-flex max-w-full items-center gap-1.5 rounded-md px-1.5 py-1 text-left transition-colors',
        mono && 'font-mono text-[11px]',
        className,
      )}
    >
      <span
        className={cn(
          'truncate',
          value ? (mono ? 'text-sky-300' : 'text-text-primary') : 'text-text-tertiary',
        )}
      >
        {value || placeholder}
      </span>
      <Edit3 className="text-text-tertiary h-3 w-3 shrink-0 opacity-0 transition-opacity group-hover:opacity-100" />
    </button>
  );
}
