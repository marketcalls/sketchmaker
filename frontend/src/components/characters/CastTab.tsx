import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Plus, UsersRound } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { useCharactersStore } from '@/stores/charactersStore';
import { CHARACTER_ELEMENTS, elementOf, type Character, type CharacterElement, type CharactersConfig } from '@/api/characters';
import { CharacterAvatar } from './CharacterAvatar';
import { NewCharacterDialog } from './NewCharacterDialog';
import { elementLabel, elementLabelOf, elementPlural, elementWord, styleLabel } from './lib';
import { ActionError, Segmented } from './shared';

type CastView = 'active' | 'archived';
type ElementFilter = 'all' | CharacterElement;

function tileNote(c: Character): string | null {
  if (c.is_archived) return 'Archived';
  if (c.looks?.some((l) => l.kind === 'base' && l.status === 'pending')) return 'Making the sheet';
  if (!c.sheet_url) return 'No sheet yet';
  return null;
}

function CastSkeleton() {
  return (
    <ul className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5" aria-label="Loading characters">
      {Array.from({ length: 8 }).map((_, i) => (
        <li key={i} className="rounded-xl border border-border bg-card p-2">
          <Skeleton className="aspect-square w-full rounded-lg" />
          <div className="space-y-1.5 px-1 pb-1 pt-2">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-3 w-1/2" />
          </div>
        </li>
      ))}
    </ul>
  );
}

function CharacterTile({ c, config }: { c: Character; config: CharactersConfig | null }) {
  const note = tileNote(c);
  return (
    <li>
      <Link
        to={`/characters/${c.id}`}
        className="block rounded-xl border border-border bg-card p-2 transition-colors duration-150 hover:border-foreground/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <CharacterAvatar character={c} size="fill" />
        <div className="min-w-0 px-1 pb-1 pt-2">
          <p className="truncate text-sm font-medium">{c.name}</p>
          {c.handle && <p className="truncate font-mono text-xs text-muted-foreground">@{c.handle}</p>}
          <p className="truncate text-xs text-muted-foreground">
            {[
              elementOf(c) === 'character' ? null : elementLabelOf(c, config),
              styleLabel(config, c.art_style, c.art_style_label),
              note,
            ]
              .filter(Boolean)
              .join(', ')}
          </p>
        </div>
      </Link>
    </li>
  );
}

/** Archived characters: open one to restore it (Details, Unarchive). */
function ArchivedList() {
  const config = useCharactersStore((s) => s.config);
  const archived = useCharactersStore((s) => s.archived);
  const loaded = useCharactersStore((s) => s.archivedLoaded);
  const error = useCharactersStore((s) => s.archivedError);
  const loadArchived = useCharactersStore((s) => s.loadArchived);

  if (!loaded && !error) return <CastSkeleton />;
  if (error && !loaded) {
    return (
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border p-4">
        <ActionError error={error} className="text-sm" />
        <Button type="button" variant="outline" size="sm" onClick={() => void loadArchived(true)}>
          Try again
        </Button>
      </div>
    );
  }
  if (archived.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border px-6 py-14 text-center">
        <h2 className="text-base font-semibold">Nothing archived</h2>
        <p className="mt-2 max-w-md text-pretty text-sm text-muted-foreground">
          Archiving hides a character, location or prop from the cast and from @ tags. It shows up here, ready to restore.
        </p>
      </div>
    );
  }
  return (
    <ul className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
      {archived.map((c) => (
        <CharacterTile key={c.id} c={c} config={config} />
      ))}
    </ul>
  );
}

/**
 * The library: one tile per character, location and prop, newest first, a
 * filter by element once there are locations or props, and "New".
 */
