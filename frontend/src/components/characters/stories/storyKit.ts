import { useEffect, useState } from 'react';
import { charactersApi, DEFAULT_ELEMENTS, elementOf, type Character, type CharacterElement, type CharactersConfig } from '@/api/characters';
import { type Story } from '@/api/characterStories';
import { formatUsd } from '@/stores/pricingStore';

/* Helpers shared by the Stories tab and the story page (no components here). */

// Router state of /characters/stories/:id right after "Create and plan": the
// page sends the idea to the director as the first message.
export interface NewStoryState {
  firstMessage: string;
}

/* ------------------------------------------------------------------------ */
/* Estimates                                                                 */
/* ------------------------------------------------------------------------ */

/** "~$0.42": an estimate of what the provider bills. */
export function usdText(usd: number): string {
  return formatUsd(Number(usd) || 0);
}

let configPromise: Promise<CharactersConfig> | null = null;

/** GET /api/characters/config once per page load (cleared when it fails). */
export function loadCharactersConfig(): Promise<CharactersConfig> {
  if (!configPromise) {
    configPromise = charactersApi.config().catch((err: unknown) => {
      configPromise = null;
      throw err;
    });
  }
  return configPromise;
}

export function useCharactersConfig(): CharactersConfig | null {
  const [config, setConfig] = useState<CharactersConfig | null>(null);
  useEffect(() => {
    let live = true;
    loadCharactersConfig()
      .then((c) => {
        if (live) setConfig(c);
      })
      .catch(() => {
        // The page still works without it: the lists fall back to their defaults.
      });
    return () => {
      live = false;
    };
  }, []);
  return config;
}

/* ------------------------------------------------------------------------ */
/* Cast                                                                      */
/* ------------------------------------------------------------------------ */

// What the story screens need of a cast member (a character, location or prop).
export interface CastMember {
  id: number;
  name: string;
  handle: string | null;
  // Only characters speak lines.
  element: CharacterElement;
  elementLabel: string;
  sheetUrl: string | null;
  canGenerate: boolean;
  blockReason: string | null;
  // A voice is picked, so the character can speak a line.
  hasVoice: boolean;
  character: Character | null;
}

function labelFor(element: CharacterElement, label: string | null | undefined): string {
  return label || (DEFAULT_ELEMENTS.find((e) => e.id === element)?.label ?? 'Character');
}

export function castMember(c: Character): CastMember {
  const element = elementOf(c);
  return {
    id: c.id,
    name: c.name,
    handle: c.handle ?? null,
    element,
    elementLabel: labelFor(element, c.element_label),
    sheetUrl: c.sheet_url ?? null,
    canGenerate: c.can_generate !== false,
    blockReason: c.block_reason ?? null,
    hasVoice: !!c.voice?.voice_id,
    character: c,
  };
}

export function unknownMember(id: number): CastMember {
  return {
    id, name: 'Removed character', handle: null, element: 'character', elementLabel: 'Character', sheetUrl: null,
    canGenerate: false, blockReason: null, hasVoice: false, character: null,
  };
}

/** The story's cast by id, from the story view (Character views). */
export function castMapOf(story: Story | null): Map<number, CastMember> {
  const map = new Map<number, CastMember>();
  for (const c of story?.cast ?? []) {
    const element = elementOf(c);
    map.set(c.id, {
      id: c.id,
      name: c.name,
      handle: c.handle ?? null,
      element,
      elementLabel: labelFor(element, c.element_label),
      sheetUrl: c.sheet_url ?? null,
      canGenerate: c.can_generate !== false,
      blockReason: c.block_reason ?? null,
      // Without voice details (an older or partial view) nothing is claimed.
      hasVoice: c.voice === undefined ? true : !!c.voice?.voice_id,
      character: null,
    });
  }
  return map;
}

export function memberOf(map: Map<number, CastMember>, id: number): CastMember {
  return map.get(id) ?? unknownMember(id);
}

/* ------------------------------------------------------------------------ */
/* Time and labels                                                           */
/* ------------------------------------------------------------------------ */

/** Seconds since `startedAt` (epoch ms), ticking once a second; 0 when null. */
export function useElapsed(startedAt: number | null): number {
  // Set by the timers only (the first tick runs at once), never during render.
  const [now, setNow] = useState(0);
  useEffect(() => {
    if (startedAt === null) return;
    const tick = () => setNow(Date.now());
    const first = window.setTimeout(tick, 0);
    const timer = window.setInterval(tick, 1000);
    return () => {
      window.clearTimeout(first);
      window.clearInterval(timer);
    };
  }, [startedAt]);
  return startedAt === null ? 0 : Math.max(0, Math.floor((now - startedAt) / 1000));
}

/** "8 s", "1:05". */
export function formatElapsed(seconds: number): string {
  if (seconds < 60) return `${seconds} s`;
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

/** Whether a director turn, plan edit or produce holds the story right now. */
export function isStoryBusy(story: Story | null | undefined): boolean {
  return !!story?.busy;
}

// The server stores ready labels ("Added 6 shots", director.tool_labels),
// shown as they are; raw tool names, if any arrive, get the same wording.
const TOOL_LABELS: Record<string, [string, string] | null> = {
  add_shot: ['Added a shot', 'Added {n} shots'],
  update_shot: ['Edited a shot', 'Edited {n} shots'],
  delete_shot: ['Deleted a shot', 'Deleted {n} shots'],
  move_shot: ['Moved a shot', 'Moved {n} shots'],
  set_story: ['Updated the story', 'Updated the story'],
  set_narrator: ['Chose the narrator voice', 'Chose the narrator voice'],
  get_cast: null,
  get_plan: null,
};

/** What the director did in one reply, in order, without repeats. */
export function toolLabels(tools: readonly string[] | null | undefined): string[] {
  const counts = new Map<string, number>();
  for (const t of tools ?? []) {
    if (typeof t !== 'string' || !t.trim()) continue;
    counts.set(t, (counts.get(t) ?? 0) + 1);
  }
  const out: string[] = [];
  for (const [tool, n] of counts) {
    if (tool in TOOL_LABELS) {
      const pair = TOOL_LABELS[tool];
      if (pair) out.push((n === 1 ? pair[0] : pair[1]).replace('{n}', String(n)));
    } else if (!/^[a-z]+(_[a-z]+)+$/.test(tool)) {
      out.push(tool);
    }
  }
  return out;
}

// Media slot sizes per story aspect (space reserved before the file loads).
export const ASPECT_FRAME: Record<string, string> = {
  '9:16': 'aspect-[9/16]',
  '16:9': 'aspect-video',
  '1:1': 'aspect-square',
};
