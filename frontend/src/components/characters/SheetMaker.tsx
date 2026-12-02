import { useEffect, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { friendlyError } from '@/utils/errors';
import {
  charactersApi,
  errorCode,
  errorQuote,
  isJobFinished,
  type CharacterElement,
  type Job,
  type SheetSource,
} from '@/api/characters';
import {
  usdText,
  formatSeconds,
  jobStatusText,
  toActionError,
  useElapsedSince,
  useIdempotencyKey,
  useJobPolling,
  useLiveQuote,
  type ActionErrorInfo,
} from './lib';
import { ActionError } from './shared';

interface SheetMakerProps {
  characterId: number;
  name: string;
  // A location's sheet is a wide view, the reverse angle and a detail; a
  // prop's a front, side and back turnaround. Changes the words only.
  element?: CharacterElement;
  source: SheetSource;
  // Why this character cannot be generated (consent, safety), or null.
  blockReason?: string | null;
  // A sheet job already running for this character (resumed, not started again).
  resumeJobId?: number | null;
  // Shows "Use this sheet" once the sheet is ready.
  onUse?: (job: Job) => void | Promise<void>;
  onStarted?: (job: Job) => void;
  onFinished?: (job: Job) => void;
  className?: string;
}

// What the empty sheet placeholder says it will hold.
function sheetIntro(element: CharacterElement, name: string): string {
  if (element === 'location') {
    return `One image with three views of ${name}: a wide view, the reverse angle and a detail. Every image and video set there starts from it.`;
  }
  if (element === 'prop') {
    return `One image with three views of ${name}: the front, the side and the back on a plain gray backdrop. Every image and video it appears in starts from it.`;
  }
  return `One image with three views of ${name}: the front, the back and the face up close. Every image and video of ${name} starts from it.`;
}

const SHEET_NOUN: Record<CharacterElement, string> = { character: 'Character', location: 'Location', prop: 'Prop' };

/**
 * The identity sheet step: a 16:9 placeholder, "Make sheet, ~$0.20" with
 * the live estimate, then the job's progress (accent outline, status line,
 * elapsed seconds, polled every 3 s) and the result large.
 */
export function SheetMaker({
  characterId,
  name,
  element = 'character',
  source,
  blockReason,
  resumeJobId,
  onUse,
  onStarted,
  onFinished,
  className,
}: SheetMakerProps) {
  const [job, setJob] = useState<Job | null>(null);
  const [starting, setStarting] = useState(false);
  const [using, setUsing] = useState(false);
  const [error, setError] = useState<ActionErrorInfo | null>(null);
  const submitting = useRef(false);
  const blocked = !!blockReason;
  const quote = useLiveQuote(!blocked ? { kind: 'sheet', character_id: characterId, source } : null, 0);
  const requestKey = useIdempotencyKey(`sheet-${characterId}`);

  // Pick up a sheet that is already being made (the dialog was closed while it ran).
  useEffect(() => {
    if (!resumeJobId || job?.id === resumeJobId) return;
    let live = true;
    charactersApi
      .job(resumeJobId)
      .then((j) => {
        if (live) setJob(j);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [resumeJobId, job?.id]);

  useJobPolling(
    job,
    (next) => {
      setJob(next);
      if (isJobFinished(next)) onFinished?.(next);
    },
    3000,
  );

  const running = !!job && !isJobFinished(job);
  const done = job?.status === 'done';
  const failed = !!job && (job.status === 'failed' || job.status === 'cancelled');
  const elapsed = useElapsedSince(job?.created_at, running);
  const url = done ? job?.result?.url ?? null : null;
  const price = quote.quote ? usdText(quote.quote.estimated_usd) : null;

  const start = async () => {
    // Only the estimate on the button, for exactly this request, is ever sent.
    const shown = quote.quote;
    if (submitting.current || !shown || quote.pricing) return;
    submitting.current = true;
    setStarting(true);
    setError(null);
    try {
      const next = await charactersApi.makeSheet(characterId, {
        source,
        expected_usd: shown.estimated_usd,
        // Pressed again after a lost answer: the same key gets back the same job, started once.
        idempotency_key: requestKey.keyFor(`${characterId}|${source}`),
      });
      requestKey.rotate();
      setJob(next);
      onStarted?.(next);
    } catch (err) {
      if (errorCode(err) === 'price_changed') {
        const fresh = errorQuote(err);
        if (fresh) quote.replace(fresh);
        else quote.refresh();
      }
      setError(toActionError(err, 'The sheet could not start. Please try again.'));
    } finally {
      submitting.current = false;
      setStarting(false);
    }
  };

  const use = async () => {
    if (!job || !onUse) return;
    setUsing(true);
    setError(null);
    try {
      await onUse(job);
    } catch (err) {
      setError(toActionError(err, 'This sheet could not be set. Please try again.'));
    } finally {
      setUsing(false);
    }
  };

  const busy = starting || running || using;
  const canStart = !blocked && !busy && !quote.error && !quote.pricing && !!quote.quote;
  const startLabel = (again: boolean) => {
    if (starting) return 'Starting';
    const verb = again ? 'Try again' : element === 'character' ? 'Make sheet' : `Make ${element} sheet`;
    return price ? `${verb}, ${price}` : verb;
  };

  return (
    <div className={cn('space-y-3', className)}>
      <div
        className={cn(
          'relative aspect-video w-full overflow-hidden rounded-xl border border-border bg-secondary/20',
          running && 'beam-border',
        )}
        aria-busy={running}
      >
        {url ? (
          <img src={url} alt={`${SHEET_NOUN[element]} sheet of ${name}`} className="absolute inset-0 h-full w-full object-contain" />
        ) : running ? (
          <div className="shimmer absolute inset-0 flex flex-col items-center justify-center gap-1 p-6 text-center">
            <p className="text-sm text-foreground" aria-live="polite">
              {job ? jobStatusText(job) : 'Making the sheet'}
            </p>
            {elapsed !== null && <p className="font-mono text-xs tabular text-muted-foreground">{formatSeconds(elapsed)}</p>}
          </div>
        ) : failed ? (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-1 p-6 text-center">
            <p className="max-w-prose text-sm text-destructive">
              {friendlyError(job?.error, 'The sheet could not be made. Please try again.')}
            </p>
          </div>
        ) : (
          <div className="absolute inset-0 flex items-center justify-center p-6 text-center">
            <p className="max-w-sm text-pretty text-sm text-muted-foreground">{sheetIntro(element, name)}</p>
          </div>
        )}
      </div>

      {blocked && <p className="text-sm text-destructive">{blockReason}</p>}

      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          {done && onUse && (
            <Button type="button" onClick={use} disabled={using}>
              {using && <Loader2 className="h-4 w-4 animate-spin" />}
              Use this sheet
            </Button>
          )}
          {running ? (
            <Button type="button" disabled>
              <Loader2 className="h-4 w-4 animate-spin" />
              {element === 'character' ? 'Making sheet' : `Making ${element} sheet`}
            </Button>
          ) : (
            <Button
              type="button"
              variant={done && onUse ? 'outline' : 'default'}
              onClick={start}
              disabled={!canStart}
            >
              {(starting || quote.pricing) && <Loader2 className="h-4 w-4 animate-spin" />}
              {quote.pricing && !starting ? 'Pricing' : startLabel(done || failed)}
            </Button>
          )}
        </div>
        {running && onUse && (
          <p className="text-xs text-muted-foreground">
            You can close this. The sheet keeps going and shows up on the {element}.
          </p>
        )}
        <ActionError error={error ?? quote.error} />
      </div>
    </div>
  );
}
