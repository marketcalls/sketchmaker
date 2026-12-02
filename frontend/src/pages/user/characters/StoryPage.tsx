import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { SEO } from '@/components/SEO';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { Skeleton } from '@/components/ui/skeleton';
import { EditableText } from '@/components/stories/fields';
import { CastAvatar } from '@/components/characters/stories/CastAvatar';
import { DirectorChat } from '@/components/characters/stories/DirectorChat';
import { MusicPanel } from '@/components/characters/stories/MusicPanel';
import { ProduceBar } from '@/components/characters/stories/ProduceBar';
import { ShotsPanel } from '@/components/characters/stories/ShotsPanel';
import { StoryQuoteDialog } from '@/components/characters/stories/StoryQuoteDialog';
import {
  castMapOf, isStoryBusy, memberOf, useCharactersConfig, type NewStoryState,
} from '@/components/characters/stories/storyKit';
import { useDirectorTurn, type DirectorTurn } from '@/components/characters/stories/useDirectorTurn';
import { errorCode, errorStatus, isJobFinished } from '@/api/characters';
import {
  formatLabel, makeStepLabel, storiesApi, storyProgress, withShot, type Story, type StoryMusicLevel, type StoryNarrator,
  type StoryShot, type StoryVideoChoice, type StoryVideoModel,
} from '@/api/characterStories';
import { cn } from '@/lib/utils';
import { getErrorMessage } from '@/utils/errors';

// While shots are being made, the story is joined or the director works
// elsewhere, the story is read again on this interval.
const POLL_MS = 4000;

type Pane = 'chat' | 'shots';
// shots: the given shots filmed again, or (shotIds null) what "Make shots" covers.
type PaidStep = { kind: 'shots'; shotIds: string[] | null } | { kind: 'stitch' } | { kind: 'music'; mood: string };

// The model and resolution the viewer last filmed with, remembered in this browser only.
const VIDEO_CHOICE_KEY = 'sm.characters.story-video';
const DEFAULT_VIDEO: StoryVideoChoice = { video_model: 'seedance-2.5', resolution: '480p' };

function readVideoChoice(): StoryVideoChoice | null {
  try {
    const raw = window.localStorage.getItem(VIDEO_CHOICE_KEY);
    const parsed = raw ? (JSON.parse(raw) as Partial<StoryVideoChoice>) : null;
    if (parsed && typeof parsed.video_model === 'string' && typeof parsed.resolution === 'string') {
      return { video_model: parsed.video_model as StoryVideoModel, resolution: parsed.resolution };
    }
  } catch {
    // Storage can be blocked; the default is used.
  }
  return null;
}

function saveVideoChoice(choice: StoryVideoChoice) {
  try {
    window.localStorage.setItem(VIDEO_CHOICE_KEY, JSON.stringify(choice));
  } catch {
    // Not remembered; nothing else depends on it.
  }
}

/** A remembered choice still offered by the server, else the server's default. */
function videoChoiceFor(story: Story, remembered: StoryVideoChoice | null): StoryVideoChoice {
  const models = story.video_models ?? [];
  const fallback: StoryVideoChoice = {
    video_model: story.video_model_default ?? DEFAULT_VIDEO.video_model,
    resolution: story.video_resolution_default ?? DEFAULT_VIDEO.resolution,
  };
  if (!remembered || models.length === 0) return fallback;
  const model = models.find((m) => m.id === remembered.video_model);
  if (!model) return fallback;
  return { video_model: model.id, resolution: model.resolutions.includes(remembered.resolution) ? remembered.resolution : model.resolutions[0] };
}

// A read that started before a newer write landed must not replace it.
function isOlder(next: Story, current: Story | null): boolean {
  if (!current) return false;
  if (next.plan_version !== current.plan_version) return next.plan_version < current.plan_version;
  return (next.messages?.length ?? 0) < (current.messages?.length ?? 0);
}

