import { useLocalSearchParams } from "expo-router";
import { useMemo } from "react";
import { useArtifact } from "@/components/card-kit/artifacts";
import { WebEmbed } from "@/components/card-kit/web-embed";
import { ViewerLoading, ViewerScreen } from "@/components/viewer-screen";

/** One artifact, whole. */
export default function ArtifactScreen() {
  const { id, title } = useLocalSearchParams<{ id: string; title: string }>();
  const { data: artifact, isError, refetch } = useArtifact(id);
  const program = artifact?.program;
  const data = useMemo(
    () =>
      program
        ? { program, isStreaming: false, density: "page" as const }
        : null,
    [program],
  );
  return (
    <ViewerScreen
      title={title}
      onRetry={isError ? () => void refetch() : undefined}
    >
      {data ? (
        <WebEmbed view="artifact" data={data} isFullScreen />
      ) : (
        <ViewerLoading />
      )}
    </ViewerScreen>
  );
}
