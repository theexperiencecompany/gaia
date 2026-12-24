import { Box, Text } from "@card-kit";
import { InformationCircleIcon } from "@icons";
import { outputTruncatedNote } from "../../conversation/copy";

interface OutputTruncatedNoteProps {
  originalLength: number;
}

/** The quiet line under a tool's output or a subagent's result that the server cut. */
export function OutputTruncatedNote({
  originalLength,
}: Readonly<OutputTruncatedNoteProps>) {
  return (
    <Box className="mt-2 flex items-center gap-1 text-ink-faint">
      <InformationCircleIcon className="shrink-0" height={12} width={12} />
      <Text>{outputTruncatedNote(originalLength)}</Text>
    </Box>
  );
}
