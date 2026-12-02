import { create } from 'zustand';
import {
  charactersApi,
  DEFAULT_ASPECT,
  DEFAULT_VIDEO_DURATION,
  DEFAULT_VIDEO_RESOLUTION,
  type Character,
  type CharacterAspect,
  type CharactersConfig,
  type ImageQuality,
  type SceneMode,
  type VideoResolution,
} from '@/api/characters';
import { getErrorMessage } from '@/utils/errors';

// What the Create tab composer holds, kept here so switching tabs or opening
// a character keeps the draft.
export interface CreateDraft {
  mode: SceneMode;
  prompt: string;
  aspect: CharacterAspect;
  duration: number;
  resolution: VideoResolution;
  quality: ImageQuality;
  // Chosen look per tagged character id (string keys, as the API takes them).
  looks: Record<string, number>;
  lineOn: boolean;
  lineSpeaker: number | null;
  lineText: string;
}

export const EMPTY_DRAFT: CreateDraft = {
  mode: 'image',
  prompt: '',
  aspect: DEFAULT_ASPECT,
  duration: DEFAULT_VIDEO_DURATION,
  resolution: DEFAULT_VIDEO_RESOLUTION,
  quality: 'fast',
  looks: {},
  lineOn: false,
  lineSpeaker: null,
  lineText: '',
};

interface CharactersState {
  config: CharactersConfig | null;
  configError: string | null;
  characters: Character[];
  // The list has loaded at least once.
  loaded: boolean;
  loading: boolean;
  error: string | null;
  // Archived characters (Cast, Archived), loaded on first use.
  archived: Character[];
  archivedLoaded: boolean;
  archivedError: string | null;
  draft: CreateDraft;

  loadConfig: (force?: boolean) => Promise<CharactersConfig | null>;
  loadCharacters: (force?: boolean) => Promise<void>;
  loadArchived: (force?: boolean) => Promise<void>;
  upsert: (c: Character) => void;
  removeLocal: (id: number) => void;
  setDraft: (patch: Partial<CreateDraft>) => void;
}

let configRequest: Promise<CharactersConfig | null> | null = null;
let listRequest: Promise<void> | null = null;
let archivedRequest: Promise<void> | null = null;

const without = (list: Character[], id: number) => list.filter((x) => x.id !== id);
const withOne = (list: Character[], c: Character) =>
  list.some((x) => x.id === c.id) ? list.map((x) => (x.id === c.id ? c : x)) : [c, ...list];

export const useCharactersStore = create<CharactersState>((set, get) => ({
  config: null,
  configError: null,
  characters: [],
  loaded: false,
  loading: false,
  error: null,
  archived: [],
  archivedLoaded: false,
  archivedError: null,
  draft: EMPTY_DRAFT,

  loadConfig: async (force = false) => {
    if (get().config && !force) return get().config;
    if (configRequest) return configRequest;
    configRequest = (async () => {
      try {
        const config = await charactersApi.config();
        set({ config, configError: null });
        return config;
      } catch (err) {
        set({ configError: getErrorMessage(err, 'The character settings could not be loaded. Please refresh the page.') });
        return null;
      } finally {
        configRequest = null;
      }
    })();
    return configRequest;
  },

  loadCharacters: async (force = false) => {
    if (get().loaded && !force) return;
    if (listRequest) return listRequest;
    set({ loading: true });
    listRequest = (async () => {
      try {
        const characters = await charactersApi.list(false);
        set({ characters, loaded: true, error: null });
      } catch (err) {
        set({ error: getErrorMessage(err, 'Your characters could not be loaded. Please try again.') });
      } finally {
        set({ loading: false });
        listRequest = null;
      }
    })();
    return listRequest;
  },

  loadArchived: async (force = false) => {
    if (get().archivedLoaded && !force) return;
    if (archivedRequest) return archivedRequest;
    archivedRequest = (async () => {
      try {
        const all = await charactersApi.list(true);
        set({ archived: all.filter((c) => c.is_archived), archivedLoaded: true, archivedError: null });
      } catch (err) {
        set({ archivedError: getErrorMessage(err, 'Your archived characters could not be loaded. Please try again.') });
      } finally {
        archivedRequest = null;
      }
    })();
    return archivedRequest;
  },

  // An archived character moves to the archived list, a restored one back to the cast.
  upsert: (c) =>
    set((s) =>
      c.is_archived
        ? { characters: without(s.characters, c.id), archived: withOne(s.archived, c) }
        : { characters: withOne(s.characters, c), archived: without(s.archived, c.id) },
    ),

  removeLocal: (id) => set((s) => ({ characters: without(s.characters, id), archived: without(s.archived, id) })),

  setDraft: (patch) => set((s) => ({ draft: { ...s.draft, ...patch } })),
}));
