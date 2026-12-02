import { useState } from 'react';
import { Loader2, MoreHorizontal, Plus } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { cn } from '@/lib/utils';
import { friendlyError } from '@/utils/errors';
import { charactersApi, elementOf, type Character, type Look } from '@/api/characters';
import { lookKindLabel, toActionError, type ActionErrorInfo } from './lib';
import { ActionError } from './shared';

// What a failed look's tile says: the job's own reason when it has one.
function failedText(look: Look): { short: string; full: string } {
  const reason = friendlyError(look.error, '');
  if (reason) return { short: reason, full: reason };
  return { short: 'This look did not work.', full: 'This look did not work.' };
}

function RenameDialog({
  look,
  onOpenChange,
  onRename,
}: {
  look: Look | null;
  onOpenChange: (open: boolean) => void;
  onRename: (look: Look, name: string) => Promise<void>;
}) {
  return (
    <Dialog open={!!look} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-sm">
        {look && <RenameBody look={look} onCancel={() => onOpenChange(false)} onRename={onRename} />}
      </DialogContent>
    </Dialog>
  );
}

function RenameBody({ look, onCancel, onRename }: { look: Look; onCancel: () => void; onRename: (look: Look, name: string) => Promise<void> }) {
  const [name, setName] = useState(look.name);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<ActionErrorInfo | null>(null);
  const trimmed = name.trim();
  const save = async () => {
    if (!trimmed || saving) return;
    setSaving(true);
    setError(null);
    try {
      await onRename(look, trimmed);
    } catch (err) {
      setError(toActionError(err, 'The look could not be renamed. Please try again.'));
      setSaving(false);
    }
  };
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
      className="space-y-4"
    >
      <DialogHeader>
        <DialogTitle>Rename look</DialogTitle>
        <DialogDescription>The name shows in the look list of the Create tab.</DialogDescription>
      </DialogHeader>
      <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} aria-label="Look name" autoFocus />
      <ActionError error={error} />
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onCancel} disabled={saving}>
          Cancel
        </Button>
        <Button type="submit" disabled={!trimmed || saving || trimmed === look.name}>
          {saving && <Loader2 className="h-4 w-4 animate-spin" />}
          Save
        </Button>
      </DialogFooter>
    </form>
  );
}

/**
 * The character's looks: one tile each (name, kind, the default marked), a
 * small menu (set as default, rename, delete), a placeholder while a look is
 * being made, and the "New look" tile. A location's or prop's outfit looks
 * are its variants.
 */
