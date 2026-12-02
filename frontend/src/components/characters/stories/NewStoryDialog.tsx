import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Loader2 } from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { Textarea } from '@/components/ui/textarea';
import { charactersApi, elementOf } from '@/api/characters';
import {
  DEFAULT_STORY_LENGTH, DIRECTOR_MESSAGE_MAX, MAX_STORY_CAST, MAX_STORY_SETS, STORY_ASPECTS, STORY_FORMATS, STORY_LENGTHS,
  storiesApi, type StoryAspect, type StoryFormat,
} from '@/api/characterStories';
import { cn } from '@/lib/utils';
import { getErrorMessage } from '@/utils/errors';
import { CastAvatar } from './CastAvatar';
import { castMember, useCharactersConfig, type CastMember, type NewStoryState } from './storyKit';

function ChipGroup<T extends string | number>({
  label, options, value, onChange, render,
}: {
  label: string;
  options: readonly T[];
  value: T;
  onChange: (v: T) => void;
  render: (v: T) => string;
}) {
  return (
    <div>
      <p className="mb-1.5 text-xs font-medium text-muted-foreground">{label}</p>
      <div role="radiogroup" aria-label={label} className="flex flex-wrap gap-1.5">
        {options.map((o) => (
          <button
            key={String(o)}
            type="button"
            role="radio"
            aria-checked={value === o}
            onClick={() => onChange(o)}
            className={cn(
              'rounded-md border px-2.5 py-1 text-sm transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
              value === o
                ? 'border-primary/60 bg-primary/10 text-foreground'
                : 'border-border text-muted-foreground hover:border-foreground/30 hover:text-foreground',
            )}
          >
            {render(o)}
          </button>
        ))}
      </div>
    </div>
  );
}

// One pickable cast member: avatar, name, @handle and, for a location or prop, its label.
function MemberTile({
  member, on, disabled, onToggle,
}: {
  member: CastMember;
  on: boolean;
  disabled: boolean;
  onToggle: () => void;
}) {
  const blocked = !member.canGenerate;
  return (
    <button
      type="button"
      aria-pressed={on}
      disabled={disabled || blocked}
      title={blocked ? member.blockReason ?? `This ${member.elementLabel.toLowerCase()} cannot be used yet.` : undefined}
      onClick={onToggle}
      className={cn(
        'flex min-w-0 flex-col items-center gap-1 rounded-lg border p-2 text-center transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40',
        on ? 'border-primary/60 bg-primary/10' : 'border-border hover:border-foreground/30',
      )}
    >
      <CastAvatar member={member} size="md" />
      <span className="w-full truncate text-xs text-foreground">{member.name}</span>
      {member.handle && <span className="w-full truncate font-mono text-[10px] text-muted-foreground">@{member.handle}</span>}
      {member.element !== 'character' && (
        <span className="w-full truncate text-[10px] text-muted-foreground">{member.elementLabel}</span>
      )}
    </button>
  );
}

/**
 * A new story: the idea, the cast (characters with a sheet, and optionally
 * locations and props with a sheet), format, aspect and length. "Create and
 * plan" makes the story and opens it, where the idea goes to the director as
 * the first message.
 */
