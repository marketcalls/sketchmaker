import { useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { VoicePicker } from '@/components/assets/VoicePicker';
import { useCharactersStore } from '@/stores/charactersStore';
import { charactersApi, type Character, type VoiceProviderId } from '@/api/characters';
import { toActionError, type ActionErrorInfo } from './lib';
import { ActionError, FieldLabel, Segmented } from './shared';

/**
 * The voice a character speaks lines in: ElevenLabs (international voices)
 * or Sarvam (Indian languages, when the operator has set it up), a language
 * for Sarvam, and the voice with a sample to listen to. Render it with
 * key={character.id} so a different character starts fresh.
 */
export function VoiceCard({ character, onSaved }: { character: Character; onSaved: (c: Character) => void }) {
  const catalog = useCharactersStore((s) => s.config?.voices);
  const configFailed = useCharactersStore((s) => !s.config && !!s.configError);
  const loadConfig = useCharactersStore((s) => s.loadConfig);
  const providers = catalog?.providers ?? [];
  const saved = character.voice;
  const [providerId, setProviderId] = useState<VoiceProviderId>(saved?.provider ?? 'elevenlabs');
  const [languages, setLanguages] = useState<Partial<Record<VoiceProviderId, string>>>(
    saved?.provider === 'sarvam' && saved.language ? { sarvam: saved.language } : {},
  );
  const [voices, setVoices] = useState<Partial<Record<VoiceProviderId, string>>>(
    saved?.voice_id ? { [saved.provider ?? 'elevenlabs']: saved.voice_id } : {},
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<ActionErrorInfo | null>(null);
  const [savedNote, setSavedNote] = useState(false);

  const provider = providers.find((p) => p.id === providerId) ?? providers[0] ?? null;
  const isSarvam = provider?.id === 'sarvam';
  const language = isSarvam ? languages.sarvam ?? provider?.default_language ?? provider?.languages[0]?.id ?? null : null;
  const options = provider ? provider.voices.filter((v) => !isSarvam || v.language === language) : [];
  const chosen = provider ? voices[provider.id] : undefined;
  const voiceId = options.some((v) => v.id === chosen)
    ? chosen!
    : options.find((v) => v.id === provider?.default_voice)?.id ?? options[0]?.id ?? null;
  const dirty =
    !!provider &&
    !!voiceId &&
    (saved?.provider !== provider.id || saved?.voice_id !== voiceId || (isSarvam && saved?.language !== language));
  const currentLabel = saved?.voice_id ? saved.label || saved.voice_id : null;

  const save = async () => {
    if (!provider || !voiceId || saving) return;
    setSaving(true);
    setError(null);
    setSavedNote(false);
    try {
      const c = await charactersApi.setVoice(character.id, {
        provider: provider.id,
        voice_id: voiceId,
        language: isSarvam ? language : null,
      });
      onSaved(c);
      setSavedNote(true);
    } catch (err) {
      setError(toActionError(err, 'The voice could not be saved. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <section aria-labelledby="voice-title" className="panel space-y-4 rounded-xl p-4">
      <div>
        <div className="flex items-baseline justify-between gap-2">
          <h2 id="voice-title" className="text-base font-semibold tracking-tight">
            Voice
          </h2>
          <span className="truncate text-xs text-muted-foreground">{currentLabel ?? 'Not set'}</span>
        </div>
        <p className="mt-1 text-xs text-muted-foreground">Used when {character.name} speaks a line in a video.</p>
      </div>

      {!catalog && configFailed ? (
        <div className="flex flex-wrap items-center gap-3">
          <p className="text-sm text-muted-foreground">Voices could not be loaded.</p>
          <Button type="button" variant="outline" size="sm" onClick={() => void loadConfig(true)}>
            Try again
          </Button>
        </div>
      ) : !catalog ? (
        <div className="space-y-2" aria-label="Loading voices">
          <div className="shimmer h-9 rounded-md" />
          <div className="shimmer h-40 rounded-xl" />
        </div>
      ) : providers.length === 0 ? (
        <p className="text-sm text-muted-foreground">Voices are not available right now.</p>
      ) : (
        <>
          {providers.length > 1 && (
            <Segmented<VoiceProviderId>
              label="Voice provider"
              value={provider?.id ?? 'elevenlabs'}
              onChange={(v) => {
                setProviderId(v);
                setSavedNote(false);
              }}
              options={providers.map((p) => ({ value: p.id, label: p.label, title: p.description }))}
              className="w-full"
            />
          )}

          {isSarvam && provider && (
            <div>
              <FieldLabel htmlFor="voice-language">Language</FieldLabel>
              <Select
                value={language ?? undefined}
                onValueChange={(v) => {
                  setLanguages((l) => ({ ...l, sarvam: v }));
                  setSavedNote(false);
                }}
              >
                <SelectTrigger id="voice-language" aria-label="Language">
                  <SelectValue placeholder="Choose a language" />
                </SelectTrigger>
                <SelectContent>
                  {provider.languages.map((l) => (
                    <SelectItem key={l.id} value={l.id}>
                      {l.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}

          {provider && (
            <VoicePicker
              provider={provider.id}
              voices={options}
              value={voiceId}
              onChange={(v) => {
                setVoices((all) => ({ ...all, [provider.id]: v }));
                setSavedNote(false);
              }}
              disabled={saving}
            />
          )}

          <div className="flex items-center gap-3">
            <Button type="button" variant="outline" onClick={() => void save()} disabled={!dirty || saving}>
              {saving && <Loader2 className="h-4 w-4 animate-spin" />}
              {saving ? 'Saving' : 'Save voice'}
            </Button>
            {savedNote && !dirty && (
              <span className="text-xs text-muted-foreground" aria-live="polite">
                Saved
              </span>
            )}
          </div>
          <ActionError error={error} />
        </>
      )}
    </section>
  );
}
