import { useRef, useState, type FocusEvent } from 'react';
import { Link } from 'react-router-dom';
import { Loader2 } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EditableText } from '@/components/stories/fields';
import { LINE_MAX, lineSeconds } from '@/api/characters';
import {
  SHOT_PROMPT_MAX, SHOT_SECONDS_MAX, SHOT_SECONDS_MIN, shotState, type ShotState, type StoryLine, type StoryShot,
} from '@/api/characterStories';
import { cn } from '@/lib/utils';
import { friendlyError } from '@/utils/errors';
import { CastAvatar } from './CastAvatar';
import { ASPECT_FRAME, memberOf, type CastMember } from './storyKit';

const SECONDS = Array.from({ length: SHOT_SECONDS_MAX - SHOT_SECONDS_MIN + 1 }, (_, i) => SHOT_SECONDS_MIN + i);

const STATE_BADGE: Record<ShotState, { label: string; variant: 'outline' | 'warning' | 'success' | 'destructive' } | null> = {
  idle: null,
  working: { label: 'Making', variant: 'warning' },
  ready: { label: 'Ready', variant: 'success' },
  failed: { label: 'Failed', variant: 'destructive' },
};

// Media column width per aspect: the slot keeps its ratio before the file loads.
const MEDIA_WIDTH: Record<string, string> = {
  '9:16': 'w-24 sm:w-28',
  '16:9': 'w-36 sm:w-48',
  '1:1': 'w-28 sm:w-32',
};

const selectClass =
  'h-7 rounded-md border border-input bg-secondary/40 px-1.5 text-xs text-foreground focus-visible:border-ring focus-visible:outline-none disabled:opacity-60';

/** The spoken line as "Name: text", the speaker one of the shot's tagged characters (never a location or prop). */
function LineEditor({
  shot, cast, disabled, onChange,
}: {
  shot: StoryShot;
  cast: Map<number, CastMember>;
  disabled: boolean;
  onChange: (line: StoryLine | null) => void;
}) {
  const [adding, setAdding] = useState(false);
  // While a new line is typed: who will say it (chosen before or after typing).
  const [draftSpeaker, setDraftSpeaker] = useState<number | null>(null);
  const editor = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const line = shot.line;
  const tagged = shot.characters.filter((id) => memberOf(cast, id).element === 'character');
  const speakers = tagged.length > 0 ? tagged : line ? [line.character_id] : [];
  if (speakers.length === 0) return null;

  if (!line && !adding) {
    return (
      <button
        type="button"
        disabled={disabled}
        onClick={() => {
          setDraftSpeaker(speakers[0]);
          setAdding(true);
        }}
        className="px-2 text-xs text-muted-foreground transition-colors hover:text-foreground disabled:opacity-50"
      >
        Add a spoken line
      </button>
    );
  }

  const speaker =
    line?.character_id ?? (draftSpeaker !== null && speakers.includes(draftSpeaker) ? draftSpeaker : speakers[0]);
  const options = speakers.includes(speaker) ? speakers : [speaker, ...speakers];
  const needs = line ? lineSeconds(line.text) : 0;
  const member = memberOf(cast, speaker);

  // Saves the new line and closes the editor, unless focus only moved to the
  // speaker list or the text box of this same editor.
  const leave = (e: FocusEvent<HTMLElement>, who: number) => {
    const next = e.relatedTarget as Node | null;
    if (next && editor.current?.contains(next)) return;
    const text = (input.current?.value ?? '').trim();
    setAdding(false);
    if (text) onChange({ character_id: who, text });
  };

  return (
    <div ref={editor}>
      <div className="flex items-start gap-1">
        <select
          value={speaker}
          disabled={disabled}
          aria-label="Speaker"
          onChange={(e) => {
            const id = Number(e.target.value);
            if (line) {
              onChange({ ...line, character_id: id });
            } else {
              setDraftSpeaker(id);
              window.requestAnimationFrame(() => input.current?.focus());
            }
          }}
          onBlur={line ? undefined : (e) => leave(e, speaker)}
          className={cn(selectClass, 'mt-0.5 max-w-[40%] shrink-0 font-medium')}
        >
          {options.map((id) => (
            <option key={id} value={id} className="bg-popover text-foreground">
              {memberOf(cast, id).name}
            </option>
          ))}
        </select>
        <span className="mt-1 text-sm text-muted-foreground">:</span>
        {line ? (
          <EditableText
            value={line.text}
            multiline
            rows={1}
            maxLength={LINE_MAX}
            disabled={disabled}
            placeholder="What they say on camera"
            onCommit={(text) => onChange(text.trim() ? { ...line, text: text.trim() } : null)}
            className="flex-1"
          />
        ) : (
          <input
            ref={input}
            autoFocus
            maxLength={LINE_MAX}
            disabled={disabled}
            placeholder="What they say on camera"
            aria-label="Spoken line"
            onBlur={(e) => leave(e, speaker)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') (e.target as HTMLInputElement).blur();
              if (e.key === 'Escape') {
                (e.target as HTMLInputElement).value = '';
                (e.target as HTMLInputElement).blur();
              }
            }}
            className="w-full flex-1 rounded-md border border-border bg-secondary/40 px-2 py-1 text-sm text-foreground placeholder:text-muted-foreground/60 focus-visible:border-ring focus-visible:outline-none"
          />
        )}
      </div>
      {needs > shot.duration && (
        <p className="mt-1 px-2 text-xs text-warning">
          This line needs about {needs} s. Make the shot {Math.min(SHOT_SECONDS_MAX, needs)} s or longer, or shorten the line.
        </p>
      )}
      {cast.has(speaker) && !member.hasVoice && (
        <p className="mt-1 px-2 text-xs text-warning">
          {member.name} has no voice yet, so this line cannot be spoken.{' '}
          <Link to={`/characters/${speaker}`} className="text-foreground underline underline-offset-4">
            Pick a voice
          </Link>
        </p>
      )}
    </div>
  );
}

