import { api } from "@/lib/api/typed";
import type { ApiQuery } from "@/lib/api/typed.types";

export const triggersApi = {
  // silent: the picker falls back to the slug, never a toast.
  schemas: () => api.get("/api/v1/triggers/schema", { silent: true }),

  /**
   * The choices of an event's setting. `parentValues` are the parent selection's ids for
   * cascading fields (sheets of a spreadsheet); `page` and `search` are honoured by
   * paging handlers (GitHub repos).
   */
  options: async (
    integrationId: string,
    triggerSlug: string,
    fieldName: string,
    {
      parentValues,
      page,
      search,
    }: Pick<ApiQuery<"get", "/api/v1/triggers/options">, "page" | "search"> & {
      parentValues?: string[];
    } = {},
  ) => {
    const response = await api.get("/api/v1/triggers/options", {
      query: {
        integration_id: integrationId,
        trigger_slug: triggerSlug,
        field_name: fieldName,
        parent_values: parentValues?.join(","),
        page,
        search,
      },
      silent: true,
    });
    return response.options;
  },
};