function StoryScreen({ storyId }: { storyId: number }) {
  const location = useLocation();
  const navigate = useNavigate();
  const config = useCharactersConfig();

  const [story, setStory] = useState<Story | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [editError, setEditError] = useState<string | null>(null);
  const [pane, setPane] = useState<Pane>('chat');
  const [paid, setPaid] = useState<PaidStep | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  // Join with the story's music (null: yes whenever it has usable music) and at which level.
  const [joinMusicChoice, setJoinMusicChoice] = useState<boolean | null>(null);
  const [musicLevel, setMusicLevel] = useState<StoryMusicLevel>('medium');
  // Chosen by the viewer, or null: the remembered choice, else the server default.
  const [videoPick, setVideoPick] = useState<StoryVideoChoice | null>(null);
  const cast = castMapOf(story);
  const video: StoryVideoChoice = videoPick ?? (story ? videoChoiceFor(story, readVideoChoice()) : DEFAULT_VIDEO);
  const pickVideo = (next: StoryVideoChoice) => {
    setVideoPick(next);
    saveVideoChoice(next);
  };

  // The last story the server sent; edits are saved on top of it.
  const serverStory = useRef<Story | null>(null);
  // Manual edits on their way, saved one after another.
  const saving = useRef(0);
  const saveChain = useRef<Promise<void>>(Promise.resolve());
  // The idea from "Create and plan", sent once as the first message.
  const firstMessage = useRef<string | null>((location.state as NewStoryState | null)?.firstMessage ?? null);

  const applyStory = useCallback((next: Story) => {
    serverStory.current = next;
    setStory(next);
  }, []);

  const reload = useCallback(async () => {
    try {
      const next = await storiesApi.get(storyId);
      if (saving.current === 0 && !isOlder(next, serverStory.current)) applyStory(next);
    } catch {
      // The next poll or action tries again.
    }
  }, [storyId, applyStory]);

  const afterFailedTurn = useCallback(() => {
    void reload();
  }, [reload]);

  const turn = useDirectorTurn(storyId, applyStory, afterFailedTurn);
  const turnRef = useRef<DirectorTurn>(turn);
  useEffect(() => {
    turnRef.current = turn;
  });

  // Drop the router state so a reload of the page never sends the idea again.
  const routedFirst = (location.state as NewStoryState | null)?.firstMessage;
  useEffect(() => {
    if (routedFirst) navigate(`${location.pathname}${location.search}`, { replace: true, state: null });
  }, [routedFirst, location.pathname, location.search, navigate]);

  // Load the story, then send the first message when it was just created.
  useEffect(() => {
    let live = true;
    storiesApi
      .get(storyId)
      .then(async (loaded) => {
        if (!live) return;
        applyStory(loaded);
        const first = firstMessage.current;
        if (!first) return;
        firstMessage.current = null;
        if ((loaded.messages ?? []).length > 0 || isStoryBusy(loaded)) return;
        void turnRef.current.send(first);
      })
      .catch((err) => {
        if (live) setLoadError(getErrorMessage(err, 'This story could not be opened. It may have been deleted.'));
      });
    return () => {
      live = false;
    };
  }, [storyId, applyStory]);

  const progress = storyProgress(story);
  const busyElsewhere = !turn.sending && isStoryBusy(story);
  const locked = turn.sending || busyElsewhere;
  const stitchRunning = story?.status === 'stitching' || (!!story?.stitch_job && !isJobFinished(story.stitch_job));
  const musicRunning = !!story?.music_job && !isJobFinished(story.music_job);
  const shouldPoll = !!story && (progress.working > 0 || stitchRunning || musicRunning || busyElsewhere);
  const musicUsable = !!story?.music && !story.music.missing;
  const joinWithMusic = musicUsable && (joinMusicChoice ?? true);

  useEffect(() => {
    if (!shouldPoll) return;
    const timer = window.setInterval(() => {
      if (saving.current === 0) void reload();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [shouldPoll, reload]);

  /* Manual edits: optimistic, then PUT /plan with the version they were made on. */
  const editShot = useCallback(
    (shotId: string, patch: Partial<StoryShot>) => {
      setEditError(null);
      setNotice(null);
      setStory((s) => (s ? { ...s, plan: withShot(s.plan, shotId, patch) } : s));
      saving.current += 1;
      saveChain.current = saveChain.current.then(async () => {
        const base = serverStory.current;
        try {
          if (!base) return;
          const saved = await storiesApi.savePlan(storyId, { plan: withShot(base.plan, shotId, patch), expected_version: base.plan_version });
          serverStory.current = saved;
          if (saving.current === 1) setStory(saved);
        } catch (err) {
          if (errorStatus(err) === 409 && errorCode(err) !== 'busy') {
            setNotice('This story changed in another place, so it was reloaded. Make your change again.');
          } else {
            setEditError(getErrorMessage(err, 'Your change could not be saved. Please try again.'));
          }
          try {
            const fresh = await storiesApi.get(storyId);
            serverStory.current = fresh;
            setStory(fresh);
          } catch {
            if (serverStory.current) setStory(serverStory.current);
          }
        } finally {
          saving.current -= 1;
        }
      });
    },
    [storyId],
  );

  const rename = async (title: string) => {
    const next = title.trim();
    if (!next || !story || next === story.title) return;
    setEditError(null);
    try {
      applyStory(await storiesApi.update(storyId, { title: next }));
    } catch (err) {
      setEditError(getErrorMessage(err, 'The title could not be saved. Please try again.'));
    }
  };

  const saveNarrator = async (narrator: StoryNarrator) => {
    applyStory(await storiesApi.update(storyId, { narrator }));
  };

  const remove = async () => {
    try {
      await storiesApi.remove(storyId);
      navigate('/characters?tab=stories', { replace: true });
    } catch (err) {
      setEditError(getErrorMessage(err, 'The story could not be deleted. Please try again.'));
    }
  };

  // Provider steps are estimated and start only after the edits on their way are saved.
  const settled = () => saveChain.current;

  if (loadError && !story) {
    return (
      <div className="mx-auto max-w-md py-16 text-center">
        <SEO title="Story" noindex />
        <p className="text-base font-semibold">This story could not be opened</p>
        <p className="mt-1 text-sm text-muted-foreground">{loadError}</p>
        <Button asChild variant="outline" className="mt-5">
          <Link to="/characters?tab=stories">Back to stories</Link>
        </Button>
      </div>
    );
  }

  if (!story) {
    return (
      <div aria-busy="true" aria-label="Loading story">
        <Skeleton className="h-4 w-28" />
        <Skeleton className="mt-3 h-8 w-72" />
        <Skeleton className="mt-2 h-4 w-48" />
        <div className="mt-6 grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
          <Skeleton className="h-[420px] rounded-xl" />
          <div className="hidden space-y-3 lg:block">
            <Skeleton className="h-40 rounded-xl" />
            <Skeleton className="h-40 rounded-xl" />
          </div>
        </div>
      </div>
    );
  }

  const members = (story.cast_ids ?? []).map((id) => memberOf(cast, id));
  const shotNumber = (id: string) => story.plan.shots.findIndex((s) => s.id === id) + 1;
  const shotHasClip = (id: string) => !!story.plan.shots.find((s) => s.id === id)?.clip;
  const videoModelLabel = story.video_models?.find((m) => m.id === video.video_model)?.label ?? video.video_model;
  const videoLabel = `${videoModelLabel} at ${video.resolution}`;
  const bulkLabel = makeStepLabel(progress) ?? 'Make shots';
  const voiceOnly = progress.toMake.length === 0;

  return (
    <>
      <SEO title={story.title || 'Story'} noindex />

      <Link
        to="/characters?tab=stories"
        className="rounded-sm text-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        Back to stories
      </Link>

      <header className="mb-4 mt-2 flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h1 className="sr-only">{story.title || 'Untitled story'}</h1>
          <EditableText
            value={story.title}
            placeholder="Untitled story"
            maxLength={200}
            disabled={locked}
            onCommit={(title) => void rename(title)}
            className="-ml-2 text-2xl font-semibold tracking-tight"
          />
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-sm text-muted-foreground">
            <span>{formatLabel(story.format, story.format_label)}</span>
            <span className="font-mono text-xs tabular">{story.aspect}</span>
            <span className="font-mono text-xs tabular">{story.target_seconds} s</span>
            {members.length > 0 && (
              <span className="flex items-center gap-1" aria-label="Cast">
                {members.map((m) => (
                  <CastAvatar key={m.id} member={m} size="sm" />
                ))}
              </span>
            )}
          </div>
        </div>
        <Button variant="ghost" size="sm" onClick={() => setConfirmDelete(true)} disabled={locked} className="hover:text-destructive">
          Delete story
        </Button>
      </header>

      {(notice || editError) && (
        <div
          className={cn(
            'mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-sm',
            notice ? 'border-warning/30 bg-warning/10 text-warning' : 'border-destructive/30 bg-destructive/10 text-destructive',
          )}
        >
          <p>{notice ?? editError}</p>
          <button
            type="button"
            onClick={() => {
              setNotice(null);
              setEditError(null);
            }}
            className="text-xs text-muted-foreground hover:text-foreground"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Mobile: chat and shots as two tabs */}
      <div role="tablist" aria-label="Story" className="mb-3 grid grid-cols-2 gap-1 rounded-md border border-border bg-secondary/40 p-1 lg:hidden">
        {([
          { id: 'chat', label: 'Director' },
          { id: 'shots', label: `Shots${progress.total ? ` (${progress.total})` : ''}` },
        ] as { id: Pane; label: string }[]).map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={pane === t.id}
            onClick={() => setPane(t.id)}
            className={cn(
              'rounded py-2 text-sm transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
              pane === t.id ? 'bg-background text-foreground shadow-card' : 'text-muted-foreground hover:text-foreground',
            )}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
        <section
          aria-label="Director"
          className={cn(
            'h-[calc(100dvh-20rem)] min-h-[460px] min-w-0 rounded-xl border border-border bg-card/40 p-4 lg:block',
            pane === 'chat' ? 'block' : 'hidden',
          )}
        >
          <DirectorChat story={story} turn={turn} busyElsewhere={busyElsewhere} />
        </section>

        <section
          aria-label="Shots"
          className={cn(
            'min-w-0 lg:block lg:h-[calc(100dvh-20rem)] lg:min-h-[460px] lg:overflow-y-auto lg:pr-1',
            pane === 'shots' ? 'block' : 'hidden',
          )}
        >
          <ShotsPanel
            story={story}
            cast={cast}
            config={config}
            disabled={locked}
            planning={turn.sending || busyElsewhere}
            onEditShot={editShot}
            onRemake={(shotId) => setPaid({ kind: 'shots', shotIds: [shotId] })}
            onSaveNarrator={saveNarrator}
          />
          <div className="mt-4">
            <MusicPanel
              story={story}
              disabled={locked}
              joinWithMusic={joinWithMusic}
              level={musicLevel}
              onJoinWithMusic={setJoinMusicChoice}
              onLevel={setMusicLevel}
              onMake={(mood) => setPaid({ kind: 'music', mood })}
              onStory={applyStory}
            />
          </div>
        </section>
      </div>

      <ProduceBar
        story={story}
        progress={progress}
        locked={locked}
        video={video}
        onVideo={pickVideo}
        onMake={() => setPaid({ kind: 'shots', shotIds: null })}
        onJoin={() => setPaid({ kind: 'stitch' })}
      />

      {paid?.kind === 'shots' && (
        <StoryQuoteDialog
          onClose={() => setPaid(null)}
          title={
            paid.shotIds
              ? `Make shot ${shotNumber(paid.shotIds[0])}${shotHasClip(paid.shotIds[0]) ? ' again' : ''}`
              : bulkLabel
          }
          description={
            paid.shotIds
              ? shotHasClip(paid.shotIds[0])
                ? `The shot is filmed again with ${videoLabel}, with its current prompt, cast and line. If the new take fails, the current clip is kept.`
                : `This one shot is filmed with ${videoLabel}, with its prompt, cast and line. Make the others when you are ready, then join them.`
              : voiceOnly
                ? 'The narration you changed is voiced in the narrator voice, ready for joining.'
                : 'Each shot becomes a video clip with your tagged characters and their spoken lines, and the narration is voiced. A shot that fails can be made again.'
          }
          confirmLabel={paid.shotIds ? 'Make shot' : voiceOnly ? 'Voice it' : 'Make shots'}
          keyPrefix="story-shots"
          loadQuote={async () => {
            await settled();
            return storiesApi.quote(storyId, { step: 'shots', shot_ids: paid.shotIds ?? undefined, ...video });
          }}
          onConfirm={async (quote, idempotencyKey) => {
            await settled();
            const res = await storiesApi.produce(storyId, {
              shot_ids: paid.shotIds ?? undefined,
              expected_usd: quote.estimated_usd,
              idempotency_key: idempotencyKey,
              ...video,
            });
            applyStory(res.story);
            if (res.warnings && res.warnings.length > 0) setNotice(res.warnings.join(' '));
            setPane('shots');
          }}
        />
      )}
      {paid?.kind === 'music' && (
        <StoryQuoteDialog
          onClose={() => setPaid(null)}
          title="Make music for this story"
          description="An instrumental track is composed to the story's length, with its changes on the shot cuts. It is saved in My Assets and plays under the clips when you join the story."
          confirmLabel="Make music"
          keyPrefix="story-music"
          loadQuote={async () => {
            await settled();
            return storiesApi.quote(storyId, { step: 'music', mood: paid.mood });
          }}
          onConfirm={async (quote, idempotencyKey) => {
            const job = await storiesApi.makeMusic(storyId, {
              mood: paid.mood,
              expected_usd: quote.estimated_usd,
              idempotency_key: idempotencyKey,
            });
            setStory((s) => (s ? { ...s, music_job: job } : s));
            setJoinMusicChoice(null);
            void reload();
          }}
        />
      )}
      {paid?.kind === 'stitch' && (
        <StoryQuoteDialog
          onClose={() => setPaid(null)}
          title={joinWithMusic ? 'Join into one video with music' : 'Join into one video'}
          description={
            joinWithMusic
              ? "The shots are joined in order with their sound, the narration and the story's music into one video, saved in My Gallery."
              : 'The shots are joined in order with their sound and the narration into one video, saved in My Gallery.'
          }
          confirmLabel="Join"
          localWork
          keyPrefix="story-join"
          loadQuote={async () => {
            await settled();
            return storiesApi.quote(storyId, { step: 'stitch', music: joinWithMusic });
          }}
          onConfirm={async (quote, idempotencyKey) => {
            await settled();
            const job = await storiesApi.stitch(storyId, {
              expected_usd: quote.estimated_usd,
              idempotency_key: idempotencyKey,
              music: joinWithMusic,
              music_level: musicLevel,
            });
            // Shown as joining at once; the next read brings the server's view.
            setStory((s) => (s ? { ...s, status: 'stitching', stitch_job: job } : s));
            void reload();
          }}
        />
      )}

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title={`Delete "${story.title || 'Untitled story'}"?`}
        description="The story, its chat and its shot list are deleted. Clips and the joined video stay in My Gallery."
        confirmText="Delete"
        variant="destructive"
        onConfirm={remove}
      />
    </>
  );
}

/** /characters/stories/:id: the director chat, the shots and the joined video of one story. */
export function CharacterStoryPage() {
  const { id } = useParams<{ id: string }>();
  const storyId = Number(id);
  if (!Number.isInteger(storyId) || storyId <= 0) {
    return (
      <div className="mx-auto max-w-md py-16 text-center">
        <SEO title="Story" noindex />
        <p className="text-base font-semibold">This story could not be found</p>
        <p className="mt-1 text-sm text-muted-foreground">Open it again from your stories.</p>
        <Button asChild variant="outline" className="mt-5">
          <Link to="/characters?tab=stories">Back to stories</Link>
        </Button>
      </div>
    );
  }
  // A new story id is a new screen: nothing of the previous story carries over.
  return <StoryScreen key={storyId} storyId={storyId} />;
}
