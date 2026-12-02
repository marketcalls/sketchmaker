import { useCallback, useEffect } from 'react';
import { useSearchParams } from 'react-router-dom';
import { SEO } from '@/components/SEO';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { CastTab } from '@/components/characters/CastTab';
import { CreateTab } from '@/components/characters/CreateTab';
import { StoriesTab } from '@/components/characters/stories/StoriesTab';
import { ActionError } from '@/components/characters/shared';
import { useCharactersStore } from '@/stores/charactersStore';

type PageTab = 'cast' | 'create' | 'stories';
const TABS: PageTab[] = ['cast', 'create', 'stories'];

function parseTab(value: string | null): PageTab {
  return TABS.includes(value as PageTab) ? (value as PageTab) : 'cast';
}

/**
 * /characters: the cast library, the Create composer and Stories.
 *
 *   /characters                        Cast
 *   /characters?tab=create&tag=zara    Create, the prompt starting with "@zara "
 *   /characters?tab=stories            Stories
 */
export function CharactersPage() {
  const [params, setParams] = useSearchParams();
  const tab = parseTab(params.get('tab'));
  const tag = tab === 'create' ? params.get('tag') : null;
  const loadConfig = useCharactersStore((s) => s.loadConfig);
  const configError = useCharactersStore((s) => s.configError);

  useEffect(() => {
    void loadConfig();
  }, [loadConfig]);

  const setTab = (value: string) => {
    const next = parseTab(value);
    setParams(next === 'cast' ? {} : { tab: next });
  };

  // The tag has filled the prompt: keep the address clean so a reload does not add it again.
  const tagUsed = useCallback(() => {
    setParams({ tab: 'create' }, { replace: true });
  }, [setParams]);

  return (
    <>
      <SEO
        title="Characters"
        description="Create characters, locations and props once and keep them the same in every image, video and story."
        url="/characters"
        noindex
      />
      <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-balance text-2xl font-semibold tracking-tight">Characters</h1>
          <p className="mt-1 max-w-prose text-pretty text-sm text-muted-foreground">
            Create characters, locations and props once and keep them the same in every image, video and story.
          </p>
        </div>
      </header>

      {configError && <ActionError error={configError} className="mb-4 text-sm" />}

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList aria-label="Characters">
          <TabsTrigger value="cast">Cast</TabsTrigger>
          <TabsTrigger value="create">Create</TabsTrigger>
          <TabsTrigger value="stories">Stories</TabsTrigger>
        </TabsList>
        <TabsContent value="cast" className="mt-6">
          <CastTab />
        </TabsContent>
        <TabsContent value="create" className="mt-6">
          <CreateTab tag={tag} onTagUsed={tagUsed} />
        </TabsContent>
        <TabsContent value="stories" className="mt-6">
          <StoriesTab />
        </TabsContent>
      </Tabs>
    </>
  );
}
