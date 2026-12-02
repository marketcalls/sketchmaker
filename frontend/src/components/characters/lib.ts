import { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import {
  charactersApi,
  DEFAULT_ELEMENTS,
  elementOf,
  errorCode,
  errorStatus,
  isJobFinished,
  newIdempotencyKey,
  type Character,
  type CharacterElement,
  type CharactersConfig,
  type Job,
  type LookKind,
  type Quote,
  type QuoteBody,
} from '@/api/characters';
import { getErrorMessage } from '@/utils/errors';
import { useCharactersStore } from '@/stores/charactersStore';
import { formatUsd } from '@/stores/pricingStore';

// An error shown next to the action that failed, with the next step when
// there is one (pick a voice, open the character).
export interface ActionErrorInfo {
  message: string;
  link?: { to: string; label: string };
}

// The character a refusal is about ({detail, code, character_id}), when it names one.
function errorCharacterId(err: unknown): number | null {
  if (!axios.isAxiosError(err)) return null;
  const id = (err.response?.data as { character_id?: unknown } | undefined)?.character_id;
  return typeof id === 'number' && Number.isInteger(id) ? id : null;
}

export function toActionError(err: unknown, fallback: string): ActionErrorInfo {
  const message = getErrorMessage(err, fallback);
  const code = errorCode(err);
  const characterId = errorCharacterId(err);
  if (characterId !== null && (code === 'voice_required' || code === 'voice_unavailable')) {
    return { message, link: { to: `/characters/${characterId}`, label: 'Pick a voice' } };
  }
  if (characterId !== null && code === 'sheet_required') {
    const row = useCharactersStore.getState().characters.find((c) => c.id === characterId);
    return { message, link: { to: `/characters/${characterId}`, label: `Open the ${elementWord(elementOf(row))}` } };
  }
  return { message };
}

// "~$0.42" for buttons and notes: an estimate of what the provider bills.
export function usdText(usd: number): string {
  return formatUsd(Number(usd) || 0);
}

function elementOption(config: CharactersConfig | null | undefined, element: CharacterElement) {
  return (
    config?.elements.find((e) => e.id === element) ??
    DEFAULT_ELEMENTS.find((e) => e.id === element) ??
    DEFAULT_ELEMENTS[0]
  );
}

// "Character", "Location", "Prop".
export function elementLabel(config: CharactersConfig | null | undefined, element: CharacterElement): string {
  return elementOption(config, element).label;
}

// "Characters", "Locations", "Props".
export function elementPlural(config: CharactersConfig | null | undefined, element: CharacterElement): string {
  return elementOption(config, element).plural;
}

// The element of a row as the server labels it, else as the config does.
export function elementLabelOf(
  c: Pick<Character, 'element' | 'element_label'>,
  config?: CharactersConfig | null,
): string {
  return c.element_label || elementLabel(config, elementOf(c));
}

// The lower case noun for sentences: "character", "location", "prop".
export function elementWord(element: CharacterElement): string {
  return element === 'location' ? 'location' : element === 'prop' ? 'prop' : 'character';
}

// A look's kind as shown: an outfit look of a location or prop is a variant.
export function lookKindLabel(kind: LookKind, element: CharacterElement, base = 'Base'): string {
  if (kind === 'base') return base;
  if (kind === 'style') return 'Art style';
  if (kind === 'outfit') return element === 'character' ? 'Outfit' : 'Variant';
  return kind;
}

export function styleLabel(config: CharactersConfig | null, id: string | null | undefined, label?: string | null): string {
  if (label) return label;
  if (!id) return '';
  return config?.styles.find((s) => s.id === id)?.label ?? id.replace(/_/g, ' ');
}

// The description the character's bible is written from.
export function characterDescription(c: Character): string {
  return c.description ?? c.notes ?? c.bible?.canonical_description ?? '';
}

// Server times are UTC; a value without a zone is read as UTC.
export function parseServerDate(value: string | null | undefined): number | null {
  if (!value) return null;
  const text = /[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`;
  const t = Date.parse(text);
  return Number.isFinite(t) ? t : null;
}

// "8s" or "1m 05s".
export function formatSeconds(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  const m = Math.floor(seconds / 60);
  return `${m}m ${String(seconds % 60).padStart(2, '0')}s`;
}

// The plain status line of an unfinished job.
export function jobStatusText(job: Pick<Job, 'kind' | 'status'>): string {
  if (job.status === 'queued') return 'Waiting to start';
  if (job.status === 'finishing') return 'Saving the result';
  if (job.kind === 'video') return 'Generating, about 2 minutes';
  if (job.kind === 'image') return 'Generating, about 20 seconds';
  if (job.kind === 'stitch') return 'Joining the shots';
  return 'Making the sheet, about 40 seconds';
}

/** Seconds since `start` while `active`, ticking every second; null otherwise. */
export function useElapsedSince(start: string | null | undefined, active: boolean): number | null {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    if (!active) return;
    const update = () => setNow(Date.now());
    const first = window.setTimeout(update, 0);
    const id = window.setInterval(update, 1000);
    return () => {
      window.clearTimeout(first);
      window.clearInterval(id);
    };
  }, [active]);
  const t0 = parseServerDate(start);
  if (!active || now === null || t0 === null) return null;
  return Math.max(0, Math.floor((now - t0) / 1000));
}

/**
 * Polls one unfinished job every `interval` ms with GET /jobs/{id} (which
 * advances it on the server) and hands each reply to `onUpdate`. Stops once
 * the job finishes, and on unmount.
 */
export function useJobPolling(job: Job | null, onUpdate: (job: Job) => void, interval = 3000): void {
  const latest = useRef(onUpdate);
  useEffect(() => {
    latest.current = onUpdate;
  });
  const id = job?.id ?? null;
  const active = !!job && !isJobFinished(job);
  useEffect(() => {
    if (id === null || !active) return;
    let stopped = false;
    let timer = 0;
    let failures = 0;
    const tick = async () => {
      try {
        const next = await charactersApi.job(id);
        failures = 0;
        if (stopped) return;
        latest.current(next);
        if (!isJobFinished(next)) timer = window.setTimeout(tick, interval);
      } catch (err) {
        failures += 1;
        // A deleted job stops; a dropped connection tries again, slower.
        if (stopped || errorStatus(err) === 404 || failures > 20) return;
        timer = window.setTimeout(tick, interval * 2);
      }
    };
    timer = window.setTimeout(tick, interval);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [id, active, interval]);
}

/** Polls every unfinished job of a list (the Create feed, pending looks). */
export function useJobsPolling(jobIds: number[], onUpdate: (job: Job) => void, interval = 4000): void {
  const latest = useRef(onUpdate);
  useEffect(() => {
    latest.current = onUpdate;
  });
  const key = jobIds.join(',');
  useEffect(() => {
    if (!key) return;
    const ids = key.split(',').map(Number);
    let stopped = false;
    let busy = false;
    const tick = async () => {
      if (busy || document.hidden) return;
      busy = true;
      try {
        const results = await Promise.allSettled(ids.map((id) => charactersApi.job(id)));
        if (stopped) return;
        results.forEach((r) => {
          if (r.status === 'fulfilled') latest.current(r.value);
        });
      } finally {
        busy = false;
      }
    };
    const timer = window.setInterval(tick, interval);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [key, interval]);
}

const isAbort = (err: unknown): boolean =>
  (err instanceof DOMException && err.name === 'AbortError') ||
  (typeof err === 'object' && err !== null && (err as { code?: string }).code === 'ERR_CANCELED');

export interface LiveQuote {
  // The quote of exactly the current request, or null while it is being priced.
  // A button shows this estimate and sends it as expected_usd, so nothing
  // starts at an estimate the button did not show.
  quote: Quote | null;
  // The request was refused (the sentence says why); nothing can be sent.
  error: ActionErrorInfo | null;
  // The current request has no estimate yet: show "Pricing" and keep the button off.
  pricing: boolean;
  // Price again (after a 409 price_changed).
  refresh: () => void;
  // Show a quote the server sent back (409 price_changed carries one).
  replace: (quote: Quote) => void;
}

/**
 * The live price of a request: POST /quote, debounced `delay` ms after the
 * request changes. `body` null means there is nothing to price yet. A quote
 * of an earlier version of the request is never returned.
 */
export function useLiveQuote(body: QuoteBody | null, delay = 400): LiveQuote {
  const key = body ? JSON.stringify(body) : '';
  const [state, setState] = useState<{ key: string; quote: Quote | null; error: ActionErrorInfo | null }>({
    key: '',
    quote: null,
    error: null,
  });
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const quote = await charactersApi.quote(JSON.parse(key) as QuoteBody, controller.signal);
        setState({ key, quote, error: null });
      } catch (err) {
        if (isAbort(err)) return;
        setState((s) => ({ key, quote: s.quote, error: toActionError(err, 'This could not be priced. Please try again.') }));
      }
    }, delay);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [key, delay, nonce]);

  const current = !!key && state.key === key;
  const keyRef = useRef(key);
  useEffect(() => {
    keyRef.current = key;
  });

  const refresh = useCallback(() => setNonce((n) => n + 1), []);
  const replace = useCallback((quote: Quote) => setState({ key: keyRef.current, quote, error: null }), []);

  return {
    quote: current && !state.error ? state.quote : null,
    error: current ? state.error : null,
    pricing: !!key && !current,
    refresh,
    replace,
  };
}

/**
 * One idempotency key per request: `keyFor(request)` gives the same key for
 * the same request (a retry after a lost response gets the job it already
 * made, started once) and a new key when the request changed. `rotate()`
 * after a success, so the next press makes a new one.
 */
export function useIdempotencyKey(prefix: string): { keyFor: (request: string) => string; rotate: () => void } {
  const held = useRef<{ request: string; key: string } | null>(null);
  const keyFor = useCallback(
    (request: string) => {
      if (!held.current || held.current.request !== request) {
        held.current = { request, key: newIdempotencyKey(prefix) };
      }
      return held.current.key;
    },
    [prefix],
  );
  const rotate = useCallback(() => {
    held.current = null;
  }, []);
  return { keyFor, rotate };
}
