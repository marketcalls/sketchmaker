import { useEffect, useState, type ReactNode } from 'react';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { isJobFinished, type Quote } from '@/api/characters';
import {
  makeStepLabel, storiesApi, STORY_VIDEO_MODELS_FALLBACK, type Story, type StoryProgress, type StoryQuoteStep,
  type StoryVideoChoice,
} from '@/api/characterStories';
import { videoApi } from '@/api/video';
import { parseUTCDate } from '@/lib/dateUtils';
import { friendlyError, getErrorMessage } from '@/utils/errors';
import { formatElapsed, usdText, useElapsed } from './storyKit';

// The shots quote also lists what each press makes, and how many shots wait
// for a later press (at most a few clips are made at once).
type ShotsQuote = Quote & { shots?: { shot_id: string; kind: string }[]; deferred?: number };

/** The Make button label from the quote: "Make 4 of 10 shots" when only some fit now. */
function makeLabelOf(label: string, quote: Quote | null): string {
  const q = quote as ShotsQuote | null;
  const deferred = Number(q?.deferred ?? 0);
  if (!q || deferred <= 0) return label;
  const now = (q.shots ?? []).filter((s) => s.kind === 'video').length;
  return now > 0 ? `Make ${now} of ${now + deferred} shots` : label;
}

/**
 * The estimate of a step for the button label, asked again when the plan or
 * the shots in scope change. Keyed state, so a stale estimate is never shown
 * for a newer plan.
 */
