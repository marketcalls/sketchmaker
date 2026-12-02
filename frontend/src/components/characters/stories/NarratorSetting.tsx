import { useState } from 'react';
import { Loader2 } from 'lucide-react';
import type { CharactersConfig, VoiceProviderOption } from '@/api/characters';
import type { StoryNarrator } from '@/api/characterStories';
import { cn } from '@/lib/utils';
import { getErrorMessage } from '@/utils/errors';

const selectClass =
  'h-7 min-w-0 rounded-md border border-input bg-secondary/40 px-1.5 text-xs text-foreground focus-visible:border-ring focus-visible:outline-none disabled:opacity-60';

function narratorFor(provider: VoiceProviderOption, voiceId?: string): StoryNarrator {
  const voice =
    provider.voices.find((v) => v.id === voiceId) ??
    provider.voices.find((v) => v.id === provider.default_voice) ??
    provider.voices[0];
  return {
    provider: provider.id,
    voice: voice?.id ?? provider.default_voice,
    language: voice?.language ?? provider.default_language ?? null,
  };
}

/** The voice that reads each shot's narration when the story is joined. */
export function NarratorSetting({
  narrator, config, disabled, onSave,
}: {
  narrator: StoryNarrator | null;
  config: CharactersConfig | null;
  disabled: boolean;
  onSave: (narrator: StoryNarrator) => Promise<void>;
}) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const providers = config?.voices.providers ?? [];
  if (providers.length === 0) return null;

  const provider = providers.find((p) => p.id === narrator?.provider) ?? providers[0];
  const current = narrator && narrator.provider === provider.id ? narrator : narratorFor(provider);
  const languages = new Map(provider.languages.map((l) => [l.id, l.label]));
  const voices = provider.voices.some((v) => v.id === current.voice)
    ? provider.voices
    : [{ id: current.voice, label: current.voice, language: current.language, description: null }, ...provider.voices];

  const save = async (next: StoryNarrator) => {
    setSaving(true);
    setError(null);
    try {
      await onSave(next);
    } catch (err) {
      setError(getErrorMessage(err, 'The narrator could not be saved. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="min-w-0">
      <div className="flex min-w-0 items-center gap-1.5">
        <span className="shrink-0 text-xs text-muted-foreground">Narrator</span>
        {providers.length > 1 && (
          <select
            value={provider.id}
            disabled={disabled || saving}
            aria-label="Narrator voice provider"
            onChange={(e) => {
              const next = providers.find((p) => p.id === e.target.value);
              if (next) void save(narratorFor(next));
            }}
            className={selectClass}
          >
            {providers.map((p) => (
              <option key={p.id} value={p.id} className="bg-popover text-foreground">
                {p.label}
              </option>
            ))}
          </select>
        )}
        <select
          value={current.voice}
          disabled={disabled || saving}
          aria-label="Narrator voice"
          onChange={(e) => void save(narratorFor(provider, e.target.value))}
          className={cn(selectClass, 'max-w-[12rem]')}
        >
          {voices.map((v) => (
            <option key={v.id} value={v.id} className="bg-popover text-foreground">
              {v.language && languages.has(v.language) ? `${v.label}, ${languages.get(v.language)}` : v.label}
            </option>
          ))}
        </select>
        {saving && <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" aria-label="Saving" />}
      </div>
      {error && <p className="mt-1 text-xs text-destructive">{error}</p>}
    </div>
  );
}
