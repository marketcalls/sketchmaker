// Characters API (/api/characters). The contract is docs/CHARACTERS.md
// ("API"); responses are built by backend app/services/characters/views.py
// (Character, Look) and jobs.job_view (Job).
//
// Types keep the wire's snake_case names, as api/faceless.ts does: a
// Character is the Faceless character view plus the Characters fields, and a
// backend change shows up here as a type error instead of a silent undefined.
import axios from 'axios';
import apiClient from './client';
import type { ConsentIn, ConsentRelationship, FacelessCharacter } from './faceless';

export type { ConsentIn, ConsentRelationship } from './faceless';

const BASE = '/characters';

// ---------------------------------------------------------------------------
// Enums and limits (backend app/services/characters/catalog.py; /config wins)
// ---------------------------------------------------------------------------

export type CharacterAspect = '9:16' | '16:9' | '1:1';
export type SceneMode = 'image' | 'video';
export type ImageQuality = 'fast' | 'detailed';
export type VideoResolution = '480p' | '768p' | '1080p';
export type SheetSource = 'description' | 'photos';
export type LookKind = 'base' | 'outfit' | 'style';
export type NewLookKind = 'outfit' | 'style';
export type LookStatus = 'pending' | 'ready' | 'failed';
export type JobKind = 'sheet' | 'look' | 'image' | 'video' | 'stitch' | 'music';
export type JobStatus = 'queued' | 'submitted' | 'finishing' | 'done' | 'failed' | 'cancelled';
export type VoiceProviderId = 'elevenlabs' | 'sarvam';
// What a library row is: the same rows and endpoints, told apart by `element`.
export type CharacterElement = 'character' | 'location' | 'prop';

export const CHARACTER_ASPECTS: CharacterAspect[] = ['9:16', '16:9', '1:1'];
export const VIDEO_DURATIONS = [5, 10, 15];
export const VIDEO_RESOLUTIONS: VideoResolution[] = ['480p', '768p', '1080p'];
export const DEFAULT_VIDEO_RESOLUTION: VideoResolution = '480p';
export const DEFAULT_VIDEO_DURATION = 5;
export const DEFAULT_ASPECT: CharacterAspect = '9:16';
export const SHEET_ASPECT = '16:9';
export const MAX_PHOTOS = 6;
export const PROMPT_MAX = 2000;
export const LINE_MAX = 300;
export const DESCRIPTION_MAX = 4000;
// Spoken words a clip holds per second (catalog.WORDS_PER_SECOND).
export const WORDS_PER_SECOND = 2.5;

// catalog.ELEMENTS (the config's elements win).
export const CHARACTER_ELEMENTS: CharacterElement[] = ['character', 'location', 'prop'];
export const DEFAULT_ELEMENTS: ElementOption[] = [
  { id: 'character', label: 'Character', plural: 'Characters' },
  { id: 'location', label: 'Location', plural: 'Locations' },
  { id: 'prop', label: 'Prop', plural: 'Props' },
];
// Tags per scene by element (catalog.MAX_IMAGE_* and MAX_VIDEO_*).
export const MAX_IMAGE_LOCATIONS = 1;
export const MAX_IMAGE_PROPS = 3;
export const MAX_VIDEO_LOCATIONS = 1;
export const MAX_VIDEO_PROPS = 2;

// catalog.HANDLE_RE and MENTION_RE.
export const HANDLE_RE = /^[a-z0-9_]{2,30}$/;
const MENTION_SOURCE = '(?<![\\w@])@([A-Za-z0-9_]{2,30})';

// ---------------------------------------------------------------------------
// Config
// ---------------------------------------------------------------------------

export interface ArtStyle {
  id: string;
  label: string;
  prompt?: string;
}

// One tap outfit: the label shown on the chip and the wardrobe it writes.
// Variant presets of locations and props have the same shape.
export interface OutfitPreset {
  label: string;
  change: string;
}

export interface ElementOption {
  id: CharacterElement;
  label: string;
  plural: string;
}

