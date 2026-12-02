import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ChevronDown, Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { Skeleton } from '@/components/ui/skeleton';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { cn } from '@/lib/utils';
import { getErrorMessage } from '@/utils/errors';
import { useCharactersStore, type CreateDraft } from '@/stores/charactersStore';
import {
  charactersApi,
  elementOf,
  errorCode,
  errorQuote,
  findHandles,
  isJobFinished,
  lineSeconds,
  type Character,
  type CharacterAspect,
  type CharacterElement,
  type ImageQuality,
  type Job,
  type QuoteBody,
  type SceneMode,
  type SpokenLine,
  type VideoResolution,
} from '@/api/characters';
import { CharacterAvatar } from './CharacterAvatar';
import { JobCard } from './JobCard';
import { MentionInput } from './MentionInput';
import {
  usdText,
  elementLabelOf,
  toActionError,
  useIdempotencyKey,
  useJobsPolling,
  useLiveQuote,
  type ActionErrorInfo,
} from './lib';
import { ActionError, ChoiceChips, FieldLabel, Segmented } from './shared';

const QUALITY_LABEL: Record<ImageQuality, string> = { fast: 'Fast', detailed: 'Detailed' };

// "1 location", "3 props".
const ELEMENT_NOUN: Record<CharacterElement, [string, string]> = {
  character: ['character', 'characters'],
  location: ['location', 'locations'],
  prop: ['prop', 'props'],
};
function countOf(n: number, element: CharacterElement): string {
  return `${n} ${ELEMENT_NOUN[element][n === 1 ? 0 : 1]}`;
}

function readyLooks(c: Character) {
  return (c.looks ?? []).filter((l) => l.status === 'ready');
}

