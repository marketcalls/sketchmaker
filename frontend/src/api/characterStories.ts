import apiClient from './client';
import type { Job, Quote } from './characters';

/**
 * Character stories (/api/characters/stories). The contract is the "Stories"
 * part of docs/CHARACTERS.md; the views are backend
 * app/routers/character_stories.py _story_view and list_stories.
 *
 * The plan keeps the wire's snake_case names: it is sent back whole on every
 * manual edit (PUT /plan), so it must round-trip without a mapper silently
 * dropping a field the server added. Server owned shot fields (job_id, clip,
 * narration_audio, status, error) are sent back as they came; the server
 * ignores them and carries its own values over by shot id.
 */

/* ------------------------------------------------------------------------ */
/* Types                                                                     */
/* ------------------------------------------------------------------------ */

export type StoryFormat = 'micro_drama' | 'animation' | 'story' | 'ad';
export type StoryAspect = '9:16' | '16:9' | '1:1';
// ready: every shot has a clip; done: the joined video is of the current clips.
export type StoryStatus = 'draft' | 'producing' | 'ready' | 'stitching' | 'done';

// A shot's job merged in by the story view (backend plan.merge_jobs).
export type StoryShotStatus = 'draft' | 'producing' | 'done' | 'failed';

// Spoken on camera by one tagged character, lip synced.
export interface StoryLine {
  character_id: number;
  text: string;
}

export interface StoryClip {
  video_id: number | null;
  url: string;
  thumbnail_url: string | null;
  duration: number | null;
}

export interface StoryNarrationAudio {
  asset_id: number | null;
  url: string | null;
  duration: number | null;
  // The narration text it was voiced from.
  text?: string;
}

export interface StoryShot {
  // "s1"..., stable across director turns.
  id: string;
  title: string;
  // Scene direction with @handles, at most 1,200 characters.
  prompt: string;
  // 2 to 15 seconds.
  duration: number;
  // Derived by the server from the @handles in the prompt (at most 3
  // characters); may hold tagged locations and props too.
  characters: number[];
  // Optional look per tagged cast member in this shot ({character_id: look_id}).
  looks: Record<string, number>;
  // Spoken by a character, never a location or prop.
  line: StoryLine | null;
  // Voiceover over this shot, mixed in when the story is joined.
  narration: string;
  // Server owned: never taken from the browser.
  job_id: number | null;
  clip: StoryClip | null;
  narration_audio: StoryNarrationAudio | null;
  // Merged from the shot's job at read time.
  status?: StoryShotStatus | null;
  // Why the shot failed, written for people.
  error?: string | null;
  // The clip was made from another prompt or length than the shot has now.
  clip_outdated?: boolean;
}

export interface StoryPlan {
  logline: string;
  setting: string;
  style: string;
  notes: string;
  shots: StoryShot[];
}

export interface StoryMessage {
  role: 'user' | 'assistant';
  content: string;
  // What the director did in this reply ("Added 6 shots").
  tools: string[];
  created_at: string | null;
}

export interface StoryNarrator {
  provider: string;
  voice: string;
  language: string | null;
}

export interface StoryOutput {
  video_id: number | null;
  url: string;
  thumbnail_url: string | null;
  duration: number | null;
  // The clip video ids it was joined from.
  clips?: number[];
}

// The story's music: a My Assets audio file, composed for the story
// (source "composed", with its mood) or picked by the user (source "asset").
export interface StoryMusic {
  asset_id: number;
  name: string | null;
  url: string | null;
  duration: number | null;
  mood: string | null;
  mood_label: string | null;
  source: 'composed' | 'asset' | string;
  // When it became the story's music (UTC).
  made_at: string | null;
  // Deleted from My Assets since it was chosen.
  missing: boolean;
  // Its length still matches the story (within a second and a half).
  fits: boolean;
  // The story's length now (clip lengths where made, planned lengths otherwise).
  story_seconds: number;
}

