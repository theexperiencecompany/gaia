import { LazyArtifactRenderer } from "@/features/artifacts/LazyArtifactRenderer";
import { ArtifactViewer } from "@/features/chat/components/artifacts/ArtifactViewer";
import { useSidebarPreview } from "@/features/chat/hooks/useSidebarPreview";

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
