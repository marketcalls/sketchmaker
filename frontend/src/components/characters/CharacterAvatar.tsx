import { useState } from 'react';
import { cn } from '@/lib/utils';
import { elementOf } from '@/api/characters';

type AvatarSize = 'xs' | 'sm' | 'md' | 'lg' | 'xl' | 'fill' | number;

const SIZES: Record<Exclude<AvatarSize, 'fill' | number>, number> = { xs: 20, sm: 28, md: 40, lg: 56, xl: 80 };

interface AvatarCharacter {
  name: string;
  sheet_url?: string | null;
  // character | location | prop (missing: character).
  element?: string | null;
}

function initials(name: string): string {
  const parts = (name || '').trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return '?';
  return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase();
}

/**
 * The face of a character, cropped from its 16:9 three panel sheet: the right
 * panel is the face close-up, so the sheet is drawn three times the box width
 * (one panel fills the box) with object-cover object-right, a little above
 * centre. A location or a prop shows the left panel instead (the wide view of
 * the place, the front view of the object), centred. Without a sheet it shows
 * the initials. `size` is a pixel size, a named size, or "fill" for a square
 * that fills its container (cast tiles).
 */
export function CharacterAvatar({
  character,
  size = 'md',
  className,
}: {
  character: AvatarCharacter;
  size?: AvatarSize;
  className?: string;
}) {
  const [broken, setBroken] = useState<string | null>(null);
  const url = character.sheet_url && character.sheet_url !== broken ? character.sheet_url : null;
  const fill = size === 'fill';
  const px = typeof size === 'number' ? size : fill ? null : SIZES[size];
  const style = px ? { width: px, height: px } : undefined;
  const leftPanel = elementOf(character) !== 'character';

  return (
    <span
      className={cn(
        'relative inline-flex shrink-0 select-none items-center justify-center overflow-hidden border border-border bg-secondary',
        fill ? 'aspect-square w-full rounded-lg' : 'rounded-full',
        className,
      )}
      style={style}
      aria-hidden="true"
    >
      {url ? (
        <img
          src={url}
          alt=""
          loading="lazy"
          draggable={false}
          onError={() => setBroken(url)}
          className={cn(
            'absolute top-0 h-full w-[300%] max-w-none object-cover',
            leftPanel ? 'left-0 object-left' : 'right-0 object-[right_25%]',
          )}
        />
      ) : (
        <span
          className={cn('font-medium text-muted-foreground', fill ? 'text-2xl' : px && px < 32 ? 'text-[10px]' : 'text-xs')}
        >
          {initials(character.name)}
        </span>
      )}
    </span>
  );
}