export interface StoryMusicMood {
  id: string;
  label: string;
}

export type StoryMusicLevel = 'low' | 'medium' | 'high';

// A cast member in the story view: the Character view, or only id, name,
// handle and art style when that could not be built.
export interface StoryCastMember {
  id: number;
  name: string;
  handle: string | null;
  sheet_url: string | null;
  can_generate?: boolean;
  block_reason?: string | null;
  // The character's voice (the Character view); no voice_id: the character cannot speak a line.
  voice?: { voice_id: string | null } | null;
  // character | location | prop (missing: character); only characters speak lines.
  element?: string | null;
  element_label?: string | null;
}

export interface Story {
  id: number;
  title: string;
  format: StoryFormat;
  format_label?: string;
  aspect: StoryAspect;
  target_seconds: number;
  cast_ids: number[];
  cast: StoryCastMember[];
  // Each shot's job merged in (status, clip, error, clip_outdated).
  plan: StoryPlan;
  plan_version: number;
  total_seconds?: number;
  messages: StoryMessage[];
  narrator: StoryNarrator | null;
  narrator_label?: string;
  status: StoryStatus;
  // The joined video, null until joined (or once deleted from the gallery).
  output: StoryOutput | null;
  // The newest join of this story.
  stitch_job: Job | null;
  // The music mixed under the clips when joined with music, or null.
  music?: StoryMusic | null;
  // The newest music job of this story (kind "music").
  music_job?: Job | null;
  music_moods?: StoryMusicMood[];
  music_mood_default?: string;
  // The video models shots can be filmed with, and the one the page starts on.
  video_models?: StoryVideoModelOption[];
  video_model_default?: StoryVideoModel;
  video_resolution_default?: string;
  // A director turn, plan edit or produce holds the story.
  busy: boolean;
  turns_used: number;
  // Estimated provider spending of this story in USD.
  usd_spent: number;
  is_archived: boolean;
  created_at: string | null;
  updated_at: string | null;
}

export interface StorySummary {
  id: number;
  title: string;
  format: StoryFormat;
  format_label?: string;
  aspect: StoryAspect;
  target_seconds: number;
  shot_count: number;
  shots_done?: number;
  total_seconds?: number;
  status: StoryStatus;
  thumbnail_url: string | null;
  output: StoryOutput | null;
  cast?: { id: number; name: string; handle: string | null }[];
  busy?: boolean;
  is_archived: boolean;
  created_at: string | null;
  updated_at: string | null;
}

export interface StoryCreate {
  idea: string;
  format: StoryFormat;
  aspect: StoryAspect;
  target_seconds: number;
  cast_ids: number[];
  title?: string;
}

export interface StoryUpdate {
  title?: string;
  is_archived?: boolean;
  narrator?: StoryNarrator | null;
}

export interface DirectorReply {
  reply: string;
  tools_used: string[];
  story: Story;
}

export interface ProduceResult {
  jobs: Job[];
  story: Story;
  // Sentences about what was not started (more than six shots, a narration
  // that could not be voiced).
  warnings?: string[];
}

export type StoryQuoteStep = 'shots' | 'stitch' | 'music';

// Video models a story's shots are filmed with (backend characters/catalog.py VIDEO_MODELS).
export type StoryVideoModel = 'seedance-2.5' | 'h3-max';

export interface StoryVideoModelOption {
  id: StoryVideoModel;
  label: string;
  resolutions: string[];
  min_seconds: number;
}

// The shots' model and resolution, sent with the shots quote and produce.
export interface StoryVideoChoice {
  video_model: StoryVideoModel;
  resolution: string;
}

export const STORY_VIDEO_MODELS_FALLBACK: StoryVideoModelOption[] = [
  { id: 'seedance-2.5', label: 'Seedance 2.5', resolutions: ['480p', '720p', '1080p'], min_seconds: 4 },
  { id: 'h3-max', label: 'MiniMax H3 Max', resolutions: ['480p', '768p', '1080p'], min_seconds: 2 },
];

