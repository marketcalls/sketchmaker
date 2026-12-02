import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft } from 'lucide-react';
import { SEO } from '@/components/SEO';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Skeleton } from '@/components/ui/skeleton';
import { CopyButton } from '@/components/faceless/shared';
import { CharacterAvatar } from '@/components/characters/CharacterAvatar';
import { SheetMaker } from '@/components/characters/SheetMaker';
import { LooksStrip } from '@/components/characters/LooksStrip';
import { NewLookDialog } from '@/components/characters/NewLookDialog';
import { VoiceCard } from '@/components/characters/VoiceCard';
import { DetailsCard } from '@/components/characters/DetailsCard';
import { ConsentCard } from '@/components/characters/ConsentBlock';
import { PhotosCard } from '@/components/characters/PhotosCard';
import {
  elementLabelOf,
  elementWord,
  lookKindLabel,
  styleLabel,
  toActionError,
  useJobsPolling,
  type ActionErrorInfo,
} from '@/components/characters/lib';
import { ActionError } from '@/components/characters/shared';
import { useCharactersStore } from '@/stores/charactersStore';
import { charactersApi, elementOf, errorStatus, isJobFinished, type Character } from '@/api/characters';

function DetailSkeleton() {
  return (
    <div aria-label="Loading character" className="space-y-6">
      <div className="flex items-center gap-4">
        <Skeleton className="h-14 w-14 rounded-full" />
        <div className="space-y-2">
          <Skeleton className="h-7 w-48" />
          <Skeleton className="h-4 w-32" />
        </div>
      </div>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div className="space-y-6">
          <Skeleton className="aspect-video w-full rounded-xl" />
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="aspect-video w-full rounded-xl" />
            ))}
          </div>
        </div>
        <div className="space-y-4">
          <Skeleton className="h-72 w-full rounded-xl" />
          <Skeleton className="h-12 w-full rounded-xl" />
        </div>
      </div>
    </div>
  );
}