export function CastTab() {
  const config = useCharactersStore((s) => s.config);
  const characters = useCharactersStore((s) => s.characters);
  const loaded = useCharactersStore((s) => s.loaded);
  const error = useCharactersStore((s) => s.error);
  const loadCharacters = useCharactersStore((s) => s.loadCharacters);
  const archived = useCharactersStore((s) => s.archived);
  const archivedLoaded = useCharactersStore((s) => s.archivedLoaded);
  const loadArchived = useCharactersStore((s) => s.loadArchived);
  const [newOpen, setNewOpen] = useState(false);
  const [view, setView] = useState<CastView>('active');
  const [filter, setFilter] = useState<ElementFilter>('all');

  useEffect(() => {
    void loadCharacters(true);
    void loadArchived(true);
  }, [loadCharacters, loadArchived]);

  const active = characters.filter((c) => !c.is_archived);
  // The filter shows once something is archived (or while the archived view is open).
  const showFilter = view === 'archived' || (archivedLoaded && archived.length > 0);
  // The element filter shows once the library holds a location or a prop.
  const counts: Record<CharacterElement, number> = { character: 0, location: 0, prop: 0 };
  for (const c of active) counts[elementOf(c)] += 1;
  const showElements = view === 'active' && counts.location + counts.prop > 0;
  const current: ElementFilter = showElements ? filter : 'all';
  const shown = current === 'all' ? active : active.filter((c) => elementOf(c) === current);
  // "New" opens the dialog on the element being looked at.
  const newElement: CharacterElement = current === 'all' ? 'character' : current;
  const newLabel = current === 'all' ? 'New' : `New ${elementWord(current)}`;
  const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

  const onDialog = (open: boolean) => {
    setNewOpen(open);
    if (!open) void loadCharacters(true);
  };

  return (
    <section aria-label="Cast" className="space-y-5">
      <div className="flex min-h-10 flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          {showFilter && (
            <Segmented<CastView>
              label="Active or archived"
              value={view}
              onChange={setView}
              options={[
                { value: 'active', label: 'Active' },
                { value: 'archived', label: `Archived (${archived.length})` },
              ]}
            />
          )}
          {showElements && (
            <Segmented<ElementFilter>
              label="Which kind"
              value={current}
              onChange={setFilter}
              className="max-w-full overflow-x-auto"
              options={[
                { value: 'all', label: `All (${active.length})` },
                ...CHARACTER_ELEMENTS.map((el) => ({ value: el, label: `${elementPlural(config, el)} (${counts[el]})` })),
              ]}
            />
          )}
          <p className="text-sm text-muted-foreground">
            {view === 'archived'
              ? 'Open one and choose Unarchive in Details to bring it back.'
              : !loaded || shown.length === 0
                ? 'Your characters, locations and props, ready to tag in any prompt.'
                : current === 'character' || (current === 'all' && !showElements)
                  ? `${plural(shown.length, 'character')}. Open one to change their looks and voice.`
                  : current === 'all'
                    ? `${shown.length} in your cast. Open one to change its looks.`
                    : `${plural(shown.length, elementWord(current))}. Open one to change its variants and looks.`}
          </p>
        </div>
        <Button type="button" onClick={() => setNewOpen(true)}>
          <Plus className="h-4 w-4" />
          {newLabel}
        </Button>
      </div>

      {view === 'archived' ? (
        <ArchivedList />
      ) : !loaded && !error ? (
        <CastSkeleton />
      ) : error && !loaded ? (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border p-4">
          <ActionError error={error} className="text-sm" />
          <Button type="button" variant="outline" size="sm" onClick={() => void loadCharacters(true)}>
            Try again
          </Button>
        </div>
      ) : shown.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border px-6 py-14 text-center">
          <UsersRound className="mb-3 h-6 w-6 text-muted-foreground" aria-hidden="true" />
          <h2 className="text-base font-semibold">
            {current === 'all' ? 'Your cast is empty' : `No ${elementPlural(config, current).toLowerCase()} yet`}
          </h2>
          <p className="mt-2 max-w-md text-pretty text-sm text-muted-foreground">
            {current === 'all'
              ? 'Make a character, a location or a prop once, then tag it with @ in any image, video or story.'
              : `Make a ${elementLabel(config, current).toLowerCase()} once, then tag it with @ in any image, video or story.`}
          </p>
          <div className="mt-5">
            <Button type="button" onClick={() => setNewOpen(true)}>
              <Plus className="h-4 w-4" />
              {newLabel}
            </Button>
          </div>
        </div>
      ) : (
        <ul className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
          {shown.map((c) => (
            <CharacterTile key={c.id} c={c} config={config} />
          ))}
        </ul>
      )}

      <NewCharacterDialog open={newOpen} onOpenChange={onDialog} initialElement={newElement} />
    </section>
  );
}
