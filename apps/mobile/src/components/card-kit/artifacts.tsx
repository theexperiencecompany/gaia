import type { OpenUIArtifactResponse } from "@gaia/shared/api/generated";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "expo-router";
import { useMemo } from "react";
import { api } from "@/lib/api";
import { WebEmbed } from "./web-embed";

/** A stored artifact; a null id waits. An artifact is written once, so it is never refetched. */
export function useArtifact(artifactId: string | null) {
  return useQuery({
    queryKey: ["artifact", artifactId],
    queryFn: () =>
      api.get<OpenUIArtifactResponse>(
        `/artifacts/${encodeURIComponent(artifactId ?? "")}`,
      ),
    enabled: artifactId !== null,
    staleTime: Number.POSITIVE_INFINITY,
  });
}

interface ArtifactProgramProps {
  program: string;
  isStreaming: boolean;
}

/** An artifact's program, drawn by the web's renderer at the size a card shows it. */
export function ArtifactProgram({
  program,
  isStreaming,
}: ArtifactProgramProps) {
  const data = useMemo(
    () => ({ program, isStreaming, density: "card" as const }),
    [program, isStreaming],
  );
  return <WebEmbed view="artifact" data={data} />;
}

/** The whole artifact on a screen of its own. */
export function useArtifactViewer(artifactId: string | null, title: string) {
  const router = useRouter();
  return {
    open: () => {
      if (artifactId)
        router.push({
          pathname: "/artifact",
          params: { id: artifactId, title },
        });
    },
    panel: null,
  };
}
