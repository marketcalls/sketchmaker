import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { cn } from '@/lib/utils';
import { isSubmitShortcut } from '@/components/generate';
import { elementOf, type Character } from '@/api/characters';
import { CharacterAvatar } from './CharacterAvatar';
import { elementLabelOf } from './lib';

// "@que" right before the caret: not after a word character or another @.
const ACTIVE_MENTION = /(?:^|[^\w@])@([A-Za-z0-9_]{0,30})$/;
const MAX_SHOWN = 8;

interface MentionState {
  // Where the "@" is in the text.
  start: number;
  query: string;
}

function mentionAt(text: string, caret: number): MentionState | null {
  const match = ACTIVE_MENTION.exec(text.slice(0, caret));
  if (!match) return null;
  return { start: caret - match[1].length - 1, query: match[1].toLowerCase() };
}

interface MentionInputProps {
  id?: string;
  value: string;
  onChange: (value: string) => void;
  characters: Character[];
  // Ctrl+Enter or Cmd+Enter.
  onSubmit?: () => void;
  placeholder?: string;
  maxLength?: number;
  rows?: number;
  disabled?: boolean;
  className?: string;
  'aria-describedby'?: string;
}

/**
 * A prompt box where typing @ opens the user's cast: characters, locations
 * and props, the last two labelled (filtered as they type; arrow keys, Enter
 * or Tab, or a click insert "@handle "). Escape closes the list; Ctrl+Enter
 * submits.
 */
export function MentionInput({
  id,
  value,
  onChange,
  characters,
  onSubmit,
  placeholder,
  maxLength,
  rows = 4,
  disabled,
  className,
  'aria-describedby': describedBy,
}: MentionInputProps) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const listId = useId();
  const [mention, setMention] = useState<MentionState | null>(null);
  const [active, setActive] = useState(0);
  const [dismissed, setDismissed] = useState<number | null>(null);

  const matches = useMemo(() => {
    if (!mention) return [];
    const q = mention.query;
    const scored = characters
      .filter((c) => !c.is_archived && !!c.handle)
      .map((c) => {
        const handle = c.handle.toLowerCase();
        const name = c.name.toLowerCase();
        const rank = !q ? 1 : handle.startsWith(q) ? 0 : name.startsWith(q) ? 1 : handle.includes(q) || name.includes(q) ? 2 : -1;
        return { c, rank };
      })
      .filter((x) => x.rank >= 0)
      .sort((a, b) => a.rank - b.rank || a.c.name.localeCompare(b.c.name));
    return scored.slice(0, MAX_SHOWN).map((x) => x.c);
  }, [mention, characters]);

  const open = !!mention && dismissed !== mention.start && !disabled;
  const activeIndex = Math.min(active, Math.max(0, matches.length - 1));

  // Arrow keys can move below the visible part of the list: keep the highlighted option in view.
  useEffect(() => {
    if (!open || matches.length === 0) return;
    document.getElementById(`${listId}-opt-${activeIndex}`)?.scrollIntoView({ block: 'nearest' });
  }, [open, activeIndex, matches.length, listId]);

  const sync = (text: string, caret: number) => {
    const next = mentionAt(text, caret);
    setMention(next);
    if (!next || next.query !== mention?.query || next.start !== mention?.start) setActive(0);
    if (next?.start !== dismissed) setDismissed(null);
  };

  const insert = (c: Character) => {
    const el = ref.current;
    if (!el || !mention) return;
    const caret = el.selectionStart ?? value.length;
    const before = value.slice(0, mention.start);
    const after = value.slice(caret).replace(/^[A-Za-z0-9_]*/, '');
    const glue = after.startsWith(' ') ? '' : ' ';
    const insertText = `@${c.handle}${glue}`;
    const next = `${before}${insertText}${after}`;
    if (maxLength && next.length > maxLength) return;
    onChange(next);
    setMention(null);
    const pos = before.length + insertText.length + (glue ? 0 : 1);
    window.requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(pos, pos);
    });
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (isSubmitShortcut(e)) {
      e.preventDefault();
      onSubmit?.();
      return;
    }
    if (!open || matches.length === 0) {
      if (open && e.key === 'Escape') {
        e.preventDefault();
        setDismissed(mention?.start ?? null);
      }
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActive((activeIndex + 1) % matches.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive((activeIndex - 1 + matches.length) % matches.length);
    } else if (e.key === 'Enter' || e.key === 'Tab') {
      e.preventDefault();
      insert(matches[activeIndex]);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      setDismissed(mention?.start ?? null);
    }
  };

  const optionId = (i: number) => `${listId}-opt-${i}`;

  return (
    <div className={cn('relative', className)}>
      <textarea
        ref={ref}
        id={id}
        value={value}
        rows={rows}
        maxLength={maxLength}
        disabled={disabled}
        placeholder={placeholder}
        onChange={(e) => {
          onChange(e.target.value);
          sync(e.target.value, e.target.selectionStart ?? e.target.value.length);
        }}
        onKeyDown={onKeyDown}
        onKeyUp={(e) => {
          if (e.key === 'ArrowLeft' || e.key === 'ArrowRight' || e.key === 'Home' || e.key === 'End') {
            sync(e.currentTarget.value, e.currentTarget.selectionStart ?? 0);
          }
        }}
        onClick={(e) => sync(e.currentTarget.value, e.currentTarget.selectionStart ?? 0)}
        onBlur={() => setMention(null)}
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={open && matches.length > 0 ? optionId(activeIndex) : undefined}
        aria-describedby={describedBy}
        className="flex w-full resize-y rounded-md border border-input bg-secondary/40 px-3 py-2 text-sm leading-relaxed transition-colors duration-150 placeholder:text-muted-foreground hover:border-foreground/20 focus-visible:border-ring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/25 disabled:cursor-not-allowed disabled:opacity-50"
      />
      {open && (
        <div
          id={listId}
          role="listbox"
          aria-label="Your cast"
          className="absolute left-0 right-0 top-full z-30 mt-1 max-h-72 overflow-y-auto rounded-lg border border-border bg-popover p-1 shadow-md"
        >
          {matches.length === 0 ? (
            <p className="px-2 py-2 text-xs text-muted-foreground">
              {characters.length === 0
                ? 'Your cast is empty. Make a character, location or prop in the Cast tab.'
                : 'Nothing in your cast matches.'}
            </p>
          ) : (
            matches.map((c, i) => (
              <div
                key={c.id}
                id={optionId(i)}
                role="option"
                aria-selected={i === activeIndex}
                onMouseDown={(e) => {
                  // Keep the caret in the textarea.
                  e.preventDefault();
                  insert(c);
                }}
                onMouseEnter={() => setActive(i)}
                className={cn(
                  'flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5',
                  i === activeIndex ? 'bg-accent text-accent-foreground' : 'text-foreground',
                )}
              >
                <CharacterAvatar character={c} size="sm" />
                <span className="min-w-0 flex-1 truncate text-sm">
                  {c.name}
                  {elementOf(c) !== 'character' && (
                    <span className="ml-1.5 text-xs text-muted-foreground">{elementLabelOf(c)}</span>
                  )}
                </span>
                <span className="shrink-0 font-mono text-xs text-muted-foreground">@{c.handle}</span>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