export function NewStoryDialog({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const config = useCharactersConfig();

  const [idea, setIdea] = useState('');
  const [castIds, setCastIds] = useState<number[]>([]);
  const [format, setFormat] = useState<StoryFormat>('micro_drama');
  const [aspect, setAspect] = useState<StoryAspect>('9:16');
  const [length, setLength] = useState<number>(DEFAULT_STORY_LENGTH);
  const [cast, setCast] = useState<CastMember[] | null>(null);
  // Locations and props the user has, with or without a sheet (null while loading).
  const [setsTotal, setSetsTotal] = useState<number | null>(null);
  const [castError, setCastError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submitting = useRef(false);

  useEffect(() => {
    let live = true;
    charactersApi
      .list()
      .then((list) => {
        if (!live) return;
        const active = list.filter((c) => !c.is_archived);
        setCast(active.filter((c) => !!c.sheet_url).map(castMember));
        setSetsTotal(active.filter((c) => elementOf(c) !== 'character').length);
      })
      .catch((err) => {
        if (live) setCastError(getErrorMessage(err, 'Your characters could not be loaded. Please try again.'));
      });
    return () => {
      live = false;
    };
  }, []);

  // Characters, and locations and props together, each up to their own limit.
  const maxCast = config?.limits.max_story_cast ?? MAX_STORY_CAST;
  const maxSets = config?.limits.max_story_sets ?? MAX_STORY_SETS;
  const characters = (cast ?? []).filter((m) => m.element === 'character');
  const sets = (cast ?? []).filter((m) => m.element !== 'character');
  const isSet = (id: number) => sets.some((m) => m.id === id);
  const pickedCharacters = castIds.filter((id) => !isSet(id)).length;
  const pickedSets = castIds.filter(isSet).length;

  const ready = idea.trim().length > 0 && pickedCharacters >= 1 && pickedCharacters <= maxCast && pickedSets <= maxSets;
  const canCreate = ready && !creating;

  const toggle = (id: number) =>
    setCastIds((ids) => {
      if (ids.includes(id)) return ids.filter((x) => x !== id);
      const full = isSet(id) ? pickedSets >= maxSets : pickedCharacters >= maxCast;
      return full ? ids : [...ids, id];
    });

  const create = async () => {
    if (!canCreate || submitting.current) return;
    submitting.current = true;
    setCreating(true);
    setError(null);
    const text = idea.trim();
    try {
      const story = await storiesApi.create({ idea: text, format, aspect, target_seconds: length, cast_ids: castIds });
      const state: NewStoryState = { firstMessage: text };
      onClose();
      navigate(`/characters/stories/${story.id}`, { state });
    } catch (err) {
      setError(getErrorMessage(err, 'The story could not be created. Please try again.'));
    } finally {
      submitting.current = false;
      setCreating(false);
    }
  };

  return (
    <Dialog open onOpenChange={(o) => !o && !creating && onClose()}>
      <DialogContent className="max-h-[90dvh] max-w-xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>New story</DialogTitle>
          <DialogDescription>
            Describe the idea and pick the cast, with any locations and props. The director plans it shot by shot, then you
            make the shots and join them.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-5">
          <label className="block">
            <span className="mb-1.5 block text-xs font-medium text-muted-foreground">Idea</span>
            <Textarea
              value={idea}
              onChange={(e) => setIdea(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                  e.preventDefault();
                  void create();
                }
              }}
              rows={3}
              maxLength={DIRECTOR_MESSAGE_MAX}
              placeholder="A street food vendor finds out her rival is her long lost sister. End on a cliffhanger."
              className="resize-none"
            />
          </label>

          <div>
            <p className="mb-1.5 text-xs font-medium text-muted-foreground">
              Characters <span className="font-normal">(1 to {maxCast})</span>
            </p>
            {castError ? (
              <p className="text-sm text-destructive">{castError}</p>
            ) : cast === null ? (
              <div className="flex gap-2">
                {[0, 1, 2, 3].map((i) => (
                  <Skeleton key={i} className="h-16 w-20 rounded-lg" />
                ))}
              </div>
            ) : characters.length === 0 ? (
              <p className="rounded-lg border border-border bg-secondary/30 p-3 text-sm text-muted-foreground">
                A story needs at least one character with a sheet.{' '}
                <Link to="/characters?tab=cast" onClick={onClose} className="text-foreground underline underline-offset-4">
                  Make a character
                </Link>
              </p>
            ) : (
              <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
                {characters.map((m) => {
                  const on = castIds.includes(m.id);
                  return (
                    <MemberTile
                      key={m.id}
                      member={m}
                      on={on}
                      disabled={!on && pickedCharacters >= maxCast}
                      onToggle={() => toggle(m.id)}
                    />
                  );
                })}
              </div>
            )}
          </div>

          {/* Shown once the user has a location or prop; only those with a sheet can be picked. */}
          {cast !== null && !castError && !!setsTotal && (
            <div>
              <p className="mb-1.5 text-xs font-medium text-muted-foreground">
                Locations and props <span className="font-normal">(optional, up to {maxSets})</span>
              </p>
              {sets.length === 0 ? (
                <p className="rounded-lg border border-border bg-secondary/30 p-3 text-sm text-muted-foreground">
                  Your locations and props need a sheet before a story can use them.{' '}
                  <Link to="/characters?tab=cast" onClick={onClose} className="text-foreground underline underline-offset-4">
                    Open the cast
                  </Link>
                </p>
              ) : (
                <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
                  {sets.map((m) => {
                    const on = castIds.includes(m.id);
                    return (
                      <MemberTile
                        key={m.id}
                        member={m}
                        on={on}
                        disabled={!on && pickedSets >= maxSets}
                        onToggle={() => toggle(m.id)}
                      />
                    );
                  })}
                </div>
              )}
            </div>
          )}

          <ChipGroup label="Format" options={STORY_FORMATS.map((f) => f.id)} value={format} onChange={setFormat} render={(v) => STORY_FORMATS.find((f) => f.id === v)?.label ?? v} />
          <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
            <ChipGroup label="Aspect" options={STORY_ASPECTS} value={aspect} onChange={setAspect} render={(v) => v} />
            <ChipGroup label="Length" options={STORY_LENGTHS} value={length} onChange={setLength} render={(v) => `${v} s`} />
          </div>

          {error && <p className="rounded-lg border border-destructive/30 bg-destructive/10 p-3 text-sm text-destructive">{error}</p>}
        </div>

        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={onClose} disabled={creating}>
            Cancel
          </Button>
          <Button onClick={create} disabled={!canCreate}>
            {creating && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
            {creating ? 'Creating' : 'Create and plan'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