function usePreQuote(storyId: number, step: StoryQuoteStep, stateKey: string, enabled: boolean,
                     video?: StoryVideoChoice) {
  const videoKey = video ? `${video.video_model}|${video.resolution}` : '';
  const key = enabled ? `${storyId}|${step}|${stateKey}|${videoKey}` : null;
  const [state, setState] = useState<{ key: string; quote: Quote | null; error: string | null } | null>(null);

  useEffect(() => {
    if (!key) return;
    let live = true;
    const timer = window.setTimeout(() => {
      storiesApi
        .quote(storyId, { step, ...(video ?? {}) })
        .then((quote) => {
          if (live) setState({ key, quote, error: null });
        })
        .catch((err) => {
          if (live) setState({ key, quote: null, error: getErrorMessage(err, 'This step could not be priced.') });
        });
    }, 400);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
    // The video choice is part of key.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, storyId, step]);

  return state && state.key === key ? state : { quote: null, error: null };
}

const selectClass =
  'h-9 rounded-md border border-input bg-secondary/40 px-2 text-sm text-foreground focus-visible:border-ring focus-visible:outline-none disabled:opacity-60';

/** The two steps under the story: make the shots, then join them into one video. */
export function ProduceBar({
  story, progress, locked, video, onVideo, onMake, onJoin,
}: {
  story: Story;
  progress: StoryProgress;
  // The director is rewriting the plan.
  locked: boolean;
  // The model and resolution shots are filmed with (every Make button uses it).
  video: StoryVideoChoice;
  onVideo: (next: StoryVideoChoice) => void;
  onMake: () => void;
  onJoin: () => void;
}) {
  const models = story.video_models?.length ? story.video_models : STORY_VIDEO_MODELS_FALLBACK;
  const model = models.find((m) => m.id === video.video_model) ?? models[0];
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  const { total, ready, working, toMake, toVoice } = progress;
  const stitchJob = story.stitch_job;
  const stitchRunning = story.status === 'stitching' || (!!stitchJob && !isJobFinished(stitchJob));
  const allReady = total > 0 && ready === total;
  const output = story.output?.url ? story.output : null;
  // The joined video is of the current clips.
  const outputCurrent = !!output && story.status === 'done';
  const canJoin = allReady && toVoice.length === 0;
  // The newest join failed and joining is the step at hand.
  const stitchFailed = !stitchRunning && stitchJob?.status === 'failed' && canJoin && !outputCurrent;
  const startedAt = stitchRunning ? parseUTCDate(stitchJob?.created_at ?? null)?.getTime() ?? null : null;
  const elapsed = useElapsed(startedAt);

  const makeLabel = makeStepLabel(progress);
  const scope = `${story.plan_version}|${toMake.join(',')}|${toVoice.join(',')}|${ready}`;
  const make = usePreQuote(story.id, 'shots', scope, makeLabel !== null && !locked, video);
  const join = usePreQuote(story.id, 'stitch', scope, canJoin && !stitchRunning && !locked);

  const makePrimary = makeLabel !== null;
  const joinPrimary = !makePrimary && canJoin && !outputCurrent;
  const joinLabel = output ? 'Join again' : 'Join into one video';

  const download = async () => {
    if (!output) return;
    setDownloadError(null);
    const name = `${(story.title || 'story').replace(/[^\w-]+/g, '-').slice(0, 60) || 'story'}.mp4`;
    if (!output.video_id) {
      window.open(output.url, '_blank', 'noopener');
      return;
    }
    setDownloading(true);
    try {
      await videoApi.downloadVideo(output.video_id, name);
    } catch {
      setDownloadError('The download did not start. Try again, or open the video in My Gallery.');
    } finally {
      setDownloading(false);
    }
  };

  let status: ReactNode;
  if (total === 0) {
    status = <span className="text-muted-foreground">Plan the shots with the director first.</span>;
  } else if (stitchRunning) {
    status = (
      <span className="flex items-center gap-2 text-foreground">
        <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" aria-hidden="true" />
        Joining the shots into one video
        {startedAt !== null && <span className="font-mono text-xs tabular text-muted-foreground">{formatElapsed(elapsed)}</span>}
      </span>
    );
  } else if (outputCurrent && canJoin) {
    status = <span className="text-foreground">Your video is ready.</span>;
  } else {
    status = (
      <span className="flex items-center gap-2 text-foreground">
        {working > 0 && <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" aria-hidden="true" />}
        <span>
          <span className="font-mono tabular">{ready}</span> of <span className="font-mono tabular">{total}</span> shots ready
          {working > 0 && <span className="text-muted-foreground">, {working} being made</span>}
          {working === 0 && allReady && toVoice.length > 0 && (
            <span className="text-muted-foreground">, narration not voiced yet</span>
          )}
        </span>
      </span>
    );
  }

  const note =
    downloadError ??
    (stitchFailed ? friendlyError(stitchJob?.error, 'The shots could not be joined. Please try again.') : null) ??
    (makePrimary ? make.error : canJoin && !stitchRunning ? join.error : null);

  return (
    <div className="glass sticky bottom-4 z-20 mt-4 rounded-xl px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1 text-sm" aria-live="polite">
          {status}
          {total > 0 && (
            <div className="mt-2 h-1 max-w-xs overflow-hidden rounded-full bg-secondary">
              <div
                className="h-full rounded-full bg-primary transition-[width] duration-300"
                style={{ width: `${Math.round((ready / total) * 100)}%` }}
              />
            </div>
          )}
          {note && <p className="mt-1.5 text-xs text-destructive">{note}</p>}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {total > 0 && (
            <div className="flex items-center gap-1.5" title={`${model.label} makes clips of ${model.min_seconds} s and up.`}>
              <select
                value={model.id}
                disabled={locked}
                aria-label="Video model"
                onChange={(e) => {
                  const next = models.find((m) => m.id === e.target.value) ?? models[0];
                  const resolution = next.resolutions.includes(video.resolution) ? video.resolution : next.resolutions[0];
                  onVideo({ video_model: next.id, resolution });
                }}
                className={selectClass}
              >
                {models.map((m) => (
                  <option key={m.id} value={m.id} className="bg-popover text-foreground">
                    {m.label}
                  </option>
                ))}
              </select>
              <select
                value={model.resolutions.includes(video.resolution) ? video.resolution : model.resolutions[0]}
                disabled={locked}
                aria-label="Video resolution"
                onChange={(e) => onVideo({ video_model: model.id, resolution: e.target.value })}
                className={`${selectClass} font-mono tabular`}
              >
                {model.resolutions.map((r) => (
                  <option key={r} value={r} className="bg-popover text-foreground">
                    {r}
                  </option>
                ))}
              </select>
            </div>
          )}
          {(makeLabel !== null || working > 0) && (
            <Button variant={makePrimary ? 'default' : 'outline'} disabled={locked || makeLabel === null} onClick={onMake}>
              {makeLabel === null && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
              {makeLabel === null
                ? 'Making shots'
                : make.quote
                  ? `${makeLabelOf(makeLabel, make.quote)}${make.quote.estimated_usd > 0 ? `, ${usdText(make.quote.estimated_usd)}` : ''}`
                  : makeLabel}
            </Button>
          )}
          {total > 0 && (
            <Button
              variant={joinPrimary ? 'default' : 'outline'}
              disabled={locked || !canJoin || stitchRunning}
              title={!allReady ? 'Every shot needs a clip first.' : !canJoin ? 'Voice the narration first.' : undefined}
              onClick={onJoin}
            >
              {stitchRunning && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
              {stitchRunning ? 'Joining' : join.quote && join.quote.estimated_usd > 0 ? `${joinLabel}, ${usdText(join.quote.estimated_usd)}` : joinLabel}
            </Button>
          )}
          {output && (
            <Button variant={!makePrimary && !joinPrimary ? 'default' : 'outline'} disabled={downloading} onClick={download}>
              {downloading && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
              {downloading ? 'Downloading' : 'Download video'}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