/** One shot of the plan: media, cast, the prompt, the line and the narration. */
export function ShotCard({
  shot, index, aspect, cast, disabled, onEdit, onRemake,
}: {
  shot: StoryShot;
  index: number;
  aspect: string;
  cast: Map<number, CastMember>;
  // The director is rewriting the plan, or a provider step is starting.
  disabled: boolean;
  onEdit: (patch: Partial<StoryShot>) => void;
  onRemake: () => void;
}) {
  const state = shotState(shot);
  const badge = STATE_BADGE[state];
  const locked = disabled || state === 'working';
  const frame = ASPECT_FRAME[aspect] ?? ASPECT_FRAME['9:16'];
  const width = MEDIA_WIDTH[aspect] ?? MEDIA_WIDTH['9:16'];
  const members = shot.characters.map((id) => memberOf(cast, id));

  return (
    <article className="rounded-xl border border-border bg-card p-3">
      <div className="flex gap-3">
        {/* Media */}
        <div className={cn('shrink-0', width)}>
          <div
            className={cn(
              'relative overflow-hidden rounded-md border border-border bg-secondary/60',
              frame,
              state === 'working' && 'beam-border',
            )}
          >
            {state === 'ready' && shot.clip ? (
              <video
                src={shot.clip.url}
                poster={shot.clip.thumbnail_url ?? undefined}
                controls
                playsInline
                preload="metadata"
                aria-label={`Shot ${index + 1}`}
                className="h-full w-full object-cover"
              />
            ) : state === 'working' ? (
              <div className="shimmer flex h-full w-full flex-col items-center justify-center gap-1.5 p-2 text-center">
                <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" aria-hidden="true" />
                <span className="text-[11px] text-muted-foreground">Making this shot</span>
              </div>
            ) : (
              <div className="flex h-full w-full items-center justify-center p-2 text-center">
                <span className="font-mono text-[11px] tabular text-muted-foreground">{shot.duration} s</span>
              </div>
            )}
          </div>
        </div>

        {/* Details */}
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-2 px-2">
            <span className="text-sm font-medium text-foreground">Shot {index + 1}</span>
            {shot.title && <span className="min-w-0 truncate text-xs text-muted-foreground">{shot.title}</span>}
            <span className="ml-auto flex items-center gap-2">
              {members.length > 0 && (
                <span className="inline-flex items-center">
                  {members.map((m, i) => (
                    <CastAvatar key={m.id} member={m} size="xs" className={cn(i > 0 && '-ml-1.5', 'ring-2 ring-card')} />
                  ))}
                </span>
              )}
              <select
                value={shot.duration}
                disabled={locked}
                aria-label="Seconds"
                onChange={(e) => onEdit({ duration: Number(e.target.value) })}
                className={cn(selectClass, 'font-mono tabular')}
              >
                {(SECONDS.includes(shot.duration) ? SECONDS : [shot.duration, ...SECONDS]).map((n) => (
                  <option key={n} value={n} className="bg-popover text-foreground">
                    {n} s
                  </option>
                ))}
              </select>
              {badge && <Badge variant={badge.variant}>{badge.label}</Badge>}
            </span>
          </div>

          <EditableText
            value={shot.prompt}
            multiline
            rows={2}
            maxLength={SHOT_PROMPT_MAX}
            disabled={locked}
            placeholder="Shot size and camera, place, light and one action. Tag the cast with @handle."
            onCommit={(prompt) => onEdit({ prompt })}
            className="text-sm"
          />

          <LineEditor shot={shot} cast={cast} disabled={locked} onChange={(line) => onEdit({ line })} />

          <div className="flex items-start gap-1">
            <span className="mt-1 shrink-0 pl-2 text-xs text-muted-foreground">Narration:</span>
            <EditableText
              value={shot.narration ?? ''}
              multiline
              rows={1}
              disabled={locked}
              placeholder="Voiceover over this shot, optional"
              onCommit={(narration) => onEdit({ narration: narration.trim() })}
              className="flex-1 text-sm"
            />
          </div>

          {state === 'idle' && (
            <div className="flex flex-wrap items-center gap-2 px-2">
              <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={onRemake}>
                Make this shot
              </Button>
            </div>
          )}
          {state === 'failed' && (
            <div className="flex flex-wrap items-center gap-2 px-2">
              <p className="min-w-0 flex-1 text-xs text-destructive">
                {friendlyError(shot.error, 'This shot could not be made. Please try again.')}
              </p>
              <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={onRemake}>
                Try again
              </Button>
            </div>
          )}
          {state === 'ready' && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-2">
              {shot.error && (
                <span className="w-full text-xs text-warning">{friendlyError(shot.error, 'The new take did not work. The previous clip is kept.')}</span>
              )}
              {shot.clip_outdated && (
                <span className="text-xs text-warning">You edited this shot after its clip was made.</span>
              )}
              <button
                type="button"
                disabled={disabled}
                onClick={onRemake}
                className="text-xs text-muted-foreground transition-colors hover:text-foreground disabled:opacity-50"
              >
                Make this shot again
              </button>
            </div>
          )}
        </div>
      </div>
    </article>
  );
}
