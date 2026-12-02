import { useEffect, useRef } from 'react';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { Prose } from '@/components/stories/fields';
import { DIRECTOR_MESSAGE_MAX, type Story } from '@/api/characterStories';
import { cn } from '@/lib/utils';
import { formatElapsed, toolLabels, useElapsed } from './storyKit';
import type { DirectorTurn } from './useDirectorTurn';

// Distance from the bottom (px) within which the conversation follows new text.
const STICK_PX = 48;

/** The conversation with the director and the composer. */
export function DirectorChat({
  story, turn, busyElsewhere,
}: {
  story: Story;
  turn: DirectorTurn;
  // Another change holds the story (a reply from another tab, or one that
  // outlived the connection).
  busyElsewhere: boolean;
}) {
  const elapsed = useElapsed(turn.startedAt);
  const scrollRef = useRef<HTMLDivElement>(null);
  // New text scrolls into view only while the reader is at the bottom.
  const atBottom = useRef(true);

  const messages = story.messages ?? [];
  const working = turn.sending || busyElsewhere;
  const canSend = !!turn.composer.trim() && !working;
  const empty = messages.length === 0 && !turn.pendingText;

  useEffect(() => {
    const el = scrollRef.current;
    if (el && atBottom.current) el.scrollTop = el.scrollHeight;
  }, [messages.length, turn.pendingText, working, turn.error]);

  const onScroll = () => {
    const el = scrollRef.current;
    if (el) atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_PX;
  };

  const send = () => {
    if (!canSend) return;
    atBottom.current = true;
    void turn.send(turn.composer);
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div ref={scrollRef} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto pb-4 pr-1">
        {empty && !working && (
          <div className="mx-auto max-w-md py-8 text-center">
            <p className="text-base font-semibold">Tell the director your idea</p>
            <p className="mt-1 text-pretty text-sm text-muted-foreground">
              One or two sentences is enough. The director writes the shot list with your cast, and you can ask for changes
              after every reply.
            </p>
          </div>
        )}

        <div className="space-y-5">
          {messages.map((m, i) =>
            m.role === 'user' ? (
              <div key={i} className="ml-auto max-w-[85%] rounded-xl bg-secondary px-3.5 py-2.5 text-sm text-foreground">
                <p className="whitespace-pre-wrap leading-relaxed">{m.content}</p>
              </div>
            ) : (
              <div key={i} className="max-w-[92%]">
                <p className="mb-1.5 text-xs font-medium text-muted-foreground">Director</p>
                <Prose text={m.content} className="text-foreground/95" />
                {toolLabels(m.tools).length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {toolLabels(m.tools).map((label) => (
                      <span key={label} className="rounded-md border border-border bg-secondary/40 px-1.5 py-px text-[11px] text-muted-foreground">
                        {label}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ),
          )}

          {turn.pendingText && (
            <div className="ml-auto max-w-[85%] rounded-xl bg-secondary px-3.5 py-2.5 text-sm text-foreground">
              <p className="whitespace-pre-wrap leading-relaxed">{turn.pendingText}</p>
            </div>
          )}

          {working && (
            <p className="flex items-center gap-2 text-sm text-muted-foreground" aria-live="polite">
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              {turn.sending ? (
                <>
                  The director is planning the shots.
                  <span className="font-mono text-xs tabular">{formatElapsed(elapsed)}</span>
                </>
              ) : (
                'This story is being changed in another place. This updates when it is done.'
              )}
            </p>
          )}

          {turn.error && (
            <div
              className={cn(
                'rounded-lg border p-3 text-sm',
                turn.error.kind === 'busy'
                  ? 'border-warning/30 bg-warning/10 text-warning'
                  : 'border-destructive/30 bg-destructive/10 text-destructive',
              )}
            >
              <p>{turn.error.message}</p>
              <div className="mt-1.5 flex gap-3 text-xs">
                <button type="button" onClick={turn.clearError} className="text-muted-foreground hover:text-foreground">Dismiss</button>
              </div>
            </div>
          )}
        </div>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
        className={cn('rounded-xl', working && 'beam-border')}
      >
        <div className="rounded-xl border border-border bg-secondary/30 p-2">
          <Textarea
            value={turn.composer}
            onChange={(e) => turn.setComposer(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                e.preventDefault();
                send();
              }
            }}
            rows={3}
            maxLength={DIRECTOR_MESSAGE_MAX}
            aria-label="Message to the director"
            placeholder={empty ? 'Describe your idea' : 'Ask for a change: a stronger hook, a shorter shot 3, a new ending'}
            className="min-h-[72px] resize-none border-0 bg-transparent text-sm focus-visible:ring-0"
          />
          <div className="flex flex-wrap items-center justify-between gap-2 px-1">
            <span className="text-[11px] text-muted-foreground">Ctrl+Enter to send</span>
            <Button type="submit" size="sm" disabled={!canSend}>
              {turn.sending && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />}
              {turn.sending ? 'Working' : 'Send'}
            </Button>
          </div>
        </div>
      </form>
    </div>
  );
}
