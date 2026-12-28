import { ApiError } from "@shared/api";
import type { URLResponse } from "@shared/api/generated";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { temporaryChats } from "@/features/chat/live/temporaryChat";
import { HTTP_BAD_REQUEST } from "@/lib/api/errorCodes";
import { api } from "@/lib/api/typed";
import { fetchUrlMetadata } from "@/lib/urlMetadata";

type UrlMetadata = URLResponse;

const isEmail = (str: string) => /^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/.test(str);

const isValidHttpUrl = (str: string): boolean => {
  try {
    const url = new URL(str);
    return /^(http|https):$/.test(url.protocol);
  } catch {
    return false;
  }
};

// Emails (bare or mailto:) get person previews from the same endpoint —
// the backend resolves them via Google Contacts / Gravatar.
const isPreviewable = (str: string): boolean =>
  isValidHttpUrl(str) || isEmail(str) || str.startsWith("mailto:");

/**
 * Signed-out readers use the public, allowlisted, rate-limited route. A host it
 * does not cover answers 400, which is "no preview", not a failure.
 */
const fetchPublicPreview = async (url: string): Promise<UrlMetadata | null> => {
  try {
    return await api.get("/api/v1/link-preview", {
      query: { url },
      silent: true,
      background: true,
    });
  } catch (error) {
    if (error instanceof ApiError && error.status === HTTP_BAD_REQUEST) {
      return null;
    }
    throw error;
  }
};

/** Signed-out and signed-in previews of one link differ (host coverage, emails), so they never share an entry. */
const urlMetadataKey = (url: string, signedIn: boolean) =>
  ["url-metadata", signedIn ? "member" : "public", url] as const;

// Global batch manager for automatic request batching
const pendingBatch = new Set<string>();
const batchResolvers = new Map<
  string,
  {
    resolve: (data: UrlMetadata) => void;
    reject: (error: Error) => void;
  }
>();
let batchTimeout: NodeJS.Timeout | null = null;

const processBatch = async () => {
  const urls = Array.from(pendingBatch);
  const resolvers = new Map(batchResolvers);

  // Clear current batch
  pendingBatch.clear();
  batchResolvers.clear();
  batchTimeout = null;

  if (urls.length === 0) return;

  try {
    // Authenticated: email previews resolve against the user's own contacts.
    // Fired by rendering a message's links, not by anything the user did.
    const previews = await fetchUrlMetadata(urls, (batch) =>
      api.post("/api/v1/fetch-url-metadata", {
        body: { urls: batch },
        silent: true,
        background: true,
      }),
    );

    // Resolve individual promises with their data
    urls.forEach((url) => {
      const resolver = resolvers.get(url);
      const metadata = previews[url];

      if (resolver) {
        if (metadata) {
          resolver.resolve(metadata);
        } else {
          resolver.reject(new Error(`No metadata found for ${url}`));
        }
      }
    });
  } catch (error) {
    // Reject all pending resolvers on batch failure
    resolvers.forEach((resolver) => {
      resolver.reject(error as Error);
    });
  }
};

const batchUrlRequest = (url: string): Promise<UrlMetadata> => {
  return new Promise((resolve, reject) => {
    // Add to batch
    pendingBatch.add(url);
    batchResolvers.set(url, { resolve, reject });

    // Debounce batch request (1 second window to collect multiple URLs)
    if (batchTimeout) clearTimeout(batchTimeout);
    batchTimeout = setTimeout(processBatch, 1000);
  });
};

/**
 * Fetches URL metadata via React Query, deduped and batched (1s window)
 * across identical calls, with a 5-minute stale time.
 */
export const useUrlMetadata = (url: string | undefined | null) => {
  const isValidUrl = url && isPreviewable(url);
  // The batch endpoint needs a session and covers emails; a signed-out reader gets
  // the public route, which previews web links only.
  const userId = useCurrentUser()?.user_id;
  const canPreview = Boolean(
    url && (userId ? isPreviewable(url) : isValidHttpUrl(url)),
  );

  const result = useQuery<UrlMetadata | null, Error>({
    enabled: canPreview,
    queryKey: urlMetadataKey(url ?? "", Boolean(userId)),
    // A link shared in a temporary chat is not kept on the device either.
    meta: { isUnsaved: temporaryChats.isWriting() },
    queryFn: async () => {
      if (!url) {
        throw new Error("URL is required");
      }

      if (!userId) return await fetchPublicPreview(url);
      // Use batched request - automatically groups URLs that are requested within 100ms
      return await batchUrlRequest(url);
    },
    staleTime: 5 * 60 * 1000, // 5 minutes - metadata rarely changes
    gcTime: 30 * 60 * 1000, // 30 minutes - keep in cache for longer
    retry: (failureCount, error) => {
      // A 4xx is the server's verdict on this URL — retrying cannot change it.
      if (
        error instanceof ApiError &&
        error.status >= 400 &&
        error.status < 500
      ) {
        return false;
      }
      return failureCount < 2;
    },
    retryDelay: (attemptIndex) => Math.min(1000 * 2 ** attemptIndex, 5000),
    refetchOnWindowFocus: false,
    refetchOnMount: false,
    refetchOnReconnect: "always",
  });

  // Return early state for invalid URLs, but after calling useQuery
  if (!isValidUrl) {
    return { data: null, isLoading: false, isError: false, error: null };
  }

  return result;
};

/**
 * Hook to prefetch URL metadata for better UX
 * Useful for prefetching when user hovers over links
 */
export const usePrefetchUrlMetadata = () => {
  const queryClient = useQueryClient();
  const userId = useCurrentUser()?.user_id;

  return (url: string) => {
    if (!userId || !url || !isPreviewable(url)) return;

    queryClient.prefetchQuery({
      queryKey: urlMetadataKey(url, true),
      queryFn: async () => {
        return await batchUrlRequest(url);
      },
      staleTime: 30 * 24 * 60 * 60 * 1000, // 1 month
    });
  };
};
