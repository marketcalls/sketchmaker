import { useState } from 'react';
import { ChevronDown, Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { cn } from '@/lib/utils';
import { charactersApi, DESCRIPTION_MAX, elementOf, type Character } from '@/api/characters';
import { characterDescription, elementWord, toActionError, type ActionErrorInfo } from './lib';
import { ActionError, FieldLabel } from './shared';

/**
 * Details, folded by default: the description the sheet and every prompt
 * are written from, role and personality (characters only), then Archive and
 * Delete (and, for a real person, Withdraw consent). Render it with
 * key={character.id}.
 */
export function DetailsCard({
  character,
  onSaved,
  onDeleted,
}: {
  character: Character;
  onSaved: (c: Character) => void;
  onDeleted: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [description, setDescription] = useState(characterDescription(character));
  const [role, setRole] = useState(character.role ?? '');
  const [personality, setPersonality] = useState(character.personality ?? '');
  const [saving, setSaving] = useState(false);
  const [savedNote, setSavedNote] = useState(false);
  const [archiving, setArchiving] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [revokeOpen, setRevokeOpen] = useState(false);
  const [error, setError] = useState<ActionErrorInfo | null>(null);
  const canRevoke = character.kind === 'real_person' && character.consent?.status !== 'revoked';
  // Role and personality describe people; a location or prop keeps only its description.
  const isCharacter = elementOf(character) === 'character';
  const word = elementWord(elementOf(character));

  const descriptionChanged = description.trim() !== characterDescription(character).trim();
  const dirty =
    descriptionChanged ||
    (isCharacter && (role.trim() !== (character.role ?? '') || personality.trim() !== (character.personality ?? '')));

  const save = async () => {
    if (!dirty || saving) return;
    setSaving(true);
    setError(null);
    setSavedNote(false);
    try {
      const c = await charactersApi.update(character.id, {
        ...(descriptionChanged ? { description: description.trim() } : {}),
        ...(isCharacter ? { role: role.trim() || null, personality: personality.trim() || null } : {}),
      });
      onSaved(c);
      setSavedNote(true);
    } catch (err) {
      setError(toActionError(err, 'The details could not be saved. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  const toggleArchive = async () => {
    setArchiving(true);
    setError(null);
    try {
      onSaved(await charactersApi.update(character.id, { is_archived: !character.is_archived }));
    } catch (err) {
      setError(toActionError(err, 'This could not be changed. Please try again.'));
    } finally {
      setArchiving(false);
    }
  };

  const revoke = async () => {
    setError(null);
    try {
      onSaved(await charactersApi.revokeConsent(character.id));
    } catch (err) {
      setError(toActionError(err, 'Consent could not be withdrawn. Please try again.'));
    }
  };

  const remove = async () => {
    setError(null);
    try {
      await charactersApi.remove(character.id);
      onDeleted();
    } catch (err) {
      setError(toActionError(err, `${character.name} could not be deleted. Please try again.`));
    }
  };

  return (
    <Collapsible open={open} onOpenChange={setOpen} className="panel rounded-xl">
      <CollapsibleTrigger asChild>
        <button
          type="button"
          className="flex w-full items-center justify-between gap-2 rounded-xl px-4 py-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <span className="text-base font-semibold tracking-tight">Details</span>
          <ChevronDown className={cn('h-4 w-4 text-muted-foreground transition-transform duration-150', open && 'rotate-180')} aria-hidden="true" />
        </button>
      </CollapsibleTrigger>
      <CollapsibleContent className="space-y-4 px-4 pb-4">
        <div>
          <FieldLabel htmlFor="cd-desc" hint={isCharacter ? 'new looks and prompts use it' : 'new variants and prompts use it'}>
            Description
          </FieldLabel>
          <Textarea
            id="cd-desc"
            rows={5}
            value={description}
            maxLength={DESCRIPTION_MAX}
            onChange={(e) => {
              setDescription(e.target.value);
              setSavedNote(false);
            }}
          />
        </div>
        {isCharacter && (
          <>
            <div>
              <FieldLabel htmlFor="cd-role" hint="optional">
                Role
              </FieldLabel>
              <Input
                id="cd-role"
                value={role}
                maxLength={120}
                placeholder="Lead, rival, narrator"
                onChange={(e) => {
                  setRole(e.target.value);
                  setSavedNote(false);
                }}
              />
            </div>
            <div>
              <FieldLabel htmlFor="cd-personality" hint="optional">
                Personality
              </FieldLabel>
              <Input
                id="cd-personality"
                value={personality}
                maxLength={2000}
                placeholder="Calm, dry humour, never gives up"
                onChange={(e) => {
                  setPersonality(e.target.value);
                  setSavedNote(false);
                }}
              />
            </div>
          </>
        )}
        <div className="flex items-center gap-3">
          <Button type="button" variant="outline" onClick={() => void save()} disabled={!dirty || saving}>
            {saving && <Loader2 className="h-4 w-4 animate-spin" />}
            {saving ? 'Saving' : 'Save'}
          </Button>
          {savedNote && !dirty && (
            <span className="text-xs text-muted-foreground" aria-live="polite">
              Saved
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 border-t border-border pt-4">
          <Button type="button" variant="ghost" size="sm" onClick={() => void toggleArchive()} disabled={archiving}>
            {archiving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {character.is_archived ? 'Unarchive' : 'Archive'}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="text-destructive hover:text-destructive"
            onClick={() => setDeleteOpen(true)}
          >
            Delete
          </Button>
          {canRevoke && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="text-destructive hover:text-destructive"
              onClick={() => setRevokeOpen(true)}
            >
              Withdraw consent
            </Button>
          )}
          <span className="text-xs text-muted-foreground">
            {isCharacter
              ? character.is_archived
                ? 'Archived characters are hidden from the cast.'
                : 'Archive hides them from the cast.'
              : character.is_archived
                ? `Archived ${word}s are hidden from the cast.`
                : 'Archive hides it from the cast.'}
          </span>
        </div>
        <ActionError error={error} />
      </CollapsibleContent>

      <ConfirmDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        title={`Delete ${character.name}?`}
        description={
          isCharacter
            ? `${character.name}, their looks, sheets and photos are deleted. Images and videos in your gallery stay.`
            : `${character.name}, its variants, looks, sheets and photos are deleted. Images and videos in your gallery stay.`
        }
        confirmText="Delete"
        variant="destructive"
        onConfirm={remove}
      />
      <ConfirmDialog
        open={revokeOpen}
        onOpenChange={setRevokeOpen}
        title={`Withdraw consent for ${character.name}?`}
        description={`The photos of ${character.name} and every finished sheet and look are deleted, and nothing new can be made of them until consent is given again. Images and videos in your gallery stay.`}
        confirmText="Withdraw consent"
        variant="destructive"
        onConfirm={revoke}
      />
    </Collapsible>
  );
}
