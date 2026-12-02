import { useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { useCharactersStore } from '@/stores/charactersStore';
import {
  charactersApi,
  elementOf,
  errorCode,
  errorQuote,
  type Character,
  type Job,
  type NewLookKind,
  type SheetSource,
} from '@/api/characters';
import {
  characterDescription,
  usdText,
  elementWord,
  toActionError,
  useIdempotencyKey,
  useLiveQuote,
  type ActionErrorInfo,
} from './lib';
import { ActionError, ChoiceChips, FieldLabel, Segmented } from './shared';
import { SheetMaker } from './SheetMaker';

const CHANGE_MAX = 600;

// What the dialog makes: a look from the sheet, or a new identity sheet.
type LookChoice = NewLookKind | 'sheet';

function hasPhotos(c: Character): boolean {
  return (
    (c.photo_count ?? 0) > 0 ||
    (c.media ?? []).some((m) => m.kind === 'image' && (m.role === 'reference' || m.role === 'frame'))
  );
}

/** A new identity sheet (base look), from the description or the photos. */
function NewSheetBody({ character, onStarted }: { character: Character; onStarted: (job: Job) => void }) {
  const photos = hasPhotos(character);
  const described = !!characterDescription(character).trim();
  const [source, setSource] = useState<SheetSource>(photos ? 'photos' : 'description');
  const element = elementOf(character);
  const blockReason =
    character.can_generate === false
      ? character.block_reason ?? `This ${elementWord(element)} cannot be used right now.`
      : null;
  return (
    <div className="space-y-3">
      {photos && described && (
        <Segmented<SheetSource>
          label="Make it from"
          value={source}
          onChange={setSource}
          options={[
            { value: 'photos', label: 'Photos' },
            { value: 'description', label: 'Description' },
          ]}
        />
      )}
      <SheetMaker
        key={source}
        characterId={character.id}
        name={character.name}
        element={element}
        source={source}
        blockReason={blockReason}
        onStarted={onStarted}
      />
      <p className="text-xs text-muted-foreground">
        The new sheet joins the looks. Set it as the default look once it is ready, then delete the old one if you like.
      </p>
    </div>
  );
}

function NewLookBody({ character, onStarted }: { character: Character; onStarted: (job: Job) => void }) {
  const config = useCharactersStore((s) => s.config);
  const [choice, setChoice] = useState<LookChoice>('outfit');
  const kind: NewLookKind = choice === 'style' ? 'style' : 'outfit';
  // For a location or prop the outfit kind is a variant (time, weather, state).
  const element = elementOf(character);
  const isCharacter = element === 'character';
  const [outfit, setOutfit] = useState('');
  const [preset, setPreset] = useState<string | null>(null);
  const styles = (config?.style_presets.length ? config.style_presets : config?.styles ?? []).filter(
    (s) => s.id !== character.art_style,
  );
  const [styleId, setStyleId] = useState<string | null>(null);
  const style = styleId ?? styles[0]?.id ?? null;
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<ActionErrorInfo | null>(null);
  const sending = useRef(false);

  const presets = (element === 'character' ? config?.outfit_presets : config?.variant_presets[element]) ?? [];
  const change = kind === 'outfit' ? outfit.trim() : style ?? '';
  const presetLabel = presets.find((p) => p.label === preset && p.change === outfit.trim())?.label;
  const name =
    kind === 'style'
      ? config?.styles.find((s) => s.id === style)?.label ?? undefined
      : presetLabel ?? undefined;

  const quote = useLiveQuote(
    choice !== 'sheet' && (change.length >= 3 || (kind === 'style' && !!style))
      ? { kind: 'look', character_id: character.id, look_kind: kind, change }
      : null,
    400,
  );
  const requestKey = useIdempotencyKey(`look-${character.id}`);
  const price = quote.quote ? usdText(quote.quote.estimated_usd) : null;
  const canMake = !!change && !submitting && !quote.error && !quote.pricing && !!quote.quote;

  const make = async () => {
    // Only the estimate on the button, for exactly this request, is ever sent.
    const shown = quote.quote;
    if (!canMake || !shown || sending.current) return;
    sending.current = true;
    setSubmitting(true);
    setError(null);
    const request = { kind, change, ...(name ? { name } : {}) };
    try {
      const job = await charactersApi.makeLook(character.id, {
        ...request,
        expected_usd: shown.estimated_usd,
        // Pressed again after a lost answer: the same key gets back the same job, started once.
        idempotency_key: requestKey.keyFor(JSON.stringify(request)),
      });
      requestKey.rotate();
      onStarted(job);
    } catch (err) {
      if (errorCode(err) === 'price_changed') {
        const fresh = errorQuote(err);
        if (fresh) quote.replace(fresh);
        else quote.refresh();
      }
      setError(toActionError(err, 'The look could not start. Please try again.'));
    } finally {
      sending.current = false;
      setSubmitting(false);
    }
  };

  return (
    <>
      <DialogHeader>
        <DialogTitle>{choice === 'sheet' ? (isCharacter ? 'New identity sheet' : 'New sheet') : 'New look'}</DialogTitle>
        <DialogDescription>
          {choice === 'sheet'
            ? isCharacter
              ? `Make ${character.name}'s three-view sheet again, for example when the face of the first one is not right.`
              : `Make ${character.name}'s three-view sheet again, for example when the first one is not right.`
            : element === 'location'
              ? `${character.name} stays the same place. Only the time of day, the weather, its state or the art style changes.`
              : element === 'prop'
                ? `${character.name} stays the same object. Only its state or the art style changes.`
                : `${character.name} keeps the same face and build. Only the outfit or the art style changes.`}
        </DialogDescription>
      </DialogHeader>

      <div className="space-y-5">
        <Segmented<LookChoice>
          label="What to make"
          value={choice}
          onChange={(v) => {
            setChoice(v);
            setError(null);
          }}
          options={[
            { value: 'outfit', label: isCharacter ? 'Outfit' : 'Variant' },
            { value: 'style', label: 'Art style' },
            { value: 'sheet', label: 'New sheet' },
          ]}
        />

        {choice === 'sheet' ? (
          <NewSheetBody character={character} onStarted={onStarted} />
        ) : kind === 'outfit' ? (
          <div className="space-y-3">
            {presets.length > 0 && (
              <ChoiceChips<string>
                label={isCharacter ? 'Outfit ideas' : 'Variant ideas'}
                value={presetLabel ?? null}
                onChange={(label) => {
                  const p = presets.find((x) => x.label === label);
                  if (!p) return;
                  setPreset(p.label);
                  setOutfit(p.change);
                }}
                options={presets.map((p) => ({ value: p.label, label: p.label, title: p.change }))}
              />
            )}
            <div>
              <FieldLabel htmlFor="nl-change">What changes?</FieldLabel>
              <Textarea
                id="nl-change"
                rows={3}
                value={outfit}
                maxLength={CHANGE_MAX}
                onChange={(e) => setOutfit(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                    e.preventDefault();
                    void make();
                  }
                }}
                placeholder={
                  element === 'location'
                    ? 'At night in the monsoon, wet stone and a lamp lit in every window'
                    : element === 'prop'
                      ? 'Worn and aged, the strap cracked and the glass scratched'
                      : 'A long camel wool coat over a cream sweater and brown boots'
                }
              />
            </div>
          </div>
        ) : (
          <div>
            <FieldLabel>Art style</FieldLabel>
            <ChoiceChips<string>
              label="Art style"
              value={style}
              onChange={setStyleId}
              options={styles.map((s) => ({ value: s.id, label: s.label }))}
            />
          </div>
        )}

        {choice !== 'sheet' && (
          <div className="space-y-2">
            <div className="flex justify-end">
              <Button type="button" onClick={() => void make()} disabled={!canMake}>
                {(submitting || quote.pricing) && <Loader2 className="h-4 w-4 animate-spin" />}
                {submitting
                  ? 'Starting'
                  : quote.pricing
                    ? 'Pricing'
                    : `${!isCharacter && kind === 'outfit' ? 'Make variant' : 'Make look'}${price ? `, ${price}` : ''}`}
              </Button>
            </div>
            <ActionError error={error ?? quote.error} className="text-right" />
          </div>
        )}
      </div>
    </>
  );
}

/**
 * A new outfit or art style for a character, made from their sheet, or a new
 * identity sheet. For a location or prop the outfit is a variant (the same
 * place at night, the same object worn), offered with the variant presets.
 */
export function NewLookDialog({
  open,
  onOpenChange,
  character,
  onStarted,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  character: Character;
  onStarted: (job: Job) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] max-w-xl overflow-y-auto">
        {/* The content unmounts when the dialog closes, so every opening starts fresh. */}
        <NewLookBody
          character={character}
          onStarted={(job) => {
            onStarted(job);
            onOpenChange(false);
          }}
        />
      </DialogContent>
    </Dialog>
  );
}