/* ------------------------------------------------------------------------ */
/* Constants (backend app/services/characters/catalog.py)                    */
/* ------------------------------------------------------------------------ */

// Labels as catalog.STORY_FORMATS (the story view's format_label wins).
export const STORY_FORMATS: { id: StoryFormat; label: string }[] = [
  { id: 'micro_drama', label: 'Micro drama' },
  { id: 'animation', label: 'Animated story' },
  { id: 'story', label: 'Short story' },
  { id: 'ad', label: 'Ad' },
];
export const STORY_ASPECTS: StoryAspect[] = ['9:16', '16:9', '1:1'];
export const STORY_LENGTHS = [15, 30, 60, 90];
export const DEFAULT_STORY_LENGTH = 30;
export const MIN_STORY_CAST = 1;
// Characters in a story's cast, and locations and props together (the config's limits win).
export const MAX_STORY_CAST = 6;
export const MAX_STORY_SETS = 6;
export const MAX_STORY_SHOTS = 24;
export const DIRECTOR_MESSAGE_MAX = 4000;
export const SHOT_PROMPT_MAX = 1200;
export const SHOT_SECONDS_MIN = 2;
export const SHOT_SECONDS_MAX = 15;

/* ------------------------------------------------------------------------ */
/* Helpers                                                                   */
/* ------------------------------------------------------------------------ */

export function formatLabel(format: string, label?: string | null): string {
  return label || STORY_FORMATS.find((f) => f.id === format)?.label || 'Story';
}

export type ShotState = 'idle' | 'working' | 'ready' | 'failed';

/** Where one shot stands: not made, being made, has a clip, or failed. */
export function shotState(shot: StoryShot): ShotState {
  const status = shot.status ?? null;
  if (status === 'producing') return 'working';
  if (shot.clip?.url) return 'ready';
  if (status === 'failed') return 'failed';
  // A job without a merged status and without a clip is still running.
  if (shot.job_id && !status) return 'working';
  return 'idle';
}

/** Whether the shot's narration still needs its voice (made by "Make shots"). */
export function needsVoice(shot: StoryShot): boolean {
  const text = (shot.narration ?? '').trim();
  if (!text) return false;
  const audio = shot.narration_audio;
  return !(audio?.asset_id && (audio.text ?? '') === text);
}

export interface StoryProgress {
  total: number;
  // Shots with a clip (outdated ones included).
  ready: number;
  working: number;
  failed: number;
  // Shots with a clip made before their last edit (made again one by one).
  outdated: number;
  // Shots "Make shots" films: never made or failed (backend _targets).
  toMake: string[];
  // Shots not being filmed whose narration still needs a voice.
  toVoice: string[];
  seconds: number;
}

export function storyProgress(story: Story | null | undefined): StoryProgress {
  const shots = story?.plan?.shots ?? [];
  const out: StoryProgress = {
    total: shots.length, ready: 0, working: 0, failed: 0, outdated: 0, toMake: [], toVoice: [], seconds: 0,
  };
  for (const shot of shots) {
    out.seconds += Number(shot.duration) || 0;
    const state = shotState(shot);
    if (state === 'ready') {
      out.ready += 1;
      if (shot.clip_outdated) out.outdated += 1;
    } else if (state === 'working') {
      out.working += 1;
    } else {
      if (state === 'failed') out.failed += 1;
      out.toMake.push(shot.id);
    }
    if (state !== 'working' && needsVoice(shot)) out.toVoice.push(shot.id);
  }
  return out;
}

/** What "Make shots" does right now (film shots or voice narration), or null when nothing. */
export function makeStepLabel(progress: StoryProgress): string | null {
  const { toMake, toVoice, total } = progress;
  if (toMake.length > 0) {
    return toMake.length === total ? 'Make shots' : `Make ${toMake.length} ${toMake.length === 1 ? 'shot' : 'shots'}`;
  }
  if (toVoice.length > 0) return 'Voice the narration';
  return null;
}

