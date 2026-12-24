import { Box, Button, Chip, Paragraph, Skeleton, Spinner } from "@card-kit";
import { ArtifactProgram, useArtifact, useArtifactViewer } from "@card-kit/app";
import { Alert01Icon, SquareArrowExpand01Icon } from "@icons";
import type { ArtifactCardData } from "../chat";
import { surfaceVariants } from "./surface";

interface ArtifactCardProps {
  card: ArtifactCardData;
}

const NOTICE_CLASSES = surfaceVariants({
  tone: "inset",
  size: "sm",
  className: "flex items-center gap-2 text-sm",
});

function failureMessage(card: ArtifactCardData): string {
  return card.reason === "truncated"
    ? `This ${card.kind} was too long to finish. Ask for a shorter one, or split it into parts.`
    : `GAIA couldn't make this ${card.kind}.`;
}

/** An artifact in chat: its first draft as it streams, then the stored program, with an Open action. */
export function ArtifactCard({ card }: Readonly<ArtifactCardProps>) {
  const artifactId =
    card.status === "ready" ? (card.artifact_id ?? null) : null;
  const stored = useArtifact(artifactId);
  const viewer = useArtifactViewer(artifactId, card.title);
  const program = stored.data?.program ?? card.program ?? "";
  const streaming = card.status === "streaming";

  const body = () => {
    if (card.status === "failed") {
      return (
        <Box className={`${NOTICE_CLASSES} text-danger`}>
          <Alert01Icon size={16} />
          {failureMessage(card)}
        </Box>
      );
    }
    if (card.status === "stopped") {
      return (
        <Paragraph className={`${NOTICE_CLASSES} text-ink-muted`}>
          Stopped before this {card.kind} was finished.
        </Paragraph>
      );
    }
    // A reloaded turn keeps only the done frame, so the program comes from the store.
    if (!program && stored.isError) {
      return (
        <Box className={`${NOTICE_CLASSES} justify-between text-ink-muted`}>
          <Box className="flex items-center gap-2">
            <Alert01Icon size={16} />
            Couldn't load this {card.kind}.
          </Box>
          <Button
            size="sm"
            variant="default-soft"
            onPress={() => stored.refetch()}
          >
            Try again
          </Button>
        </Box>
      );
    }
    if (!program) {
      return (
        <Box
          role="status"
          aria-label={`Loading ${card.kind}`}
          aria-busy="true"
          className={surfaceVariants({ tone: "inset", size: "sm" })}
        >
          <Skeleton className="h-64 w-full rounded-2xl" />
        </Box>
      );
    }
    return (
      <Box className="relative max-h-[28rem] overflow-hidden rounded-2xl bg-inset [mask-image:linear-gradient(to_bottom,black_75%,transparent)]">
        <ArtifactProgram program={program} isStreaming={streaming} />
      </Box>
    );
  };

  return (
    <Box className={surfaceVariants({ className: "w-full max-w-2xl" })}>
      <Box className="mb-3 flex items-center gap-3">
        <Chip size="sm" variant="soft">
          <Chip.Label className="capitalize">{card.kind}</Chip.Label>
        </Chip>
        <Paragraph className="min-w-0 flex-1 truncate text-sm font-medium text-ink">
          {card.title}
        </Paragraph>
        {streaming ? <Spinner size="sm" aria-label="Writing" /> : null}
        {artifactId ? (
          <Button size="sm" variant="default-soft" onPress={viewer.open}>
            <SquareArrowExpand01Icon size={14} />
            Open
          </Button>
        ) : null}
      </Box>
      {body()}
      {viewer.panel}
    </Box>
  );
}
