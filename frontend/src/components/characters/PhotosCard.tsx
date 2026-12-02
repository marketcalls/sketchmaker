import { useState } from 'react';
import { ImagePlus, Loader2, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { MediaDropzone } from '@/components/media/MediaDropzone';
import { charactersApi, elementOf, MAX_PHOTOS, type Character } from '@/api/characters';
import { toActionError, type ActionErrorInfo } from './lib';
import { ActionError } from './shared';

const IMAGE_ACCEPT = 'image/png,image/jpeg,image/webp,image/avif';

function characterPhotos(c: Character) {
  return (c.media ?? []).filter((m) => m.kind === 'image' && (m.role === 'reference' || m.role === 'frame'));
}

/**
 * The character's reference photos: add more through the media window, or
 * remove one. A sheet can be made from them again at any time (after a
 * consent is given again, or when the first sheet was not right).
 */
export function PhotosCard({ character, onSaved }: { character: Character; onSaved: (c: Character) => void }) {
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [error, setError] = useState<ActionErrorInfo | null>(null);

  const element = elementOf(character);
  const photos = characterPhotos(character);
  const room = Math.max(0, MAX_PHOTOS - photos.length);
  const needsConsent = character.kind === 'real_person' && character.consent?.status !== 'valid';
  const busy = progress !== null || removing !== null;
  const blocked = needsConsent ? 'Confirm the likeness consent first.' : null;

  const upload = async (files: File[]) => {
    const chosen = files.filter((f) => f.type.startsWith('image/')).slice(0, room);
    if (chosen.length === 0 || busy) return;
    setError(null);
    setProgress({ done: 0, total: chosen.length });
    try {
      for (let i = 0; i < chosen.length; i++) {
        onSaved(await charactersApi.uploadPhoto(character.id, chosen[i]));
        setProgress({ done: i + 1, total: chosen.length });
      }
    } catch (err) {
      setError(toActionError(err, 'The photo could not be added. Please try again.'));
    } finally {
      setProgress(null);
    }
  };

  const remove = async (mediaId: string) => {
    if (busy) return;
    setError(null);
    setRemoving(mediaId);
    try {
      onSaved(await charactersApi.deletePhoto(character.id, mediaId));
    } catch (err) {
      setError(toActionError(err, 'The photo could not be removed. Please try again.'));
    } finally {
      setRemoving(null);
    }
  };

  return (
    <section aria-labelledby="photos-title" className="panel space-y-3 rounded-xl p-4">
      <div>
        <div className="flex items-baseline justify-between gap-2">
          <h2 id="photos-title" className="text-base font-semibold tracking-tight">
            Photos
          </h2>
          <span className="font-mono text-xs tabular text-muted-foreground">
            {photos.length} / {MAX_PHOTOS}
          </span>
        </div>
        <p className="mt-1 text-xs text-muted-foreground">
          {character.kind === 'real_person'
            ? 'Private, and used only to make the sheet. Clear photos of one person.'
            : element === 'location'
              ? 'A sheet can be made from these. Clear photos of one place.'
              : element === 'prop'
                ? 'A sheet can be made from these. Clear photos of one object.'
                : 'A sheet can be made from these. Clear photos of one character.'}
        </p>
      </div>

      {photos.length > 0 && (
        <ul className="grid grid-cols-3 gap-2" aria-label="Photos on file">
          {photos.map((p) => (
            <li key={p.id} className="relative aspect-square overflow-hidden rounded-lg border border-border bg-secondary/40">
              {p.url ? (
                <img src={p.url} alt="" loading="lazy" className="h-full w-full object-cover object-top" />
              ) : (
                <span className="flex h-full w-full items-center justify-center p-1 text-center text-[11px] text-muted-foreground">
                  Not shown
                </span>
              )}
              <Button
                type="button"
                size="icon"
                variant="glass"
                className="absolute right-1 top-1 h-6 w-6"
                onClick={() => void remove(p.id)}
                disabled={busy}
                aria-label="Remove this photo"
              >
                {removing === p.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <X className="h-3 w-3" />}
              </Button>
            </li>
          ))}
        </ul>
      )}

      {room > 0 && (
        <MediaDropzone
          kinds={['image']}
          accept={IMAGE_ACCEPT}
          multiple
          maxFiles={Math.max(1, room)}
          disabled={busy || !!blocked}
          icon={ImagePlus}
          label={progress ? `Adding ${progress.done + 1} of ${progress.total}` : photos.length ? 'Add photos' : 'Add 1 to 6 photos'}
          hint={
            blocked ??
            (element === 'location'
              ? 'A few angles of the place, in clear light.'
              : element === 'prop'
                ? 'The front of the object, and the sides and back if you have them.'
                : 'The face from the front, and the whole body if you have it.')
          }
          title={`Photos of ${character.name}`}
          onFiles={(files) => void upload(files)}
          className="min-h-[110px]"
        />
      )}
      <ActionError error={error} />
    </section>
  );
}
