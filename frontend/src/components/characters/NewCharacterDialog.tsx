import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ImagePlus, Loader2, X } from 'lucide-react';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Switch } from '@/components/ui/switch';
import { MediaDropzone } from '@/components/media/MediaDropzone';
import { getErrorMessage } from '@/utils/errors';
import { useCharactersStore } from '@/stores/charactersStore';
import {
  charactersApi,
  DESCRIPTION_MAX,
  handleFromName,
  HANDLE_RE,
  MAX_PHOTOS,
  CHARACTER_ELEMENTS,
  type Character,
  type CharacterElement,
  type ConsentRelationship,
  type Job,
  type SheetSource,
} from '@/api/characters';
import { elementLabel, elementWord, toActionError, type ActionErrorInfo } from './lib';
import { ActionError, ChoiceChips, FieldLabel, Segmented } from './shared';
import { ConsentBlock } from './ConsentBlock';
import { SheetMaker } from './SheetMaker';

interface Pending {
  file: File;
  preview: string;
}

const IMAGE_ACCEPT = 'image/png,image/jpeg,image/webp,image/avif';

// The words of step 1 that differ by element; a character's are as they always were.
const COPY: Record<
  CharacterElement,
  {
    intro: string;
    namePlaceholder: string;
    tagHelp: string;
    describeLabel: string;
    describePlaceholder: string;
    describeHelp: string;
    photosOption: string;
    photosTitle: string;
    photosHint: string;
  }
> = {
  character: {
    intro: 'Step 1 of 2. Who they are and how they look.',
    namePlaceholder: 'Zara Khan',
    tagHelp: 'Type this in a prompt to use them.',
    describeLabel: 'Describe them',
    describePlaceholder:
      'A woman in her late twenties with a short black bob, a small scar over her left eyebrow, a green bomber jacket and white sneakers',
    describeHelp: 'Age, face, hair, build and what they wear. Or type a short idea and press Write it for me.',
    photosOption: 'Photos',
    photosTitle: 'Photos of your character',
    photosHint: 'Clear photos of one person: the face from the front, and the whole body if you have it.',
  },
  location: {
    intro: 'Step 1 of 2. What the place is and how it looks.',
    namePlaceholder: 'Chikan workshop',
    tagHelp: 'Type this in a prompt to set a scene there.',
    describeLabel: 'Describe the place',
    describePlaceholder:
      'A cramped chikankari workshop in old Lucknow, wooden frames, morning light through carved jali windows',
    describeHelp: 'The kind of place, what fills it, its materials and its light. Or type a short idea and press Write it for me.',
    photosOption: 'Photos of the place',
    photosTitle: 'Photos of the place',
    photosHint: 'Clear photos of one place, from a few angles if you have them.',
  },
  prop: {
    intro: 'Step 1 of 2. What the object is and how it looks.',
    namePlaceholder: "Mother's watch",
    tagHelp: 'Type this in a prompt to put it in a scene.',
    describeLabel: 'Describe the object',
    describePlaceholder: "A vintage steel wristwatch with a cream dial, a late mother's gift",
    describeHelp: 'What it is, its size and shape, its materials, colours and marks. Or type a short idea and press Write it for me.',
    photosOption: 'Photos of the object',
    photosTitle: 'Photos of the object',
    photosHint: 'Clear photos of one object: the front, and the sides and back if you have them.',
  },
};

