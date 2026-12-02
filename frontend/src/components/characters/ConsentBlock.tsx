import { useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { charactersApi, type Character, type CharactersConfig, type ConsentRelationship } from '@/api/characters';
import { toActionError, type ActionErrorInfo } from './lib';
import { ActionError, Segmented } from './shared';

const RELATIONSHIP_LABEL: Record<ConsentRelationship, string> = {
  self: 'This is me',
  with_permission: 'Someone who gave me permission',
};

// The versioned likeness statement from /config, who the person is, and the
// tick. The server refuses any other text version.
export function ConsentBlock({
  consent,
  attested,
  onAttested,
  relationship,
  onRelationship,
  disabled,
}: {
  consent: CharactersConfig['consent'] | undefined;
  attested: boolean;
  onAttested: (v: boolean) => void;
  relationship: ConsentRelationship;
  onRelationship: (v: ConsentRelationship) => void;
  disabled?: boolean;
}) {
  if (!consent?.text) {
    return <p className="text-xs text-muted-foreground">The consent statement could not be loaded. Please refresh the page.</p>;
  }
  return (
    <div className="space-y-3">
      <p className="text-xs font-medium text-muted-foreground">Likeness consent, version {consent.version}</p>
      <p className="max-h-40 overflow-y-auto whitespace-pre-line rounded-md bg-background/60 p-3 text-xs leading-relaxed text-muted-foreground">
        {consent.text}
      </p>
      <Segmented<ConsentRelationship>
        label="Who is this person"
        value={relationship}
        onChange={onRelationship}
        disabled={disabled}
        options={consent.relationships.map((r) => ({ value: r, label: RELATIONSHIP_LABEL[r] ?? r }))}
        className="w-full"
      />
      <label className="flex cursor-pointer items-start gap-2 text-sm">
        <input
          type="checkbox"
          className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--color-primary)]"
          checked={attested}
          disabled={disabled}
          onChange={(e) => onAttested(e.target.checked)}
        />
        <span>I attest to the statement above.</span>
      </label>
    </div>
  );
}

/**
 * A real person whose consent is missing, outdated (the statement changed)
 * or withdrawn: the statement again and "Give consent". Renders nothing for
 * anyone else.
 */
export function ConsentCard({
  character,
  consent,
  onSaved,
}: {
  character: Character;
  consent: CharactersConfig['consent'] | undefined;
  onSaved: (c: Character) => void;
}) {
  const [attested, setAttested] = useState(false);
  const [relationship, setRelationship] = useState<ConsentRelationship>(character.consent?.relationship ?? 'self');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<ActionErrorInfo | null>(null);

  const status = character.consent?.status;
  if (character.kind !== 'real_person' || (status !== 'missing' && status !== 'outdated' && status !== 'revoked')) {
    return null;
  }

  const give = async () => {
    if (!attested || !consent?.version || saving) return;
    setSaving(true);
    setError(null);
    try {
      onSaved(await charactersApi.consent(character.id, { accepted: true, text_version: consent.version, relationship }));
    } catch (err) {
      setError(toActionError(err, 'Consent could not be saved. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="panel space-y-3 rounded-xl p-4" aria-labelledby="consent-title">
      <h2 id="consent-title" className="text-base font-semibold tracking-tight">
        Likeness consent
      </h2>
      <p className="text-sm text-muted-foreground">
        {status === 'outdated'
          ? 'The consent statement has changed. Attest to the new version to keep using this character.'
          : `${character.name} is a real person. Attest to the statement to make sheets, images and videos of them.`}
      </p>
      <ConsentBlock
        consent={consent}
        attested={attested}
        onAttested={setAttested}
        relationship={relationship}
        onRelationship={setRelationship}
        disabled={saving}
      />
      <Button type="button" variant="outline" onClick={() => void give()} disabled={!attested || !consent?.version || saving}>
        {saving && <Loader2 className="h-4 w-4 animate-spin" />}
        Give consent
      </Button>
      <ActionError error={error} />
    </section>
  );
}