function CharacterDetail({ id }: { id: number }) {
  const navigate = useNavigate();
  const config = useCharactersStore((s) => s.config);
  const configError = useCharactersStore((s) => s.configError);
  const loadConfig = useCharactersStore((s) => s.loadConfig);
  const upsert = useCharactersStore((s) => s.upsert);
  const removeLocal = useCharactersStore((s) => s.removeLocal);
  const [character, setCharacter] = useState<Character | null>(
    () => useCharactersStore.getState().characters.find((c) => c.id === id) ?? null,
  );
  const [loadError, setLoadError] = useState<ActionErrorInfo | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [lookOpen, setLookOpen] = useState(false);

  const apply = useCallback(
    (c: Character) => {
      setCharacter(c);
      upsert(c);
    },
    [upsert],
  );

  const loaded = useCallback(
    (c: Character) => {
      apply(c);
      setLoadError(null);
    },
    [apply],
  );
  const failed = useCallback((err: unknown) => {
    if (errorStatus(err) === 404) setNotFound(true);
    else setLoadError(toActionError(err, 'This character could not be loaded. Please try again.'));
  }, []);

  const reload = useCallback(async () => {
    try {
      loaded(await charactersApi.get(id));
    } catch (err) {
      failed(err);
    }
  }, [loaded, failed, id]);

  useEffect(() => {
    void loadConfig();
  }, [loadConfig]);

  useEffect(() => {
    let live = true;
    charactersApi
      .get(id)
      .then((c) => live && loaded(c))
      .catch((err) => live && failed(err));
    return () => {
      live = false;
    };
  }, [id, loaded, failed]);

  const looks = useMemo(() => character?.looks ?? [], [character]);
  const ready = looks.filter((l) => l.status === 'ready');
  const primary =
    ready.find((l) => l.id === character?.primary_look_id) ??
    ready.find((l) => l.is_primary) ??
    ready.find((l) => l.kind === 'base') ??
    ready[0] ??
    null;
  const shown = ready.find((l) => l.id === selectedId) ?? primary;
  const pendingBase = looks.find((l) => l.kind === 'base' && l.status === 'pending') ?? null;

  // Looks being made are polled; the character reloads when one finishes.
  const pendingJobIds = useMemo(
    () => looks.filter((l) => l.status === 'pending' && l.job_id).map((l) => l.job_id as number),
    [looks],
  );
  useJobsPolling(
    pendingJobIds,
    (job) => {
      if (isJobFinished(job)) void reload();
    },
    4000,
  );

  if (notFound) {
    return (
      <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border px-6 py-14 text-center">
        <h1 className="text-base font-semibold">We could not find that character</h1>
        <p className="mt-2 text-sm text-muted-foreground">It may have been deleted.</p>
        <Button asChild variant="outline" className="mt-5">
          <Link to="/characters">Back to characters</Link>
        </Button>
      </div>
    );
  }

  if (!character) {
    return loadError ? (
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border p-4">
        <ActionError error={loadError} className="text-sm" />
        <Button type="button" variant="outline" size="sm" onClick={() => void reload()}>
          Try again
        </Button>
      </div>
    ) : (
      <DetailSkeleton />
    );
  }

  const element = elementOf(character);
  const isCharacter = element === 'character';
  const word = elementWord(element);
  const blockReason = character.can_generate === false ? character.block_reason ?? `This ${word} cannot be used right now.` : null;
  const hasPhotos =
    (character.photo_count ?? 0) > 0 ||
    (character.media ?? []).some((m) => m.kind === 'image' && (m.role === 'reference' || m.role === 'frame'));
  const maxLooks = config?.limits.max_looks ?? 24;
  const newLookDisabledReason = blockReason
    ? `Not available for this ${word}`
    : ready.length === 0
      ? 'Make the sheet first'
      : looks.length >= maxLooks
        ? `Up to ${maxLooks} looks`
        : null;

  return (
    <>
      <SEO title={character.name} url={`/characters/${character.id}`} noindex />

      <Link
        to="/characters"
        className="mb-4 inline-flex items-center gap-1.5 rounded-md text-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <ArrowLeft className="h-4 w-4" aria-hidden="true" />
        Characters
      </Link>

      <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div className="flex min-w-0 items-center gap-4">
          <CharacterAvatar character={character} size="lg" />
          <div className="min-w-0">
            <h1 className="truncate text-balance text-2xl font-semibold tracking-tight">{character.name}</h1>
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted-foreground">
              {character.handle && (
                <>
                  <span className="font-mono">@{character.handle}</span>
                  <CopyButton text={`@${character.handle}`} label="Copy" className="h-7 px-2" />
                </>
              )}
              {!isCharacter && <span>{elementLabelOf(character, config)}</span>}
              {character.art_style && <span>{styleLabel(config, character.art_style, character.art_style_label)}</span>}
              {character.is_archived && <Badge variant="outline">Archived</Badge>}
            </div>
          </div>
        </div>
        {/* Only once there is a sheet to create from; before that, Make sheet is the one primary action. */}
        {character.handle && character.sheet_url && (
          <Button asChild>
            <Link to={`/characters?tab=create&tag=${encodeURIComponent(character.handle)}`}>Create with @{character.handle}</Link>
          </Button>
        )}
      </header>

      {configError && !config && (
        <div role="alert" className="mb-6 flex flex-wrap items-center gap-3 rounded-lg border border-border p-3">
          <ActionError error={configError} className="text-sm" />
          <Button type="button" variant="outline" size="sm" onClick={() => void loadConfig(true)}>
            Try again
          </Button>
        </div>
      )}

      {blockReason && (
        <p role="alert" className="mb-6 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {blockReason}
        </p>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0 space-y-6">
          {shown ? (
            <figure className="space-y-2">
              <div className="relative aspect-video w-full overflow-hidden rounded-xl border border-border bg-secondary/20">
                {shown.url ? (
                  <img
                    src={shown.url}
                    alt={`${character.name}, ${shown.name}`}
                    className="absolute inset-0 h-full w-full object-contain"
                  />
                ) : (
                  <p className="absolute inset-0 flex items-center justify-center text-sm text-muted-foreground">
                    This sheet could not be shown. Please refresh the page.
                  </p>
                )}
              </div>
              <figcaption className="text-xs text-muted-foreground">
                {shown.name}, {lookKindLabel(shown.kind, element, 'Base look')}
                {shown.id === primary?.id ? ', the default look' : ''}
              </figcaption>
            </figure>
          ) : (
            <SheetMaker
              key={character.id}
              characterId={character.id}
              name={character.name}
              element={element}
              source={hasPhotos ? 'photos' : 'description'}
              blockReason={blockReason}
              resumeJobId={pendingBase?.job_id ?? null}
              onStarted={() => void reload()}
              onFinished={() => void reload()}
            />
          )}

          <LooksStrip
            character={character}
            selectedId={shown?.id ?? null}
            onSelect={(look) => setSelectedId(look.id)}
            onChanged={apply}
            onNewLook={() => setLookOpen(true)}
            newLookDisabledReason={newLookDisabledReason}
          />
        </div>

        <div className="min-w-0 space-y-4">
          {/* Locations and props have no likeness consent and no voice. */}
          {isCharacter && (
            <ConsentCard
              key={`consent-${character.id}-${character.consent?.status ?? ''}`}
              character={character}
              consent={config?.consent}
              onSaved={apply}
            />
          )}
          <PhotosCard key={`photos-${character.id}`} character={character} onSaved={apply} />
          {isCharacter && <VoiceCard key={`voice-${character.id}`} character={character} onSaved={apply} />}
          <DetailsCard
            key={`details-${character.id}`}
            character={character}
            onSaved={apply}
            onDeleted={() => {
              removeLocal(character.id);
              navigate('/characters', { replace: true });
            }}
          />
        </div>
      </div>

      <NewLookDialog
        open={lookOpen}
        onOpenChange={setLookOpen}
        character={character}
        onStarted={() => void reload()}
      />
    </>
  );
}

/** /characters/:id: one character's (or location's or prop's) sheet, looks, voice and details. */
export function CharacterDetailPage() {
  const { id } = useParams();
  const charId = Number(id);
  if (!Number.isInteger(charId) || charId <= 0) {
    return (
      <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border px-6 py-14 text-center">
        <h1 className="text-base font-semibold">We could not find that character</h1>
        <Button asChild variant="outline" className="mt-5">
          <Link to="/characters">Back to characters</Link>
        </Button>
      </div>
    );
  }
  return <CharacterDetail key={charId} id={charId} />;
}