function NewCharacterBody({
  onClose,
  setLocked,
  initialElement,
}: {
  onClose: () => void;
  setLocked: (locked: boolean) => void;
  initialElement: CharacterElement;
}) {
  const navigate = useNavigate();
  const config = useCharactersStore((s) => s.config);
  const characters = useCharactersStore((s) => s.characters);
  const upsert = useCharactersStore((s) => s.upsert);

  const [element, setElement] = useState<CharacterElement>(initialElement);
  const isCharacter = element === 'character';
  const copy = COPY[element];
  const [step, setStep] = useState<'who' | 'sheet'>('who');
  const [name, setName] = useState('');
  const [handle, setHandle] = useState<string | null>(null);
  const [source, setSource] = useState<SheetSource>('description');
  const [description, setDescription] = useState('');
  const [photos, setPhotos] = useState<Pending[]>([]);
  const [realPerson, setRealPerson] = useState(false);
  const [attested, setAttested] = useState(false);
  const [relationship, setRelationship] = useState<ConsentRelationship>('self');
  const defaultStyle = config?.styles.some((s) => s.id === 'photoreal') ? 'photoreal' : config?.styles[0]?.id ?? 'photoreal';
  const [artStyle, setArtStyle] = useState<string | null>(null);
  const style = artStyle ?? defaultStyle;

  const [created, setCreated] = useState<Character | null>(null);
  const [uploaded, setUploaded] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<ActionErrorInfo | null>(null);
  const [writing, setWriting] = useState(false);
  const [writeError, setWriteError] = useState<string | null>(null);
  // From Write it for me: the server picks a fitting voice from it.
  const [voiceHint, setVoiceHint] = useState<string | null>(null);

  useEffect(() => {
    setLocked(!!busy);
    return () => setLocked(false);
  }, [busy, setLocked]);

  // Object URLs are revoked when a photo leaves the list and on close.
  const previews = useRef<Pending[]>([]);
  useEffect(() => {
    const kept = new Set(photos.map((p) => p.preview));
    previews.current.filter((p) => !kept.has(p.preview)).forEach((p) => URL.revokeObjectURL(p.preview));
    previews.current = photos;
  }, [photos]);
  useEffect(() => () => previews.current.forEach((p) => URL.revokeObjectURL(p.preview)), []);

  const trimmedName = name.trim();
  const handleValue = handle ?? (trimmedName ? handleFromName(trimmedName) : '');
  const handleTaken = !!handleValue && characters.some((c) => c.handle === handleValue && c.id !== created?.id);
  const handleProblem = !handleValue
    ? null
    : !HANDLE_RE.test(handleValue)
      ? 'Use 2 to 30 lowercase letters, numbers or underscores.'
      : handleTaken
        ? `You already have @${handleValue}. Pick another handle.`
        : null;
  // Locations and props are never real people: no consent, no voice.
  const isReal = isCharacter && source === 'photos' && realPerson;
  const consent = config?.consent;
  const locked = !!created;

  const canContinue =
    !busy &&
    !!trimmedName &&
    !!handleValue &&
    !handleProblem &&
    (source === 'description' ? description.trim().length >= 3 : photos.length > 0) &&
    (!isReal || (attested && !!consent?.version));

  const addFiles = (files: File[]) => {
    const room = Math.max(0, MAX_PHOTOS - photos.length);
    const next = files
      .filter((f) => f.type.startsWith('image/'))
      .slice(0, room)
      .map((file) => ({ file, preview: URL.createObjectURL(file) }));
    if (next.length > 0) setPhotos((p) => [...p, ...next]);
  };

  const writeForMe = async () => {
    const idea = description.trim() || trimmedName;
    if (!idea || writing) return;
    setWriting(true);
    setWriteError(null);
    try {
      const result = await charactersApi.write({
        idea,
        name: trimmedName || undefined,
        art_style: style,
        ...(isCharacter ? {} : { element }),
      });
      if (result.description) setDescription(result.description.slice(0, DESCRIPTION_MAX));
      if (result.voice_hint && isCharacter) setVoiceHint(result.voice_hint);
    } catch (err) {
      setWriteError(getErrorMessage(err, 'The description could not be written. Please try again.'));
    } finally {
      setWriting(false);
    }
  };

  const proceed = async () => {
    if (!canContinue) return;
    setError(null);
    let character = created;
    try {
      if (!character) {
        setBusy('Creating');
        character = await charactersApi.create(
          isCharacter
            ? {
                name: trimmedName,
                handle: handleValue,
                kind: isReal ? 'real_person' : 'fictional',
                art_style: style,
                description: source === 'description' ? description.trim() : undefined,
                consent: isReal && consent ? { accepted: true, text_version: consent.version, relationship } : null,
                ...(voiceHint && source === 'description' ? { voice_hint: voiceHint } : {}),
              }
            : {
                element,
                name: trimmedName,
                handle: handleValue,
                kind: 'fictional',
                art_style: style,
                description: source === 'description' ? description.trim() : undefined,
              },
        );
        setCreated(character);
        upsert(character);
      }
      if (source === 'photos') {
        for (let i = uploaded; i < photos.length; i++) {
          setBusy(`Uploading ${i + 1} of ${photos.length}`);
          character = await charactersApi.uploadPhoto(character.id, photos[i].file);
          setUploaded(i + 1);
        }
        setCreated(character);
        upsert(character);
      }
      setStep('sheet');
    } catch (err) {
      setError(
        toActionError(
          err,
          character
            ? 'A photo could not be uploaded. Please try again.'
            : `The ${elementWord(element)} could not be created. Please try again.`,
        ),
      );
    } finally {
      setBusy(null);
    }
  };

  const reload = async (id: number) => {
    try {
      const fresh = await charactersApi.get(id);
      setCreated(fresh);
      upsert(fresh);
      return fresh;
    } catch {
      return null;
    }
  };

  const adoptSheet = async (job: Job) => {
    if (!created) return;
    const lookId = job.look_id ?? job.result?.look_id ?? null;
    let character = (await reload(created.id)) ?? created;
    if (lookId && character.primary_look_id !== lookId) {
      character = await charactersApi.updateLook(created.id, lookId, { primary: true });
      upsert(character);
    }
    onClose();
    navigate(`/characters/${created.id}`);
  };

  if (step === 'sheet' && created) {
    return (
      <>
        <DialogHeader>
          <DialogTitle>{isCharacter ? 'Make the sheet' : `Make the ${elementWord(element)} sheet`}</DialogTitle>
          <DialogDescription>Step 2 of 2. The sheet keeps {created.name} the same in everything you make.</DialogDescription>
        </DialogHeader>
        <SheetMaker
          characterId={created.id}
          name={created.name}
          element={element}
          source={source}
          blockReason={created.can_generate === false ? created.block_reason : null}
          onUse={adoptSheet}
          onFinished={() => void reload(created.id)}
        />
      </>
    );
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle>New {elementWord(element)}</DialogTitle>
        <DialogDescription>{copy.intro}</DialogDescription>
      </DialogHeader>

      <div className="space-y-5">
        <Segmented<CharacterElement>
          label="What to make"
          value={element}
          onChange={(next) => {
            setElement(next);
            setError(null);
            setWriteError(null);
          }}
          disabled={locked || !!busy || writing}
          options={CHARACTER_ELEMENTS.map((el) => ({ value: el, label: elementLabel(config, el) }))}
          className="w-full"
        />

        <div>
          <FieldLabel htmlFor="nc-name">Name</FieldLabel>
          <Input
            id="nc-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={120}
            placeholder={copy.namePlaceholder}
            disabled={locked || !!busy}
            autoFocus
          />
          {trimmedName && (
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <label htmlFor="nc-handle" className="text-xs text-muted-foreground">
                Tag
              </label>
              <div className="flex h-8 items-center rounded-md border border-input bg-secondary/40 pl-2 focus-within:border-ring">
                <span className="font-mono text-xs text-muted-foreground">@</span>
                <input
                  id="nc-handle"
                  value={handleValue}
                  onChange={(e) => setHandle(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '').slice(0, 30))}
                  disabled={locked || !!busy}
                  aria-invalid={!!handleProblem}
                  aria-describedby="nc-handle-help"
                  className="h-full w-40 bg-transparent pr-2 font-mono text-xs text-foreground outline-none disabled:opacity-60"
                />
              </div>
              <span id="nc-handle-help" className={handleProblem ? 'text-xs text-destructive' : 'text-xs text-muted-foreground'}>
                {handleProblem ?? copy.tagHelp}
              </span>
            </div>
          )}
        </div>

        <div>
          <FieldLabel>Start from</FieldLabel>
          <Segmented<SheetSource>
            label="Start from"
            value={source}
            onChange={setSource}
            disabled={locked || !!busy}
            options={[
              { value: 'description', label: 'Describe' },
              { value: 'photos', label: copy.photosOption },
            ]}
          />
        </div>

        {source === 'description' ? (
          <div>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <label htmlFor="nc-desc" className="text-xs font-medium text-muted-foreground">
                {copy.describeLabel}
              </label>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7"
                onClick={writeForMe}
                disabled={writing || locked || !!busy || (!description.trim() && !trimmedName)}
              >
                {writing && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {writing ? 'Writing' : 'Write it for me'}
              </Button>
            </div>
            <Textarea
              id="nc-desc"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={5}
              maxLength={DESCRIPTION_MAX}
              disabled={locked || !!busy || writing}
              placeholder={copy.describePlaceholder}
            />
            {writeError ? (
              <p role="alert" className="mt-1 text-xs text-destructive">{writeError}</p>
            ) : (
              <p className="mt-1 text-xs text-muted-foreground">{copy.describeHelp}</p>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            <MediaDropzone
              kinds={['image']}
              accept={IMAGE_ACCEPT}
              multiple
              maxFiles={Math.max(1, MAX_PHOTOS - photos.length)}
              disabled={locked || !!busy || photos.length >= MAX_PHOTOS}
              icon={ImagePlus}
              label="Add 1 to 6 photos"
              hint={copy.photosHint}
              title={copy.photosTitle}
              onFiles={addFiles}
              className="min-h-[140px]"
            />
            {photos.length > 0 && (
              <ul className="flex flex-wrap gap-2" aria-label="Photos to upload">
                {photos.map((p, i) => (
                  <li key={p.preview} className="relative h-20 w-20 overflow-hidden rounded-lg border border-border bg-secondary/40">
                    <img src={p.preview} alt={p.file.name} className="h-full w-full object-cover object-top" />
                    {i < uploaded ? null : (
                      <Button
                        type="button"
                        size="icon"
                        variant="glass"
                        className="absolute right-1 top-1 h-6 w-6"
                        onClick={() => setPhotos((list) => list.filter((x) => x.preview !== p.preview))}
                        disabled={!!busy}
                        aria-label={`Remove ${p.file.name}`}
                      >
                        <X className="h-3 w-3" />
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {isCharacter && (
              <div className="rounded-lg border border-border bg-secondary/30 p-3">
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <label htmlFor="nc-real" className="text-sm font-medium">
                      Based on a real person
                    </label>
                    <p className="text-xs text-muted-foreground">Turn on when the photos show a real, identifiable person.</p>
                  </div>
                  <Switch
                    id="nc-real"
                    checked={realPerson}
                    onCheckedChange={(v) => {
                      setRealPerson(v);
                      if (!v) setAttested(false);
                    }}
                    disabled={locked || !!busy}
                  />
                </div>
                {realPerson && (
                  <div className="mt-3 border-t border-border pt-3">
                    <ConsentBlock
                      consent={consent}
                      attested={attested}
                      onAttested={setAttested}
                      relationship={relationship}
                      onRelationship={setRelationship}
                      disabled={locked || !!busy}
                    />
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        <div>
          <FieldLabel>Art style</FieldLabel>
          <ChoiceChips<string>
            label="Art style"
            value={style}
            onChange={setArtStyle}
            disabled={locked || !!busy}
            options={(config?.styles ?? []).map((s) => ({ value: s.id, label: s.label }))}
          />
        </div>

        <div className="space-y-2">
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <Button type="button" variant="outline" onClick={onClose} disabled={!!busy}>
              Cancel
            </Button>
            <Button type="button" onClick={proceed} disabled={!canContinue}>
              {busy && <Loader2 className="h-4 w-4 animate-spin" />}
              <span aria-live="polite">{busy ?? 'Continue'}</span>
            </Button>
          </div>
          <ActionError error={error} className="sm:text-right" />
        </div>
      </div>
    </>
  );
}

/**
 * "New": a character, location or prop (chosen at the top), who or what it
 * is (step 1), then its sheet (step 2). `initialElement` preselects the type.
 */
export function NewCharacterDialog({
  open,
  onOpenChange,
  initialElement = 'character',
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  initialElement?: CharacterElement;
}) {
  const [locked, setLocked] = useState(false);
  return (
    <Dialog open={open} onOpenChange={(o) => (o || !locked) && onOpenChange(o)}>
      <DialogContent className="max-h-[92vh] max-w-2xl overflow-y-auto">
        {/* The content unmounts when the dialog closes, so every opening starts fresh. */}
        <NewCharacterBody onClose={() => onOpenChange(false)} setLocked={setLocked} initialElement={initialElement} />
      </DialogContent>
    </Dialog>
  );
}