// One tagged character, location or prop: who or what, and which of its looks this shot uses.
function CastChip({
  character,
  lookId,
  onLook,
  disabled,
}: {
  character: Character;
  lookId: number | null;
  onLook: (id: number) => void;
  disabled?: boolean;
}) {
  const looks = readyLooks(character);
  const current = looks.find((l) => l.id === lookId) ?? looks.find((l) => l.is_primary) ?? looks[0] ?? null;
  return (
    <li className="flex min-w-0 items-center gap-2 rounded-lg border border-border bg-secondary/20 py-1 pl-1 pr-1.5">
      <CharacterAvatar character={character} size="sm" />
      <span className="min-w-0 flex-1 truncate text-sm">
        {character.name}
        {elementOf(character) !== 'character' && (
          <span className="ml-1.5 text-xs text-muted-foreground">{elementLabelOf(character)}</span>
        )}
      </span>
      {looks.length > 1 ? (
        <Select value={current ? String(current.id) : undefined} onValueChange={(v) => onLook(Number(v))} disabled={disabled}>
          <SelectTrigger className="h-7 w-36 text-xs" aria-label={`Look for ${character.name}`}>
            <SelectValue placeholder="Look" />
          </SelectTrigger>
          <SelectContent>
            {looks.map((l) => (
              <SelectItem key={l.id} value={String(l.id)}>
                {l.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      ) : (
        <span className="truncate text-xs text-muted-foreground">{current ? current.name : 'No sheet yet'}</span>
      )}
    </li>
  );
}

function FeedSkeleton() {
  return (
    <div className="grid grid-cols-1 items-start gap-4 sm:grid-cols-2 xl:grid-cols-3" aria-label="Loading results">
      {Array.from({ length: 6 }).map((_, i) => (
        <div key={i} className="overflow-hidden rounded-xl border border-border bg-card">
          <Skeleton className={cn('w-full rounded-none', i % 3 === 1 ? 'aspect-video' : 'aspect-[9/16]')} />
          <div className="space-y-1.5 p-3">
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-1/2" />
          </div>
        </div>
      ))}
    </div>
  );
}

/**
 * Create: a composer (Image or Video, a prompt with @tags of characters, a
 * location and props, the cast of the shot with a look each, aspect, length
 * and an optional spoken line by a tagged character) and the feed of results,
 * newest first. `tag` (from ?tag=) prefills "@handle ".
 */
export function CreateTab({ tag, onTagUsed }: { tag?: string | null; onTagUsed?: () => void }) {
  const config = useCharactersStore((s) => s.config);
  const characters = useCharactersStore((s) => s.characters);
  const charactersLoaded = useCharactersStore((s) => s.loaded);
  const loadCharacters = useCharactersStore((s) => s.loadCharacters);
  const archived = useCharactersStore((s) => s.archived);
  const loadArchived = useCharactersStore((s) => s.loadArchived);
  const draft = useCharactersStore((s) => s.draft);
  const setDraft = useCharactersStore((s) => s.setDraft);

  const [jobs, setJobs] = useState<Job[]>([]);
  const [feedLoaded, setFeedLoaded] = useState(false);
  const [feedError, setFeedError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<ActionErrorInfo | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const sending = useRef(false);

  useEffect(() => {
    void loadCharacters();
    void loadArchived();
  }, [loadCharacters, loadArchived]);

  // ?tag=handle starts the prompt with that character, once.
  useEffect(() => {
    if (!tag) return;
    const handle = tag.toLowerCase().replace(/^@/, '');
    const prompt = useCharactersStore.getState().draft.prompt;
    if (!findHandles(prompt).includes(handle)) {
      setDraft({ prompt: prompt.trim() ? `@${handle} ${prompt}` : `@${handle} ` });
    }
    onTagUsed?.();
  }, [tag, onTagUsed, setDraft]);

  const loadFeed = useCallback(async () => {
    try {
      // Story clips live on their story page; this feed is what was made here.
      const list = await charactersApi.jobs({ kinds: 'image,video', story_id: 'none', limit: 30 });
      setJobs(list.sort((a, b) => b.id - a.id));
      setFeedError(null);
    } catch (err) {
      setFeedError(getErrorMessage(err, 'Your results could not be loaded. Please try again.'));
    } finally {
      setFeedLoaded(true);
    }
  }, []);

  useEffect(() => {
    void loadFeed();
  }, [loadFeed]);

  const pendingIds = useMemo(() => jobs.filter((j) => !isJobFinished(j)).map((j) => j.id), [jobs]);
  useJobsPolling(
    pendingIds,
    (next) => {
      setJobs((list) => list.map((j) => (j.id === next.id ? next : j)));
    },
    4000,
  );

  const { mode, prompt, aspect, duration, resolution, quality, looks, lineOn, lineSpeaker, lineText } = draft;
  const isVideo = mode === 'video';
  const aspects = (isVideo ? config?.video.aspects : config?.image.aspects) ?? ['9:16', '16:9', '1:1'];
  const durations = config?.video.durations ?? [5, 10, 15];
  const resolutions = config?.video.resolutions ?? ['480p', '768p', '1080p'];
  const promptMax = config?.limits.prompt_max ?? 2000;
  const lineMax = config?.limits.line_max ?? 300;
  // Tags in one scene, per element (the server refuses more with too_many_*).
  const limits = isVideo ? config?.video : config?.image;
  const maxTags: Record<CharacterElement, number> = {
    character: limits?.max_characters ?? (isVideo ? 3 : 4),
    location: limits?.max_locations ?? 1,
    prop: limits?.max_props ?? (isVideo ? 2 : 3),
  };

  const handles = useMemo(() => findHandles(prompt), [prompt]);
  const byHandle = useMemo(
    () => new Map(characters.filter((c) => !!c.handle).map((c) => [c.handle.toLowerCase(), c])),
    [characters],
  );
  const archivedByHandle = useMemo(
    () => new Map(archived.filter((c) => !!c.handle).map((c) => [c.handle.toLowerCase(), c])),
    [archived],
  );
  const tagged = handles.map((h) => byHandle.get(h)).filter((c): c is Character => !!c);
  const resting = handles.map((h) => (byHandle.has(h) ? undefined : archivedByHandle.get(h))).filter(
    (c): c is Character => !!c,
  );
  const unknown = charactersLoaded ? handles.filter((h) => !byHandle.has(h) && !archivedByHandle.has(h)) : [];
  // Only characters speak lines.
  const taggedCharacters = tagged.filter((c) => elementOf(c) === 'character');
  const tagCounts: Record<CharacterElement, number> = { character: 0, location: 0, prop: 0 };
  for (const c of tagged) tagCounts[elementOf(c)] += 1;
  const overLimit = (['character', 'location', 'prop'] as CharacterElement[]).filter((el) => tagCounts[el] > maxTags[el]);

  // Only looks that still exist and are ready go to the server; the rest use the default look.
  const looksRequest: Record<string, number> = {};
  for (const c of tagged) {
    const chosen = looks[String(c.id)];
    if (chosen && readyLooks(c).some((l) => l.id === chosen)) looksRequest[String(c.id)] = chosen;
  }
  const speaker = taggedCharacters.find((c) => c.id === lineSpeaker) ?? taggedCharacters[0] ?? null;
  const lineTrimmed = lineText.trim();
  const line: SpokenLine | undefined =
    isVideo && lineOn && speaker && lineTrimmed ? { character_id: speaker.id, text: lineTrimmed } : undefined;
  const needSeconds = lineTrimmed ? lineSeconds(lineTrimmed) : 0;

  const body: QuoteBody | null =
    prompt.trim()
      ? isVideo
        ? {
            kind: 'video',
            prompt: prompt.trim(),
            aspect,
            duration,
            resolution,
            ...(Object.keys(looksRequest).length ? { looks: looksRequest } : {}),
            ...(line ? { line } : {}),
          }
        : {
            kind: 'image',
            prompt: prompt.trim(),
            aspect,
            quality,
            ...(Object.keys(looksRequest).length ? { looks: looksRequest } : {}),
          }
      : null;
  const quote = useLiveQuote(body, 400);
  const requestKey = useIdempotencyKey('scene');

  const update = (patch: Partial<CreateDraft>) => {
    setDraft(patch);
    setSubmitError(null);
  };

  const setMode = (next: SceneMode) => {
    const nextAspects = (next === 'video' ? config?.video.aspects : config?.image.aspects) ?? aspects;
    update({ mode: next, aspect: nextAspects.includes(aspect) ? aspect : nextAspects[0] });
  };

  // Only the estimate shown on the button, for exactly this request, is ever sent.
  const shownQuote = quote.quote;
  const canGenerate = !!body && !submitting && !quote.error && !quote.pricing && !!shownQuote;

  const generate = async () => {
    if (!body || !canGenerate || !shownQuote || sending.current) return;
    sending.current = true;
    setSubmitting(true);
    setSubmitError(null);
    const request = {
      mode,
      prompt: prompt.trim(),
      aspect,
      ...(isVideo ? { duration, resolution } : { quality }),
      ...(Object.keys(looksRequest).length ? { looks: looksRequest } : {}),
      ...(line ? { line } : {}),
    };
    try {
      const job = await charactersApi.createScene({
        ...request,
        expected_usd: shownQuote.estimated_usd,
        // The same request pressed again (after a lost answer) reuses its key
        // and gets back the job it made, started once.
        idempotency_key: requestKey.keyFor(JSON.stringify(request)),
      });
      requestKey.rotate();
      setJobs((list) => [job, ...list.filter((j) => j.id !== job.id)]);
    } catch (err) {
      if (errorCode(err) === 'price_changed') {
        const fresh = errorQuote(err);
        if (fresh) quote.replace(fresh);
        else quote.refresh();
      }
      setSubmitError(toActionError(err, 'This could not start. Please try again.'));
    } finally {
      sending.current = false;
      setSubmitting(false);
    }
  };

  const removeJob = async (job: Job) => {
    try {
      await charactersApi.deleteJob(job.id);
      setJobs((list) => list.filter((j) => j.id !== job.id));
    } catch (err) {
      setFeedError(getErrorMessage(err, 'This result could not be removed. Please try again.'));
    }
  };

  const price = quote.quote ? usdText(quote.quote.estimated_usd) : null;
  const perSecond = config?.prices.video_per_second ?? {};

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-[380px_minmax(0,1fr)]">
      <section aria-label="Composer" className="panel h-fit space-y-4 rounded-xl p-4 lg:sticky lg:top-20">
        <Segmented<SceneMode>
          label="What to make"
          value={mode}
          onChange={setMode}
          options={[
            { value: 'image', label: 'Image' },
            { value: 'video', label: 'Video' },
          ]}
          className="w-full"
        />

        <div>
          <FieldLabel htmlFor="cc-prompt" hint={prompt.length > promptMax * 0.8 ? `${prompt.length} / ${promptMax}` : undefined}>
            Prompt
          </FieldLabel>
          <MentionInput
            id="cc-prompt"
            value={prompt}
            onChange={(v) => update({ prompt: v })}
            characters={characters}
            onSubmit={() => void generate()}
            maxLength={promptMax}
            rows={5}
            aria-describedby="cc-prompt-help"
            placeholder={
              isVideo
                ? 'Type @ to add your cast. @zara walks into @workshop at night holding @watch, the camera follows her'
                : 'Type @ to add your cast. @zara in @workshop at dawn, holding @watch'
            }
          />
          <p id="cc-prompt-help" className="mt-1 text-xs text-muted-foreground">
            Type @ to tag characters, a location and props. Up to {countOf(maxTags.character, 'character')},{' '}
            {countOf(maxTags.location, 'location')} and {countOf(maxTags.prop, 'prop')} in one {isVideo ? 'video' : 'image'}.
          </p>
        </div>

        {(tagged.length > 0 || unknown.length > 0 || resting.length > 0) && (
          <div>
            <FieldLabel>In this shot</FieldLabel>
            <ul className="space-y-1.5">
              {tagged.map((c) => (
                <CastChip
                  key={c.id}
                  character={c}
                  lookId={looks[String(c.id)] ?? null}
                  onLook={(id) => update({ looks: { ...looks, [String(c.id)]: id } })}
                />
              ))}
            </ul>
            {overLimit.map((el) => (
              <p key={el} className="mt-1.5 text-xs text-warning">
                {countOf(tagCounts[el], el)} tagged. One {isVideo ? 'video' : 'image'} takes up to{' '}
                {countOf(maxTags[el], el)}.
              </p>
            ))}
            {unknown.length > 0 && (
              <p className="mt-1.5 text-xs text-warning">
                {unknown.map((h) => `@${h}`).join(', ')} {unknown.length === 1 ? 'is' : 'are'} not in your cast.
              </p>
            )}
            {resting.map((c) => (
              <p key={c.id} className="mt-1.5 text-xs text-warning">
                @{c.handle} is archived.{' '}
                <Link to={`/characters/${c.id}`} className="text-foreground underline underline-offset-4">
                  Restore {c.name}
                </Link>
              </p>
            ))}
          </div>
        )}

        <div className={cn('grid gap-4', isVideo && 'sm:grid-cols-2 lg:grid-cols-1')}>
          <div>
            <FieldLabel>Aspect</FieldLabel>
            <ChoiceChips<CharacterAspect>
              label="Aspect"
              value={aspect}
              onChange={(v) => update({ aspect: v })}
              options={aspects.map((a) => ({ value: a, label: <span className="font-mono">{a}</span> }))}
            />
          </div>
          {isVideo && (
            <div>
              <FieldLabel>Length</FieldLabel>
              <ChoiceChips<string>
                label="Length"
                value={String(duration)}
                onChange={(v) => update({ duration: Number(v) })}
                options={durations.map((d) => ({ value: String(d), label: <span className="font-mono">{d}s</span> }))}
              />
            </div>
          )}
        </div>

        {isVideo && (
          <div className="space-y-3 rounded-lg border border-border bg-secondary/20 p-3">
            <div className="flex items-center justify-between gap-3">
              <label htmlFor="cc-line" className="text-sm">
                Add a spoken line
              </label>
              <Switch id="cc-line" checked={lineOn} onCheckedChange={(v) => update({ lineOn: v })} />
            </div>
            {lineOn &&
              (taggedCharacters.length === 0 ? (
                <p className="text-xs text-muted-foreground">Tag a character in the prompt to give them a line.</p>
              ) : (
                <div className="space-y-2">
                  <Select
                    value={speaker ? String(speaker.id) : undefined}
                    onValueChange={(v) => update({ lineSpeaker: Number(v) })}
                  >
                    <SelectTrigger className="h-9" aria-label="Who speaks">
                      <SelectValue placeholder="Who speaks" />
                    </SelectTrigger>
                    <SelectContent>
                      {taggedCharacters.map((c) => (
                        <SelectItem key={c.id} value={String(c.id)}>
                          {c.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Input
                    value={lineText}
                    onChange={(e) => update({ lineText: e.target.value })}
                    maxLength={lineMax}
                    placeholder="What they say"
                    aria-label="What they say"
                    aria-describedby="cc-line-help"
                  />
                  <p id="cc-line-help" className="text-xs text-muted-foreground">
                    {lineTrimmed ? `About ${needSeconds} s. ` : ''}
                    {speaker?.voice?.voice_id ? (
                      `Voice: ${speaker.voice.label || speaker.voice.voice_id}.`
                    ) : speaker ? (
                      <>
                        {speaker.name} has no voice yet.{' '}
                        <Link to={`/characters/${speaker.id}`} className="text-foreground underline underline-offset-4">
                          Pick one
                        </Link>
                      </>
                    ) : null}
                  </p>
                  {needSeconds > duration && (
                    <p className="text-xs text-warning">
                      This line needs about {needSeconds} s. Pick a longer length or shorten it.
                    </p>
                  )}
                </div>
              ))}
          </div>
        )}

        <Collapsible open={moreOpen} onOpenChange={setMoreOpen}>
          <CollapsibleTrigger asChild>
            <Button type="button" variant="ghost" size="sm" className="-ml-2 h-8" aria-expanded={moreOpen}>
              More
              <ChevronDown className={cn('h-3.5 w-3.5 transition-transform duration-150', moreOpen && 'rotate-180')} />
            </Button>
          </CollapsibleTrigger>
          <CollapsibleContent className="pt-2">
            {isVideo ? (
              <div>
                <FieldLabel>Video quality</FieldLabel>
                <ChoiceChips<VideoResolution>
                  label="Video quality"
                  value={resolution}
                  onChange={(v) => update({ resolution: v })}
                  options={resolutions.map((r) => ({
                    value: r,
                    label: <span className="font-mono">{r}</span>,
                    title: perSecond[r] !== undefined ? `${usdText(perSecond[r] as number)} a second` : undefined,
                  }))}
                />
              </div>
            ) : (
              <div>
                <FieldLabel>Image quality</FieldLabel>
                <ChoiceChips<ImageQuality>
                  label="Image quality"
                  value={quality}
                  onChange={(v) => update({ quality: v })}
                  options={(['fast', 'detailed'] as ImageQuality[]).map((q) => ({ value: q, label: QUALITY_LABEL[q] }))}
                />
                <p className="mt-1 text-xs text-muted-foreground">Detailed takes longer and holds fine detail better.</p>
              </div>
            )}
          </CollapsibleContent>
        </Collapsible>

        <div className="space-y-2">
          <Button type="button" className="w-full" onClick={() => void generate()} disabled={!canGenerate}>
            {(submitting || quote.pricing) && <Loader2 className="h-4 w-4 animate-spin" />}
            {submitting ? 'Starting' : quote.pricing ? 'Pricing' : price ? `Generate, ${price}` : 'Generate'}
          </Button>
          <ActionError error={submitError ?? quote.error} />
          {!submitError && !quote.error && (
            <p className="text-center text-[11px] text-muted-foreground">Ctrl+Enter to generate</p>
          )}
        </div>
      </section>

      <section aria-label="Your images and videos" className="min-w-0 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-medium">Your images and videos</h2>
          {pendingIds.length > 0 && (
            <span className="text-xs text-muted-foreground" aria-live="polite">
              {pendingIds.length} in progress
            </span>
          )}
        </div>
        {feedError && (
          <div className="flex flex-wrap items-center gap-3">
            <ActionError error={feedError} />
            <Button type="button" variant="outline" size="sm" onClick={() => void loadFeed()}>
              Try again
            </Button>
          </div>
        )}
        {!feedLoaded ? (
          <FeedSkeleton />
        ) : jobs.length === 0 ? (
          <div className="flex min-h-60 items-center justify-center rounded-xl border border-dashed border-border p-6 text-center">
            <p className="max-w-sm text-pretty text-sm text-muted-foreground">
              What you make shows up here, newest first. Tag your cast, describe the shot and press Generate.
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 items-start gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {jobs.map((job) => (
              <JobCard key={job.id} job={job} onDelete={removeJob} />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
