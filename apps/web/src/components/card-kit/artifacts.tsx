import { LazyArtifactRenderer } from "@/features/artifacts/LazyArtifactRenderer";
import { useSidebarPreview } from "@/features/chat/hooks/useSidebarPreview";
import { clientLazy } from "@/lib/clientLazy";

const ArtifactViewer = clientLazy(() =>
  import("@/features/chat/components/artifacts/ArtifactViewer").then((m) => ({
    default: m.ArtifactViewer,
  })),
);

export { useArtifact } from "@/features/artifacts/hooks/useArtifact";

interface ArtifactProgramProps {
  program: string;
  isStreaming: boolean;
}

/** An artifact's program drawn at the size a chat card shows it. */
export function ArtifactProgram(props: Readonly<ArtifactProgramProps>) {
  return <LazyArtifactRenderer {...props} density="card" />;
}

/** The whole artifact, opened beside the chat. */
export const useArtifactViewer = (artifactId: string | null, title: string) =>
  useSidebarPreview(
    artifactId ? (
      <ArtifactViewer artifactId={artifactId} title={title} />
    ) : null,
  );
