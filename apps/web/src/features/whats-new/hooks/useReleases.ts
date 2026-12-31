"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef } from "react";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";
import { useIdleReady } from "@/hooks/useIdleReady";
import { useWhatsNewStore } from "@/stores/whatsNewStore";
import type { Release, ReleasesResponse } from "../types";

const REVALIDATE_MS = 2 * 60 * 1000; // 2 minutes
const RELEASES_QUERY_KEY = ["whats-new-releases"] as const;
const NO_RELEASES: Release[] = [];

async function fetchReleasesFeed(): Promise<Release[]> {
  const res = await fetch("/api/releases");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data: ReleasesResponse = await res.json();
  return data.releases;
}

/**
 * GAIA's release notes (docs.heygaia.io RSS). They announce the hosted
 * product, so a self-hosted instance gets none.
 */
export function useReleases(): {
  releases: Release[];
  latest: Release | null;
  unseen: Release[];
  isLoading: boolean;
  error: Error | null;
} {
  const selfHosted = useDeployment().kind === "selfhost";
  const idleReady = useIdleReady();
  const { data, isLoading, error } = useQuery({
    queryKey: RELEASES_QUERY_KEY,
    queryFn: fetchReleasesFeed,
    enabled: !selfHosted && idleReady,
    staleTime: REVALIDATE_MS,
    refetchOnWindowFocus: true,
  });
  const releases = selfHosted ? NO_RELEASES : (data ?? NO_RELEASES);

  const lastSeenReleaseId = useWhatsNewStore((s) => s.lastSeenReleaseId);
  const lastSeenReleaseDate = useWhatsNewStore((s) => s.lastSeenReleaseDate);
  const markAllSeen = useWhatsNewStore((s) => s.markAllSeen);
  const hasSeededRef = useRef(false);

  // First-run seeding: treat all but the latest release as already seen
  useEffect(() => {
    if (hasSeededRef.current) return;
    if (releases.length === 0) return;
    if (lastSeenReleaseId !== null) return;

    hasSeededRef.current = true;

    if (releases.length === 1) {
      return;
    }

    // Seed to second-most-recent so only 1 "New" badge shows on first load
    markAllSeen(releases[1].id, releases[1].date);
  }, [releases, lastSeenReleaseId, markAllSeen]);

  const latest = releases[0] ?? null;

  // Use stored date directly — doesn't break if the release was removed from RSS
  const unseen = useMemo(
    () =>
      lastSeenReleaseDate
        ? releases.filter(
            (r) => new Date(r.date) > new Date(lastSeenReleaseDate),
          )
        : releases.slice(0, 1),
    [releases, lastSeenReleaseDate],
  );

  return {
    releases,
    latest,
    unseen,
    isLoading: !selfHosted && isLoading,
    error: error instanceof Error ? error : null,
  };
}