export type VariantElement = Exclude<CharacterElement, 'character'>;

export interface VoiceLanguageOption {
  id: string;
  code: string;
  label: string;
}

export interface VoiceChoice {
  id: string;
  label: string;
  // Sarvam voices belong to one language (VoiceLanguageOption.id).
  language: string | null;
  description: string | null;
  gender?: 'female' | 'male' | 'neutral' | null;
}

// One provider of assets.voice_catalog (ElevenLabs always, Sarvam once its key is saved).
export interface VoiceProviderOption {
  id: VoiceProviderId;
  label: string;
  model: string;
  description: string;
  price_key: string;
  max_characters: number;
  default_voice: string;
  default_language: string | null;
  languages: VoiceLanguageOption[];
  voices: VoiceChoice[];
}

export interface VoiceCatalog {
  providers: VoiceProviderOption[];
}

export interface CharactersConfig {
  elements: ElementOption[];
  styles: ArtStyle[];
  outfit_presets: OutfitPreset[];
  // One tap variants (the "outfit" look kind) of a location or a prop.
  variant_presets: Record<VariantElement, OutfitPreset[]>;
  style_presets: ArtStyle[];
  voices: VoiceCatalog;
  consent: { version: string; text: string; relationships: ConsentRelationship[] };
  prices: {
    sheet: number | null;
    sheet_photos: number | null;
    look: number | null;
    style_look: number | null;
    image_fast: number | null;
    image_detailed: number | null;
    video_per_second: Partial<Record<VideoResolution, number>>;
  };
  video: {
    durations: number[];
    min: number;
    max: number;
    resolutions: VideoResolution[];
    default_resolution: VideoResolution;
    default_duration: number;
    aspects: CharacterAspect[];
    // Tags in one video, per element (max_characters counts characters only).
    max_characters: number;
    max_locations: number;
    max_props: number;
  };
  image: { aspects: CharacterAspect[]; max_characters: number; max_locations: number; max_props: number };
  limits: {
    max_characters: number;
    max_looks: number;
    prompt_max: number;
    line_max: number;
    // A story's cast: characters, and locations and props together.
    max_story_cast: number;
    max_story_sets: number;
  };
}

// ---------------------------------------------------------------------------
// Characters and looks
// ---------------------------------------------------------------------------

export interface Look {
  id: number;
  name: string;
  kind: LookKind;
  change: string | null;
  status: LookStatus;
  // The file URL: /static for ordinary media, the owner-only media route for private storage.
  url: string | null;
  width: number | null;
  height: number | null;
  is_primary: boolean;
  job_id: number | null;
  // A failed look: what its job says.
  error?: string | null;
  created_at: string | null;
  updated_at?: string | null;
}

export interface CharacterVoice {
  provider: VoiceProviderId;
  voice_id: string | null;
  // Sarvam language id (VoiceLanguageOption.id); null for ElevenLabs.
  language: string | null;
  language_label?: string | null;
  label: string | null;
}

export interface Character extends FacelessCharacter {
  // Older rows may leave it out: read it through elementOf.
  element?: CharacterElement;
  element_label?: string;
  handle: string;
  art_style: string | null;
  art_style_label?: string;
  voice: CharacterVoice | null;
  primary_look_id: number | null;
  looks: Look[];
  // The sheet a tag without a chosen look uses (the primary look, else the first ready base look).
  sheet_url: string | null;
  sheet_look_id?: number | null;
  // The description the bible is written from.
  description?: string | null;
  // Reference photos on file.
  photo_count?: number;
}

export interface CharacterCreateBody {
  // character when left out. Locations and props are always fictional, with
  // no consent and no voice_hint.
  element?: CharacterElement;
  name: string;
  handle?: string;
  kind: 'fictional' | 'real_person';
  art_style: string;
  description?: string;
  consent?: ConsentIn | null;
  // The voice_hint of Write it for me: the server sets a fitting stock voice.
  voice_hint?: string;
}

