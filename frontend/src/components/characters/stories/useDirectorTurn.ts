import { useCallback, useRef, useState } from 'react';
import { errorStatus } from '@/api/characters';
import { storiesApi, type Story } from '@/api/characterStories';
import { getErrorMessage } from '@/utils/errors';

export interface TurnError {
  kind: 'busy' | 'other';
  message: string;
}

export interface DirectorTurn {
  composer: string;
  setComposer: (text: string) => void;
  sending: boolean;
  // The message on its way, shown until the reply lands.
  pendingText: string | null;
  // When the running turn started (epoch ms), for the elapsed seconds.
  startedAt: number | null;
  error: TurnError | null;
  clearError: () => void;
  // Sends one message; false when it did not go through (the text is put
  // back in the composer).
  send: (text: string) => Promise<boolean>;
}

/**
 * One director reply at a time: POST /messages, the story from the reply, and errors as sentences with a next step.
 * `onSettled` runs after a failure so the page can pick up a reply that
 * finished on the server anyway (a proxy timeout, a turn from another tab).
 */
export function useDirectorTurn(storyId: number, onStory: (story: Story) => void, onSettled: () => void): DirectorTurn {
  const [composer, setComposer] = useState('');
  const [sending, setSending] = useState(false);
  const [pendingText, setPendingText] = useState<string | null>(null);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [error, setError] = useState<TurnError | null>(null);
  const inFlight = useRef(false);

  const send = useCallback(
    async (raw: string): Promise<boolean> => {
      const text = raw.trim();
      if (!text || inFlight.current) return false;
      inFlight.current = true;
      setSending(true);
      setPendingText(text);
      setStartedAt(Date.now());
      setError(null);
      setComposer('');
      try {
        const res = await storiesApi.sendMessage(storyId, { message: text });
        onStory(res.story);
        return true;
      } catch (err) {
        setComposer((current) => (current.trim() ? current : text));
        const status = errorStatus(err);
        if (status === 409) {
          setError({
            kind: 'busy',
            message: getErrorMessage(err, 'The director is still working on the last message. This page updates when it is done.'),
          });
        } else {
          setError({ kind: 'other', message: getErrorMessage(err, 'The director could not reply. Please try again.') });
        }
        onSettled();
        return false;
      } finally {
        inFlight.current = false;
        setSending(false);
        setPendingText(null);
        setStartedAt(null);
      }
    },
    [storyId, onStory, onSettled],
  );

  const clearError = useCallback(() => setError(null), []);

  return { composer, setComposer, sending, pendingText, startedAt, error, clearError, send };
}
