import type { CharactersConfig } from '@/api/characters';
import type { Story, StoryNarrator, StoryShot } from '@/api/characterStories';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
import { NarratorSetting } from './NarratorSetting';
import { ShotCard } from './ShotCard';
import { ASPECT_FRAME, type CastMember } from './storyKit';

/** The ordered shots of the plan, the narrator and the joined video. */
export function ShotsPanel({
  story, cast, config, disabled, planning, onEditShot, onRemake, onSaveNarrator,
}: {
  story: Story;
  cast: Map<number, CastMember>;
  config: CharactersConfig | null;
  // Edits are paused (the director is rewriting the plan).
  disabled: boolean;
  // The director's first plan is being written.
  planning: boolean;
  onEditShot: (shotId: string, patch: Partial<StoryShot>) => void;
  onRemake: (shotId: string) => void;
  onSaveNarrator: (narrator: StoryNarrator) => Promise<void>;
}) {
  const shots = story.plan?.shots ?? [];
  const seconds = shots.reduce((s, sh) => s + (Number(sh.duration) || 0), 0);
  const output = story.output?.url ? story.output : null;
  const outputStale = !!output && story.status !== 'done' && story.status !== 'stitching';

  return (
    <div className="space-y-4">
      {output && (
        <section className="rounded-xl border border-border bg-card p-3">
          <p className="mb-2 text-sm font-medium">Your video</p>
          <div
            className={cn(
              'mx-auto overflow-hidden rounded-xl border border-border bg-secondary/60',
              ASPECT_FRAME[story.aspect] ?? ASPECT_FRAME['9:16'],
              story.aspect === '16:9' ? 'w-full' : story.aspect === '1:1' ? 'max-w-sm' : 'max-w-[16rem]',
            )}
          >
            <video
              src={output.url}
              poster={output.thumbnail_url ?? undefined}
              controls
              playsInline
              preload="metadata"
              aria-label="The joined story"
              className="h-full w-full object-cover"
            />
          </div>
          {outputStale && (
            <p className="mt-2 text-xs text-muted-foreground">
              The shots changed after this video was joined. Join again to update it.
            </p>
          )}
        </section>
      )}

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div className="min-w-0">
          <p className="text-sm font-medium">Shots</p>
          <p className="text-xs text-muted-foreground">
            <span className="font-mono tabular">{shots.length}</span> {shots.length === 1 ? 'shot' : 'shots'},{' '}
            <span className="font-mono tabular">{seconds} s</span> of a <span className="font-mono tabular">{story.target_seconds} s</span> target
          </p>
        </div>
        <NarratorSetting narrator={story.narrator} config={config} disabled={disabled} onSave={onSaveNarrator} />
      </div>

      {story.plan?.logline && <p className="max-w-prose text-pretty text-sm text-muted-foreground">{story.plan.logline}</p>}

      {shots.length === 0 ? (
        planning ? (
          <div className="space-y-3" aria-busy="true" aria-label="The director is planning the shots">
            {[0, 1, 2].map((i) => (
              <div key={i} className="flex gap-3 rounded-xl border border-border bg-card p-3">
                <Skeleton className="aspect-[9/16] w-24 shrink-0" />
                <div className="flex-1 space-y-2">
                  <Skeleton className="h-4 w-1/3" />
                  <Skeleton className="h-3 w-full" />
                  <Skeleton className="h-3 w-5/6" />
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="rounded-xl border border-dashed border-border px-4 py-10 text-center text-sm text-muted-foreground">
            The shots appear here after the director's first reply.
          </p>
        )
      ) : (
        <div className="space-y-3">
          {shots.map((shot, i) => (
            <ShotCard
              key={shot.id}
              shot={shot}
              index={i}
              aspect={story.aspect}
              cast={cast}
              disabled={disabled}
              onEdit={(patch) => onEditShot(shot.id, patch)}
              onRemake={() => onRemake(shot.id)}
            />
          ))}
        </div>
      )}
    </div>
  );
}
