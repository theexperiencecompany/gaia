import type { MultiURLResponse } from "@shared/api/generated";
import { describe, expect, it, vi } from "vitest";

import openapi from "../../../api/openapi.json";
import { fetchUrlMetadata, URL_METADATA_BATCH_SIZE } from "./urlMetadata";

const links = (count: number) =>
  Array.from({ length: count }, (_, index) => `https://site-${index}.com`);

const answer = async (batch: string[]) =>
  ({
    results: Object.fromEntries(batch.map((url) => [url, { url }])),
  }) as MultiURLResponse;

describe("fetchUrlMetadata", () => {
  it("previews every link of a list longer than one request may carry", async () => {
    const urls = links(120);
    const fetchBatch = vi.fn(answer);

    const previews = await fetchUrlMetadata(urls, fetchBatch);

    expect(Object.keys(previews)).toEqual(urls);
    expect(fetchBatch.mock.calls.map(([batch]) => batch.length)).toEqual([
      50, 50, 20,
    ]);
  });

  it("fails when a batch fails, so a half-empty answer is never kept", async () => {
    const fetchBatch = vi
      .fn(answer)
      .mockRejectedValueOnce(new Error("API is down"));

    await expect(fetchUrlMetadata(links(60), fetchBatch)).rejects.toThrow(
      "API is down",
    );
  });

  it("sends no more links at once than the API accepts", () => {
    expect(URL_METADATA_BATCH_SIZE).toBe(
      openapi.components.schemas.URLRequest.properties.urls.maxItems,
    );
  });
});
