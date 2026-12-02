import { CharacterAvatar } from '@/components/characters/CharacterAvatar';
import { cn } from '@/lib/utils';
import type { CastMember } from './storyKit';

/**
 * A cast member's face (CharacterAvatar: the close-up panel of the sheet; the
 * left panel for a location or prop), with the name, @handle and, for a
 * location or prop, its label as the accessible name and tooltip.
 */
export function CastAvatar({
  member, size = 'sm', className,
}: {
  member: CastMember;
  size?: 'xs' | 'sm' | 'md';
  className?: string;
}) {
  const base = member.handle ? `${member.name} (@${member.handle})` : member.name;
  const name = member.element === 'character' ? base : `${base}, ${member.elementLabel}`;
  return (
    <span role="img" aria-label={name} title={name} className={cn('inline-flex shrink-0 rounded-full', className)}>
      <CharacterAvatar character={{ name: member.name, sheet_url: member.sheetUrl, element: member.element }} size={size} />
    </span>
  );
}
