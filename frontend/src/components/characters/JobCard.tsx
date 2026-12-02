import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Download, Loader2, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ratioToCss } from '@/components/generate';
import { cn } from '@/lib/utils';
import { friendlyError } from '@/utils/errors';
import { isJobFinished, jobAspect, jobUsd, type Job } from '@/api/characters';
import { formatSeconds, jobStatusText, usdText, useElapsedSince } from './lib';

const KIND_LABEL: Record<Job['kind'], string> = {
  sheet: 'Sheet',
  look: 'Look',
  image: 'Image',
  video: 'Video',
  stitch: 'Story',
  music: 'Music',
};

const FAILED_TEXT = 'This one did not work. Please try again.';

/**
 * One result of a character job: a placeholder in the output's aspect ratio
 * with a steady accent outline while it runs, the image or video once done,
 * and the reason in plain words when it failed. Finished jobs can be removed
 * from the feed (the gallery keeps the image or video).
 */
export function JobCard({ job, onDelete, className }: { job: Job; onDelete?: (job: Job) => void | Promise<void>; className?: string }) {
  const [deleting, setDeleting] = useState(false);
  const finished = isJobFinished(job);
  const running = !finished;
  const elapsed = useElapsedSince(job.created_at, running);
  const aspect = jobAspect(job);
  const url = job.result?.url ?? null;
  const isVideo = job.kind === 'video' || job.kind === 'stitch';
  const failed = job.status === 'failed' || job.status === 'cancelled';

  const remove = async () => {
    if (!onDelete || deleting) return;
    setDeleting(true);
    try {
      await onDelete(job);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <article
      className={cn(
        'overflow-hidden rounded-xl border border-border bg-card',
        running && 'beam-border',
        className,
      )}
      aria-busy={running}
    >
      <div className="relative w-full bg-secondary/30" style={{ aspectRatio: ratioToCss(aspect, '9 / 16') }}>
        {job.status === 'done' && url ? (
          isVideo ? (
            <video
              src={url}
              poster={job.result?.thumbnail_url ?? undefined}
              controls
              playsInline
              preload="metadata"
              className="absolute inset-0 h-full w-full bg-background object-contain"
            />
          ) : (
            <img src={url} alt={job.prompt ?? 'Generated image'} loading="lazy" className="absolute inset-0 h-full w-full object-cover" />
          )
        ) : running ? (
          <div className="shimmer absolute inset-0 flex flex-col items-center justify-center gap-1 p-4 text-center">
            <p className="text-sm text-foreground" aria-live="polite">
              {jobStatusText(job)}
            </p>
            {elapsed !== null && <p className="font-mono text-xs tabular text-muted-foreground">{formatSeconds(elapsed)}</p>}
          </div>
        ) : (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-1 p-4 text-center">
            <p className="text-sm text-destructive">
              {friendlyError(job.error, job.status === 'cancelled' ? 'Cancelled.' : FAILED_TEXT)}
            </p>
          </div>
        )}
      </div>

      <div className="space-y-2 p-3">
        {job.prompt && <p className="line-clamp-2 text-xs text-muted-foreground" title={job.prompt}>{job.prompt}</p>}
        <div className="flex items-center gap-2">
          <span className="text-xs text-muted-foreground">
            {KIND_LABEL[job.kind]}
            <span className="font-mono tabular">
              {', '}
              {aspect}
              {isVideo && typeof job.result?.duration === 'number' ? `, ${Math.round(job.result.duration)}s` : ''}
            </span>
            {!failed && jobUsd(job) > 0 && (
              <span className="font-mono tabular">{`, ${usdText(jobUsd(job))}`}</span>
            )}
          </span>
          <div className="ml-auto flex items-center gap-1">
            {job.status === 'done' && url && (
              <>
                <Button asChild variant="ghost" size="sm" className="h-7 px-2">
                  <a href={url} download target="_blank" rel="noreferrer" aria-label="Download">
                    <Download className="h-3.5 w-3.5" />
                  </a>
                </Button>
                {(job.result?.image_id || job.result?.video_id) && (
                  <Button asChild variant="ghost" size="sm" className="h-7 px-2 text-xs">
                    <Link to="/gallery">Open in gallery</Link>
                  </Button>
                )}
              </>
            )}
            {finished && onDelete && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 px-2"
                onClick={remove}
                disabled={deleting}
                aria-label="Remove from this list"
                title="Remove from this list. The gallery keeps it."
              >
                {deleting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
              </Button>
            )}
          </div>
        </div>
      </div>
    </article>
  );
}
