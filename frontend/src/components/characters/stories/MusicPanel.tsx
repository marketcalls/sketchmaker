import { useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useMediaPicker } from '@/components/media/useMediaPicker';
import { assetsApi } from '@/api/assets';
import { isJobFinished } from '@/api/characters';
import { storiesApi, type Story, type StoryMusicLevel } from '@/api/characterStories';
import { parseUTCDate } from '@/lib/dateUtils';
import { friendlyError, getErrorMessage } from '@/utils/errors';
import { formatElapsed, useElapsed } from './storyKit';

const selectClass =
  'h-8 min-w-0 rounded-md border border-input bg-secondary/40 px-2 text-xs text-foreground focus-visible:border-ring focus-visible:outline-none disabled:opacity-60';

export const MUSIC_LEVELS: { id: StoryMusicLevel; label: string }[] = [
  { id: 'low', label: 'Quiet' },
  { id: 'medium', label: 'Balanced' },
  { id: 'high', label: 'Present' },
];

// Shortest track the server takes as music (music.use_asset).
const MIN_TRACK_SECONDS = 3;

function seconds(value: number | null | undefined): string {
  return `${Math.round(Number(value) || 0)} s`;
}

/**
 * The story's music: compose a track for the story (a provider step, confirmed in
 * the quote dialog), or pick one from My Assets, and how it sits in the join.
 */
