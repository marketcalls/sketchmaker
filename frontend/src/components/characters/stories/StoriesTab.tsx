import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Skeleton } from '@/components/ui/skeleton';
import { formatLabel, storiesApi, type StoryStatus, type StorySummary } from '@/api/characterStories';
import { formatRelativeTime } from '@/lib/dateUtils';
import { cn } from '@/lib/utils';
import { getErrorMessage } from '@/utils/errors';
import { NewStoryDialog } from './NewStoryDialog';
import { ASPECT_FRAME } from './storyKit';

const STATUS: Record<StoryStatus, { label: string; variant: 'outline' | 'warning' | 'success' }> = {
  draft: { label: 'Draft', variant: 'outline' },
  producing: { label: 'Making shots', variant: 'warning' },
  ready: { label: 'Shots ready', variant: 'outline' },
  stitching: { label: 'Joining', variant: 'warning' },
  done: { label: 'Done', variant: 'success' },
};

function StoryCard({ story }: { story: StorySummary }) {
  const status = STATUS[story.status] ?? STATUS.draft;
  const thumb = story.thumbnail_url ?? story.output?.thumbnail_url ?? null;
  const shots = story.shot_count ?? 0;
  return (
    <Link
      to={`/characters/stories/${story.id}`}
      className="flex gap-3 rounded-xl border border-border bg-card p-3 transition-colors duration-150 hover:border-foreground/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <div className={cn('w-12 shrink-0 self-start overflow-hidden rounded-md border border-border bg-secondary', ASPECT_FRAME[story.aspect] ?? ASPECT_FRAME['9:16'])}>
        {thumb && <img src={thumb} alt="" loading="lazy" className="h-full w-full object-cover" />}
      </div>
      <div className="flex min-w-0 flex-1 flex-col">
        <p className="truncate text-sm font-medium text-foreground">{story.title || 'Untitled story'}</p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {formatLabel(story.format, story.format_label)}, {shots} {shots === 1 ? 'shot' : 'shots'}, <span className="font-mono tabular">{story.aspect}</span>
        </p>
        <div className="mt-auto flex items-center justify-between gap-2 pt-2">
          <Badge variant={status.variant}>{status.label}</Badge>
          <span className="text-[11px] text-muted-foreground">Updated {formatRelativeTime(story.updated_at ?? story.created_at)}</span>
        </div>
      </div>
    </Link>
  );
}

/** The Stories tab of /characters: the user's stories and "New story". */
export function StoriesTab() {
  const [stories, setStories] = useState<StorySummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const load = useCallback(() => {
    let live = true;
    storiesApi
      .list()
      .then((list) => {
        if (!live) return;
        setStories(list);
        setError(null);
      })
      .catch((err) => {
        if (live) setError(getErrorMessage(err, 'Your stories could not be loaded. Please try again.'));
      });
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => load(), [load]);

  const empty = stories !== null && stories.length === 0;

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight">Stories</h2>
          <p className="mt-0.5 max-w-prose text-pretty text-sm text-muted-foreground">
            Plan a short video with an AI director, make every shot with your characters, then join them into one video.
          </p>
        </div>
        {!empty && <Button onClick={() => setCreating(true)}>New story</Button>}
      </div>

      {error && (
        <div className="mb-4 rounded-lg border border-destructive/30 bg-destructive/10 p-3 text-sm text-destructive">
          {error}{' '}
          <button type="button" onClick={() => load()} className="text-foreground underline underline-offset-4">
            Try again
          </button>
        </div>
      )}

      {stories === null && !error ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true" aria-label="Loading stories">
          {[0, 1, 2].map((i) => (
            <div key={i} className="flex gap-3 rounded-xl border border-border bg-card p-3">
              <Skeleton className="aspect-[9/16] w-12 shrink-0" />
              <div className="flex-1 space-y-2">
                <Skeleton className="h-4 w-3/4" />
                <Skeleton className="h-3 w-1/2" />
                <Skeleton className="mt-4 h-5 w-20" />
              </div>
            </div>
          ))}
        </div>
      ) : empty ? (
        <div className="flex flex-col items-center rounded-xl border border-dashed border-border px-6 py-12 text-center">
          <p className="text-base font-semibold">No stories yet</p>
          <p className="mt-1 max-w-md text-pretty text-sm text-muted-foreground">
            Pick a few characters, describe an idea in a sentence or two, and the director turns it into a shot list.
          </p>
          <Button className="mt-5" onClick={() => setCreating(true)}>
            New story
          </Button>
        </div>
      ) : (
        stories && (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {stories.map((s) => (
              <StoryCard key={s.id} story={s} />
            ))}
          </div>
        )
      )}

      {creating && <NewStoryDialog onClose={() => setCreating(false)} />}
    </div>
  );
}