export interface CharacterUpdateBody {
  name?: string;
  handle?: string;
  art_style?: string;
  description?: string;
  role?: string | null;
  personality?: string | null;
  is_archived?: boolean;
  primary_look_id?: number;
}

export interface WriteBody {
  idea: string;
  name?: string;
  art_style?: string;
  // character when left out; a location's description reads "Place: / Details: / Light:",
  // a prop's "Object: / Details: / Materials:", and neither gets a voice_hint.
  element?: CharacterElement;
}

export interface WriteResult {
  identity: string;
  markers: string[];
  wardrobe: string;
  description: string;
  voice_hint: string;
}

export interface VoiceBody {
  provider: VoiceProviderId;
  voice_id: string;
  language?: string | null;
}

export interface LookUpdateBody {
  name?: string;
  primary?: true;
}

// ---------------------------------------------------------------------------
// Quotes and jobs
// ---------------------------------------------------------------------------

export interface QuoteLine {
  label: string;
  key: string;
  unit: string;
  units: number;
  unit_usd: number;
  usd: number;
}

// Estimated provider cost in USD (backend services/pricing.py), never a charge.
export interface Quote {
  estimated_usd: number;
  breakdown: QuoteLine[];
  assumptions: string[];
  characters?: number[];
}

export interface SpokenLine {
  character_id: number;
  text: string;
}

// POST /quote (the same fields as a JobRequest of jobs.quote).
export interface QuoteBody {
  kind: 'sheet' | 'look' | 'image' | 'video';
  character_id?: number;
  source?: SheetSource;
  look_kind?: NewLookKind;
  change?: string;
  from_look_id?: number;
  prompt?: string;
  aspect?: CharacterAspect;
  duration?: number;
  resolution?: VideoResolution;
  quality?: ImageQuality;
  looks?: Record<string, number>;
  line?: SpokenLine;
}

export interface PaidBody {
  expected_usd: number;
  idempotency_key: string;
}

export interface SheetBody extends PaidBody {
  source: SheetSource;
}

export interface LookBody extends PaidBody {
  kind: NewLookKind;
  change: string;
  name?: string;
  from_look_id?: number;
}

export interface SceneBody extends PaidBody {
  mode: SceneMode;
  prompt: string;
  aspect: CharacterAspect;
  duration?: number;
  resolution?: VideoResolution;
  quality?: ImageQuality;
  looks?: Record<string, number>;
  line?: SpokenLine;
}

export interface JobResult {
  image_id?: number;
  video_id?: number;
  look_id?: number;
  // A story's music: the My Assets audio file it was saved as.
  asset_id?: number;
  url?: string;
  thumbnail_url?: string;
  width?: number;
  height?: number;
  duration?: number;
}

export interface Job {
  id: number;
  kind: JobKind;
  status: JobStatus;
  prompt: string | null;
  inputs: Record<string, unknown> | null;
  quote: Quote | null;
  // The estimate the job was started at, the spoken line's voice included.
  estimated_usd: number;
  result: JobResult | null;
  // Written for people; show through friendlyError.
  error: string | null;
  character_id: number | null;
  look_id: number | null;
  story_id: number | null;
  shot_id: string | null;
  created_at: string | null;
  completed_at: string | null;
}

