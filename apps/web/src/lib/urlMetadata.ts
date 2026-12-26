import type { MultiURLResponse } from "@shared/api/generated";
import chunk from "lodash/chunk";

/** The most links one /fetch-url-metadata request may carry (URLRequest.urls in apps/api/openapi.json). */
export const URL_METADATA_BATCH_SIZE = 50;

/** Preview any number of links, asking fetchBatch for no more than one request may carry. */
export async function fetchUrlMetadata(
  urls: readonly string[],
  fetchBatch: (batch: string[]) => Promise<MultiURLResponse>,
): Promise<MultiURLResponse["results"]> {
  const answers = await Promise.all(
    chunk(urls, URL_METADATA_BATCH_SIZE).map((batch) => fetchBatch(batch)),
  );
  return Object.assign({}, ...answers.map((answer) => answer.results));
}