export function LooksStrip({
  character,
  selectedId,
  onSelect,
  onChanged,
  onNewLook,
  newLookDisabledReason,
}: {
  character: Character;
  selectedId: number | null;
  onSelect: (look: Look) => void;
  onChanged: (c: Character) => void;
  onNewLook: () => void;
  // Why a new look cannot be made now, or null.
  newLookDisabledReason: string | null;
}) {
  const [renaming, setRenaming] = useState<Look | null>(null);
  const [deleting, setDeleting] = useState<Look | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState<ActionErrorInfo | null>(null);
  const looks = character.looks ?? [];
  const element = elementOf(character);

  const setDefault = async (look: Look) => {
    setBusyId(look.id);
    setError(null);
    try {
      onChanged(await charactersApi.updateLook(character.id, look.id, { primary: true }));
    } catch (err) {
      setError(toActionError(err, 'The default look could not be changed. Please try again.'));
    } finally {
      setBusyId(null);
    }
  };

  const rename = async (look: Look, name: string) => {
    onChanged(await charactersApi.updateLook(character.id, look.id, { name }));
    setRenaming(null);
  };

  const remove = async () => {
    if (!deleting) return;
    setError(null);
    try {
      onChanged(await charactersApi.deleteLook(character.id, deleting.id));
    } catch (err) {
      setError(toActionError(err, 'The look could not be deleted. Please try again.'));
    }
  };

  return (
    <section aria-labelledby="looks-title" className="space-y-3">
      <div className="flex items-baseline justify-between gap-2">
        <h2 id="looks-title" className="text-base font-semibold tracking-tight">
          Looks
        </h2>
        <span className="text-xs text-muted-foreground">The default look is used when a prompt does not pick one.</span>
      </div>

      <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
        {looks.map((look) => {
          const ready = look.status === 'ready';
          const pending = look.status === 'pending';
          const primary = look.is_primary || look.id === character.primary_look_id;
          const selected = ready && look.id === selectedId;
          const failure = !ready && !pending ? failedText(look) : null;
          return (
            <li key={look.id} className="min-w-0">
              <div
                className={cn(
                  'overflow-hidden rounded-xl border bg-card transition-colors duration-150',
                  selected ? 'border-primary/60' : 'border-border',
                  pending && 'beam-border',
                )}
              >
                <button
                  type="button"
                  onClick={() => ready && onSelect(look)}
                  disabled={!ready}
                  aria-pressed={selected}
                  aria-label={ready ? `Show ${look.name}` : `${look.name}, ${pending ? 'being made' : 'failed'}`}
                  className="relative block aspect-video w-full bg-secondary/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring disabled:cursor-default"
                >
                  {ready && look.url ? (
                    <img src={look.url} alt="" loading="lazy" className="absolute inset-0 h-full w-full object-cover" />
                  ) : pending ? (
                    <span className="shimmer absolute inset-0 flex items-center justify-center text-xs text-foreground">
                      Making this look
                    </span>
                  ) : (
                    <span
                      title={failure?.full}
                      className="absolute inset-0 flex items-center justify-center p-2 text-center text-xs text-destructive"
                    >
                      <span className="line-clamp-4">{failure?.short}</span>
                    </span>
                  )}
                </button>
                <div className="flex items-center gap-1 py-1.5 pl-2.5 pr-1">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium" title={look.change ?? undefined}>
                      {look.name}
                    </p>
                    <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      {lookKindLabel(look.kind, element)}
                      {primary && ready && <Badge variant="outline" className="px-1.5 py-0 text-[10px]">Default</Badge>}
                    </p>
                  </div>
                  {/* Not modal: Rename and Delete open a dialog right after the menu closes. */}
                  <DropdownMenu modal={false}>
                    <DropdownMenuTrigger asChild>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8 shrink-0"
                        aria-label={`Options for ${look.name}`}
                        disabled={busyId === look.id}
                      >
                        {busyId === look.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <MoreHorizontal className="h-4 w-4" />}
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem disabled={!ready || primary} onSelect={() => void setDefault(look)}>
                        Set as default
                      </DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => setRenaming(look)}>Rename</DropdownMenuItem>
                      <DropdownMenuSeparator />
                      <DropdownMenuItem
                        disabled={pending}
                        onSelect={() => setDeleting(look)}
                        className="text-destructive focus:text-destructive"
                      >
                        Delete
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>
              </div>
            </li>
          );
        })}

        <li className="min-w-0">
          <button
            type="button"
            onClick={onNewLook}
            disabled={!!newLookDisabledReason}
            className="flex aspect-video w-full flex-col items-center justify-center gap-1 rounded-xl border border-dashed border-border bg-secondary/20 p-3 text-center transition-colors duration-150 hover:border-foreground/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:border-border"
          >
            <Plus className="h-5 w-5 text-muted-foreground" aria-hidden="true" />
            <span className="text-sm font-medium">New look</span>
            <span className="text-xs text-muted-foreground">
              {newLookDisabledReason ?? (element === 'character' ? 'Another outfit or art style' : 'A variant or an art style')}
            </span>
          </button>
        </li>
      </ul>

      <ActionError error={error} />

      <RenameDialog look={renaming} onOpenChange={(open) => !open && setRenaming(null)} onRename={rename} />
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={deleting ? `Delete the look "${deleting.name}"?` : 'Delete the look?'}
        description="Its sheet is deleted. Images and videos already made with it stay in your gallery."
        confirmText="Delete"
        variant="destructive"
        onConfirm={remove}
      />
    </section>
  );
}