// The plan the server expects back: every shot as it came, edits applied.
export function withShot(plan: StoryPlan, shotId: string, patch: Partial<StoryShot>): StoryPlan {
  return { ...plan, shots: plan.shots.map((s) => (s.id === shotId ? { ...s, ...patch } : s)) };
}

/* ------------------------------------------------------------------------ */
/* Endpoints                                                                 */
/* ------------------------------------------------------------------------ */

const BASE = '/characters/stories';
// A director turn runs the agent on the server (a backup model when the
// first fails); give it time. A reply that outlives this lands on the story
// anyway, and the page picks it up while the story is busy.
const TURN_TIMEOUT_MS = 300000;
// Produce voices narration before it answers.
const PRODUCE_TIMEOUT_MS = 180000;

export const storiesApi = {
  list: async (params: { archived?: boolean } = {}): Promise<StorySummary[]> => {
    const { data } = await apiClient.get(BASE, { params: { archived: params.archived ?? false } });
    return (data as { stories: StorySummary[] }).stories ?? [];
  },

  create: async (body: StoryCreate): Promise<Story> => (await apiClient.post(BASE, body)).data,

  get: async (id: number): Promise<Story> => (await apiClient.get(`${BASE}/${id}`)).data,

  update: async (id: number, body: StoryUpdate): Promise<Story> => (await apiClient.patch(`${BASE}/${id}`, body)).data,

  remove: async (id: number): Promise<{ deleted: boolean }> => (await apiClient.delete(`${BASE}/${id}`)).data,

  // One director reply (the language model in Settings; its usage is logged there).
  sendMessage: async (id: number, body: { message: string }): Promise<DirectorReply> =>
    (await apiClient.post(`${BASE}/${id}/messages`, body, { timeout: TURN_TIMEOUT_MS })).data,

  // Manual edits. A stale expected_version answers 409.
  savePlan: async (id: number, body: { plan: StoryPlan; expected_version: number }): Promise<Story> =>
    (await apiClient.put(`${BASE}/${id}/plan`, body)).data,

  // stitch: music joins with the story's music; music: the mood of the track to compose.
  quote: async (
    id: number,
    body: { step: StoryQuoteStep; shot_ids?: string[]; music?: boolean; mood?: string } & Partial<StoryVideoChoice>,
  ): Promise<Quote> => (await apiClient.post(`${BASE}/${id}/quote`, body)).data,

  // Without shot_ids the server films every shot never made or failed and
  // voices any narration that changed; with shot_ids it films exactly those
  // shots again (even with a clip).
  produce: async (
    id: number,
    body: { shot_ids?: string[]; expected_usd: number; idempotency_key: string } & Partial<StoryVideoChoice>,
  ): Promise<ProduceResult> => (await apiClient.post(`${BASE}/${id}/produce`, body, { timeout: PRODUCE_TIMEOUT_MS })).data,

  stitch: async (
    id: number,
    body: { expected_usd: number; idempotency_key: string; music?: boolean; music_level?: StoryMusicLevel },
  ): Promise<Job> => (await apiClient.post(`${BASE}/${id}/stitch`, body)).data,

  // Composes the story's music (a provider job); the story's music is set when it is ready.
  makeMusic: async (id: number, body: { mood: string; expected_usd: number; idempotency_key: string }): Promise<Job> =>
    (await apiClient.post(`${BASE}/${id}/music`, body)).data,

  // A My Assets audio file as the story's music.
  useMusicAsset: async (id: number, assetId: number): Promise<Story> =>
    (await apiClient.put(`${BASE}/${id}/music`, { asset_id: assetId })).data,

  // No music; the file stays in My Assets.
  removeMusic: async (id: number): Promise<Story> => (await apiClient.delete(`${BASE}/${id}/music`)).data,
};