export interface JobsParams {
  // "image,video" or ['image', 'video'].
  kinds?: string | JobKind[];
  // A story's id, or 'none' for the jobs that belong to no story (the Create feed).
  story_id?: number | 'none';
  limit?: number;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

const multipart = { headers: { 'Content-Type': 'multipart/form-data' } };

function fileForm(file: File): FormData {
  const fd = new FormData();
  fd.append('file', file);
  return fd;
}

// A fresh key per confirmed action: a retried request never starts the work twice.
export function newIdempotencyKey(prefix: string): string {
  const rand =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  return `${prefix}-${rand}`.slice(0, 80);
}

const FINISHED: JobStatus[] = ['done', 'failed', 'cancelled'];

export function isJobFinished(job: Pick<Job, 'status'>): boolean {
  return FINISHED.includes(job.status);
}

// The estimated cost of a job in USD (the spoken line's voice included).
export function jobUsd(job: Pick<Job, 'estimated_usd'>): number {
  const usd = Number(job.estimated_usd);
  return Number.isFinite(usd) ? usd : 0;
}

// The output's aspect ratio: sheets and looks are 16:9, scenes as requested.
export function jobAspect(job: Pick<Job, 'kind' | 'inputs'>): string {
  if (job.kind === 'sheet' || job.kind === 'look') return SHEET_ASPECT;
  const aspect = job.inputs?.aspect;
  return typeof aspect === 'string' && /^\d+:\d+$/.test(aspect) ? aspect : DEFAULT_ASPECT;
}

// The element of a library row; a missing or unknown value is a character.
export function elementOf(c: { element?: string | null } | null | undefined): CharacterElement {
  const value = c?.element;
  return value === 'location' || value === 'prop' ? value : 'character';
}

// A handle candidate from a display name ("Zara Khan" -> "zara_khan"), as catalog.handle_from_name.
export function handleFromName(name: string): string {
  const base = (name || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 30);
  if (!base) return 'character';
  return base.length >= 2 ? base : `${base}_1`;
}

// The @handles in a prompt, lowercased, unique, in order (prompts.find_handles).
export function findHandles(text: string): string[] {
  const seen: string[] = [];
  for (const match of (text || '').matchAll(new RegExp(MENTION_SOURCE, 'g'))) {
    const handle = match[1].toLowerCase();
    if (!seen.includes(handle)) seen.push(handle);
  }
  return seen;
}

// Seconds a spoken line needs at about 2.5 words a second.
export function lineSeconds(text: string): number {
  const words = (text || '').trim().split(/\s+/).filter(Boolean).length;
  return words === 0 ? 0 : Math.max(1, Math.ceil(words / WORDS_PER_SECOND));
}

// HTTP status and the API's machine readable code ({detail, code, ...}) of a failed request.
export function errorStatus(err: unknown): number | undefined {
  return axios.isAxiosError(err) ? err.response?.status : undefined;
}

export function errorCode(err: unknown): string | undefined {
  if (!axios.isAxiosError(err)) return undefined;
  const data = err.response?.data as { code?: unknown } | undefined;
  return typeof data?.code === 'string' ? data.code : undefined;
}

// The current quote a 409 price_changed reply carries, when it carries one.
export function errorQuote(err: unknown): Quote | null {
  if (!axios.isAxiosError(err)) return null;
  const data = err.response?.data as { quote?: unknown } | undefined;
  const quote = data?.quote as Quote | undefined;
  return quote && typeof quote.estimated_usd === 'number' ? quote : null;
}

type Raw = Record<string, unknown>;

const num = (v: unknown, fallback: number): number => (typeof v === 'number' && Number.isFinite(v) ? v : fallback);
const numOrNull = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const list = <T,>(v: unknown, fallback: T[]): T[] => (Array.isArray(v) && v.length > 0 ? (v as T[]) : fallback);

// Outfit presets arrive as sentences or as {label, change}; both become {label, change}.
function outfitPresets(v: unknown): OutfitPreset[] {
  if (!Array.isArray(v)) return [];
  return v
    .map((p): OutfitPreset | null => {
      if (typeof p === 'string') {
        const label = p.split(/[,.]/)[0].trim();
        return p.trim() ? { label: label.length > 28 ? `${label.slice(0, 26).trim()}...` : label, change: p.trim() } : null;
      }
      if (p && typeof p === 'object') {
        const o = p as Raw;
        const change = typeof o.change === 'string' ? o.change : typeof o.prompt === 'string' ? o.prompt : '';
        const label = typeof o.label === 'string' ? o.label : change;
        return change ? { label, change } : null;
      }
      return null;
    })
    .filter((p): p is OutfitPreset => !!p);
}

function elementOptions(v: unknown): ElementOption[] {
  if (!Array.isArray(v)) return DEFAULT_ELEMENTS;
  return DEFAULT_ELEMENTS.map((fallback) => {
    const raw = v.find((e) => e && typeof e === 'object' && (e as Raw).id === fallback.id) as Raw | undefined;
    return {
      id: fallback.id,
      label: typeof raw?.label === 'string' && raw.label ? raw.label : fallback.label,
      plural: typeof raw?.plural === 'string' && raw.plural ? raw.plural : fallback.plural,
    };
  });
}

// Fills what an older or partial /config leaves out, so pages never read undefined.
export function normalizeConfig(data: Raw): CharactersConfig {
  const prices = (data.prices ?? {}) as Raw;
  const video = (data.video ?? {}) as Raw;
  const image = (data.image ?? {}) as Raw;
  const limits = (data.limits ?? {}) as Raw;
  const consent = (data.consent ?? {}) as Raw;
  const voices = (data.voices ?? {}) as Raw;
  const styles = list<ArtStyle>(data.styles, [{ id: 'photoreal', label: 'Photoreal' }]);
  const stylePresets = Array.isArray(data.style_presets)
    ? (data.style_presets as unknown[])
        .map((s) => (typeof s === 'string' ? styles.find((x) => x.id === s) ?? null : (s as ArtStyle)))
        .filter((s): s is ArtStyle => !!s && typeof s.id === 'string')
    : styles;
  const variants = (data.variant_presets ?? {}) as Raw;
  return {
    elements: elementOptions(data.elements),
    styles,
    outfit_presets: outfitPresets(data.outfit_presets),
    variant_presets: { location: outfitPresets(variants.location), prop: outfitPresets(variants.prop) },
    style_presets: stylePresets.length > 0 ? stylePresets : styles,
    voices: { providers: list<VoiceProviderOption>(voices.providers, []) },
    consent: {
      version: typeof consent.version === 'string' ? consent.version : '',
      text: typeof consent.text === 'string' ? consent.text : '',
      relationships: list<ConsentRelationship>(consent.relationships, ['self', 'with_permission']),
    },
    prices: {
      sheet: numOrNull(prices.sheet),
      sheet_photos: numOrNull(prices.sheet_photos),
      look: numOrNull(prices.look),
      style_look: numOrNull(prices.style_look),
      image_fast: numOrNull(prices.image_fast),
      image_detailed: numOrNull(prices.image_detailed),
      video_per_second: (prices.video_per_second ?? {}) as Partial<Record<VideoResolution, number>>,
    },
    video: {
      durations: list<number>(video.durations, VIDEO_DURATIONS),
      min: num(video.min, 2),
      max: num(video.max, 15),
      resolutions: list<VideoResolution>(video.resolutions, VIDEO_RESOLUTIONS),
      default_resolution: (typeof video.default_resolution === 'string'
        ? video.default_resolution
        : DEFAULT_VIDEO_RESOLUTION) as VideoResolution,
      default_duration: num(video.default_duration, DEFAULT_VIDEO_DURATION),
      aspects: list<CharacterAspect>(video.aspects, CHARACTER_ASPECTS),
      max_characters: num(video.max_characters, 3),
      max_locations: num(video.max_locations, MAX_VIDEO_LOCATIONS),
      max_props: num(video.max_props, MAX_VIDEO_PROPS),
    },
    image: {
      aspects: list<CharacterAspect>(image.aspects, CHARACTER_ASPECTS),
      max_characters: num(image.max_characters, 4),
      max_locations: num(image.max_locations, MAX_IMAGE_LOCATIONS),
      max_props: num(image.max_props, MAX_IMAGE_PROPS),
    },
    limits: {
      max_characters: num(limits.max_characters, 60),
      max_looks: num(limits.max_looks, 24),
      prompt_max: num(limits.prompt_max, PROMPT_MAX),
      line_max: num(limits.line_max, LINE_MAX),
      max_story_cast: num(limits.max_story_cast, 6),
      max_story_sets: num(limits.max_story_sets, 6),
    },
  };
}

function jobsQuery(params?: JobsParams): Raw | undefined {
  if (!params) return undefined;
  const query: Raw = {};
  if (params.kinds) query.kinds = Array.isArray(params.kinds) ? params.kinds.join(',') : params.kinds;
  if (params.story_id !== undefined) query.story_id = params.story_id;
  if (params.limit !== undefined) query.limit = params.limit;
  return query;
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

export const charactersApi = {
  config: async (): Promise<CharactersConfig> => normalizeConfig((await apiClient.get(`${BASE}/config`)).data),

  // The user's characters (archived ones only when asked).
  list: async (includeArchived = false): Promise<Character[]> =>
    (await apiClient.get(BASE, { params: { include_archived: includeArchived } })).data.characters ?? [],
  get: async (id: number): Promise<Character> => (await apiClient.get(`${BASE}/${id}`)).data,
  // Free: the bible is written from the description.
  create: async (body: CharacterCreateBody): Promise<Character> => (await apiClient.post(BASE, body)).data,
  update: async (id: number, body: CharacterUpdateBody): Promise<Character> =>
    (await apiClient.put(`${BASE}/${id}`, body)).data,
  // 409 while a job for the character runs.
  remove: async (id: number): Promise<void> => {
    await apiClient.delete(`${BASE}/${id}`);
  },
  // "Write it for me": free, 30 an hour.
  write: async (body: WriteBody): Promise<WriteResult> =>
    (await apiClient.post(`${BASE}/write`, body, { timeout: 90000 })).data,
  consent: async (id: number, body: ConsentIn): Promise<Character> =>
    (await apiClient.post(`${BASE}/${id}/consent`, body)).data,
  // A real person's consent ends: their photos and finished sheets are deleted.
  revokeConsent: async (id: number): Promise<Character> =>
    (await apiClient.post(`${BASE}/${id}/consent/revoke`)).data,
  // One image, up to 25 MB, at most six per character.
  uploadPhoto: async (id: number, file: File): Promise<Character> =>
    (await apiClient.post(`${BASE}/${id}/photos`, fileForm(file), { ...multipart, timeout: 120000 })).data,
  // 409 while a sheet is being made from the photos.
  deletePhoto: async (id: number, mediaId: string): Promise<Character> =>
    (await apiClient.delete(`${BASE}/${id}/photos/${encodeURIComponent(mediaId)}`)).data,
  setVoice: async (id: number, body: VoiceBody): Promise<Character> =>
    (await apiClient.put(`${BASE}/${id}/voice`, body)).data,

  // Prices a request and validates it: a refused request answers 400 with the reason.
  quote: async (body: QuoteBody, signal?: AbortSignal): Promise<Quote> =>
    (await apiClient.post(`${BASE}/quote`, body, { signal })).data,
  makeSheet: async (id: number, body: SheetBody): Promise<Job> => (await apiClient.post(`${BASE}/${id}/sheet`, body)).data,
  makeLook: async (id: number, body: LookBody): Promise<Job> => (await apiClient.post(`${BASE}/${id}/looks`, body)).data,
  updateLook: async (id: number, lookId: number, body: LookUpdateBody): Promise<Character> =>
    (await apiClient.put(`${BASE}/${id}/looks/${lookId}`, body)).data,
  // The last ready base look cannot go.
  deleteLook: async (id: number, lookId: number): Promise<Character> =>
    (await apiClient.delete(`${BASE}/${id}/looks/${lookId}`)).data,

  createScene: async (body: SceneBody): Promise<Job> => (await apiClient.post(`${BASE}/create`, body)).data,
  jobs: async (params?: JobsParams): Promise<Job[]> =>
    (await apiClient.get(`${BASE}/jobs`, { params: jobsQuery(params) })).data.jobs ?? [],
  // Advances the job on the server when it is due.
  job: async (id: number): Promise<Job> => (await apiClient.get(`${BASE}/jobs/${id}`)).data,
  // Finished jobs only; gallery items stay.
  deleteJob: async (id: number): Promise<void> => {
    await apiClient.delete(`${BASE}/jobs/${id}`);
  },
};