export function MusicPanel({
  story, disabled, joinWithMusic, level, onJoinWithMusic, onLevel, onMake, onStory,
}: {
  story: Story;
  disabled: boolean;
  joinWithMusic: boolean;
  level: StoryMusicLevel;
  onJoinWithMusic: (value: boolean) => void;
  onLevel: (value: StoryMusicLevel) => void;
  // Opens the quote dialog for a new track in this mood.
  onMake: (mood: string) => void;
  onStory: (story: Story) => void;
}) {
  const moods = story.music_moods ?? [];
  const [mood, setMood] = useState<string>(story.music?.mood ?? story.music_mood_default ?? moods[0]?.id ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const music = story.music ?? null;
  const job = story.music_job ?? null;
  const composing = !!job && !isJobFinished(job);
  const startedAt = composing ? parseUTCDate(job?.created_at ?? null)?.getTime() ?? null : null;
  const elapsed = useElapsed(startedAt);
  // The newest attempt failed after the music in use was chosen.
  const chosenAt = parseUTCDate(music?.made_at ?? null)?.getTime() ?? 0;
  const failedAt = parseUTCDate(job?.created_at ?? null)?.getTime() ?? 0;
  const failed = !!job && job.status === 'failed' && failedAt >= chosenAt;
  const shots = story.plan?.shots?.length ?? 0;
  const usable = !!music && !music.missing;

  const run = async (work: () => Promise<Story>, fallback: string) => {
    setSaving(true);
    setError(null);
    try {
      onStory(await work());
    } catch (err) {
      setError(getErrorMessage(err, fallback));
    } finally {
      setSaving(false);
    }
  };

  const picker = useMediaPicker({
    kinds: ['audio'],
    title: 'Choose music',
    description: 'Pick a track from My Assets or upload one. It plays under the clips when the story is joined.',
    disabled: disabled || saving,
    // The upload below saves it to My Assets itself.
    saveUploads: false,
    unusableReason: (asset) =>
      (asset.durationSeconds ?? 0) < MIN_TRACK_SECONDS ? `Shorter than ${MIN_TRACK_SECONDS} seconds` : null,
    onFiles: async (files) => {
      const file = files[0];
      if (!file) return;
      await run(async () => {
        const asset = await assetsApi.upload(file);
        return storiesApi.useMusicAsset(story.id, asset.id);
      }, 'The track could not be used. Please try again.');
    },
    onAssets: async (assets) => {
      const asset = assets[0];
      if (!asset) return;
      await run(() => storiesApi.useMusicAsset(story.id, asset.id), 'The track could not be used. Please try again.');
    },
  });

  if (shots === 0) return null;

  return (
    <section className="rounded-xl border border-border bg-card p-3" aria-label="Music">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <p className="text-sm font-medium">Music</p>
        <p className="text-xs text-muted-foreground">Under the clips when joined, quieter wherever someone speaks.</p>
      </div>

      {music && (
        <div className="mt-3 space-y-2">
          <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
            <p className="min-w-0 truncate text-sm">{music.name || 'Story music'}</p>
            <p className="shrink-0 text-xs text-muted-foreground">
              {music.source === 'composed' ? music.mood_label ?? 'Composed' : 'From My Assets'},{' '}
              <span className="font-mono tabular">{seconds(music.duration)}</span>
            </p>
          </div>
          {music.url && (
            <audio src={music.url} controls preload="none" aria-label="The story's music" className="h-8 w-full" />
          )}
          {music.missing && (
            <p className="text-xs text-warning">
              This track was deleted from My Assets. Make music again or pick another track.
            </p>
          )}
          {!music.missing && !music.fits && (
            <p className="text-xs text-muted-foreground">
              The story is now <span className="font-mono tabular">{seconds(music.story_seconds)}</span> and the music{' '}
              <span className="font-mono tabular">{seconds(music.duration)}</span>. Make it again to fit the story exactly.
            </p>
          )}
          {usable && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <label className="flex items-center gap-2 text-xs text-foreground">
                <input
                  type="checkbox"
                  checked={joinWithMusic}
                  disabled={disabled}
                  onChange={(e) => onJoinWithMusic(e.target.checked)}
                  className="h-4 w-4 rounded border-input accent-primary"
                />
                Join with music
              </label>
              <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                Level
                <select
                  value={level}
                  disabled={disabled || !joinWithMusic}
                  onChange={(e) => onLevel(e.target.value as StoryMusicLevel)}
                  className={selectClass}
                >
                  {MUSIC_LEVELS.map((l) => (
                    <option key={l.id} value={l.id} className="bg-popover text-foreground">
                      {l.label}
                    </option>
                  ))}
                </select>
              </label>
              <Button
                variant="ghost"
                size="sm"
                disabled={disabled || saving}
                onClick={() => void run(() => storiesApi.removeMusic(story.id), 'The music could not be removed. Please try again.')}
                className="ml-auto h-8 hover:text-destructive"
              >
                Remove
              </Button>
            </div>
          )}
        </div>
      )}

      {composing ? (
        <p className="mt-3 flex items-center gap-2 text-sm text-foreground" aria-live="polite">
          <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" aria-hidden="true" />
          Composing the music
          {startedAt !== null && <span className="font-mono text-xs tabular text-muted-foreground">{formatElapsed(elapsed)}</span>}
        </p>
      ) : (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {moods.length > 0 && (
            <select
              value={mood}
              disabled={disabled}
              aria-label="Music mood"
              onChange={(e) => setMood(e.target.value)}
              className={selectClass}
            >
              {moods.map((m) => (
                <option key={m.id} value={m.id} className="bg-popover text-foreground">
                  {m.label}
                </option>
              ))}
            </select>
          )}
          <Button variant="outline" size="sm" className="h-8" disabled={disabled || !mood} onClick={() => onMake(mood)}>
            {music ? 'Make new music' : 'Make music'}
          </Button>
          <Button variant="outline" size="sm" className="h-8" disabled={disabled || saving} onClick={picker.open}>
            {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />}
            Pick from My Assets
          </Button>
        </div>
      )}

      {failed && !composing && (
        <p className="mt-2 text-xs text-destructive">
          {friendlyError(job?.error, 'The music could not be made. Please try again.')}
        </p>
      )}
      {error && <p className="mt-2 text-xs text-destructive">{error}</p>}
      {picker.dialog}
    </section>
  );
}
