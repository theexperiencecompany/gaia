import type { TaskTemplateResponse } from "@shared/api/generated";

import { serverApi, serverData, sharedAcrossBuild } from "@/lib/api/server";

/** The templates endpoint pages at most this many per request. */
const PAGE_SIZE = 100;

/** What an API released before templates answers: a build reads the live API, which can be older than this code. */
const NOT_THERE_YET = new Set([404, 405]);

/** Every template of one kind, walking the paginated endpoint to its total; empty with no backend configured. */
async function everyTemplate(
  isFeatured: boolean,
): Promise<TaskTemplateResponse[]> {
  const client = serverApi();
  if (!client) return [];
  const all: TaskTemplateResponse[] = [];
  for (let offset = 0; ; offset += PAGE_SIZE) {
    const result = await client.GET("/api/v1/task-templates", {
      params: {
        query: { is_featured: isFeatured, limit: PAGE_SIZE, offset },
      },
    });
    if (NOT_THERE_YET.has(result.response.status)) return [];
    const page = serverData(result);
    all.push(...page.templates);
    if (page.templates.length < PAGE_SIZE || all.length >= page.total)
      return all;
  }
}

/** GAIA's own templates. */
export const getFeaturedTemplatesServer = sharedAcrossBuild(() =>
  everyTemplate(true),
);

/** What people published, newest first. */
export const getCommunityTemplatesServer = sharedAcrossBuild(() =>
  everyTemplate(false),
);

/** One template by slug or id; null when it does not exist. */
export const getTemplateServer = sharedAcrossBuild(
  async (reference: string) => {
    const client = serverApi();
    if (!client) return null;
    const result = await client.GET("/api/v1/task-templates/{reference}", {
      params: { path: { reference } },
    });
    return NOT_THERE_YET.has(result.response.status)
      ? null
      : serverData(result);
  },
);

/** Templates that use an integration, GAIA's own first. */
export const getIntegrationTemplates = sharedAcrossBuild(
  async (
    integrationId: string,
    limit: number,
  ): Promise<TaskTemplateResponse[]> => {
    const client = serverApi();
    if (!client) return [];
    const result = await client.GET("/api/v1/task-templates", {
      params: { query: { integration_id: integrationId, limit } },
    });
    return NOT_THERE_YET.has(result.response.status)
      ? []
      : serverData(result).templates;
  },
);
