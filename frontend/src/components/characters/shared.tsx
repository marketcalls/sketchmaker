import { useRef, type KeyboardEvent, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { cn } from '@/lib/utils';
import type { ActionErrorInfo } from './lib';

interface Option<T extends string> {
  value: T;
  label: ReactNode;
  disabled?: boolean;
  title?: string;
}

// Arrow keys move between the options of a radio group, as native radios do.
function useRadioKeys<T extends string>(options: Option<T>[], value: T, onChange: (v: T) => void) {
  const group = useRef<HTMLDivElement>(null);
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
    if (!step) return;
    const enabled = options.filter((o) => !o.disabled);
    if (enabled.length === 0) return;
    e.preventDefault();
    const at = Math.max(0, enabled.findIndex((o) => o.value === value));
    const next = enabled[(at + step + enabled.length) % enabled.length];
    onChange(next.value);
    window.requestAnimationFrame(() => {
      group.current?.querySelector<HTMLButtonElement>(`[data-value="${CSS.escape(next.value)}"]`)?.focus();
    });
  };
  return { group, onKeyDown };
}

// Two or three mutually exclusive modes (Image | Video, Describe | Photos).
export function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
  disabled,
  className,
}: {
  label: string;
  value: T;
  options: Option<T>[];
  onChange: (v: T) => void;
  disabled?: boolean;
  className?: string;
}) {
  const { group, onKeyDown } = useRadioKeys(options, value, onChange);
  return (
    <div
      ref={group}
      role="radiogroup"
      aria-label={label}
      onKeyDown={disabled ? undefined : onKeyDown}
      className={cn('inline-flex rounded-md border border-border bg-secondary/40 p-1', className)}
    >
      {options.map((o) => {
        const active = o.value === value;
        return (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={active}
            data-value={o.value}
            tabIndex={active ? 0 : -1}
            title={o.title}
            disabled={disabled || o.disabled}
            onClick={() => onChange(o.value)}
            className={cn(
              'inline-flex flex-1 items-center justify-center gap-1.5 whitespace-nowrap rounded px-3 py-1.5 text-sm transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-40',
              active ? 'bg-background text-foreground shadow-card' : 'text-muted-foreground hover:text-foreground',
            )}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

// A wrapping row of small choices (aspects, durations, styles, presets).
export function ChoiceChips<T extends string>({
  label,
  value,
  options,
  onChange,
  disabled,
  className,
}: {
  label: string;
  value: T | null;
  options: Option<T>[];
  onChange: (v: T) => void;
  disabled?: boolean;
  className?: string;
}) {
  const current = (value ?? options[0]?.value ?? '') as T;
  const { group, onKeyDown } = useRadioKeys(options, current, onChange);
  return (
    <div
      ref={group}
      role="radiogroup"
      aria-label={label}
      onKeyDown={disabled ? undefined : onKeyDown}
      className={cn('flex flex-wrap gap-1.5', className)}
    >
      {options.map((o) => {
        const active = o.value === value;
        return (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={active}
            data-value={o.value}
            tabIndex={o.value === current ? 0 : -1}
            title={o.title}
            disabled={disabled || o.disabled}
            onClick={() => onChange(o.value)}
            className={cn(
              'inline-flex h-8 items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-40',
              active
                ? 'border-primary/60 bg-primary/10 text-foreground'
                : 'border-border bg-secondary/30 text-muted-foreground hover:border-foreground/30 hover:text-foreground',
            )}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

// A section label (sentence case, muted) with an optional hint on the right.
export function FieldLabel({ htmlFor, children, hint, id }: { htmlFor?: string; children: ReactNode; hint?: ReactNode; id?: string }) {
  return (
    <div className="mb-1.5 flex items-baseline justify-between gap-2">
      <label id={id} htmlFor={htmlFor} className="text-xs font-medium text-muted-foreground">
        {children}
      </label>
      {hint && <span className="text-[11px] text-muted-foreground/80">{hint}</span>}
    </div>
  );
}

// The error of an action, right under it, with the next step when there is one.
export function ActionError({ error, className }: { error: ActionErrorInfo | string | null | undefined; className?: string }) {
  if (!error) return null;
  const info = typeof error === 'string' ? { message: error } : error;
  return (
    <p role="alert" className={cn('text-xs text-destructive', className)}>
      {info.message}
      {info.link && (
        <>
          {' '}
          <Link to={info.link.to} className="font-medium text-foreground underline underline-offset-4">
            {info.link.label}
          </Link>
        </>
      )}
    </p>
  );
}
