import type { ConnectorTerminal } from "@gaia/shared/api/generated";
import { Box, Text } from "./elements";
import { ScrollShadow } from "./scroll-shadow";

/** A connector's command and what it printed, scrolling in place. */
export function InlineTerminal({
  terminal: { command, stdout, stderr, exit_code: exitCode },
}: {
  terminal: ConnectorTerminal;
  title: string;
}) {
  return (
    <Box className="flex flex-col gap-2">
      {exitCode !== null && exitCode !== 0 && (
        <Text className="text-xs text-danger">
          The command failed. (Exit {exitCode})
        </Text>
      )}
      <ScrollShadow className="max-h-60 w-full rounded-xl bg-black p-3">
        <Text className="font-mono text-xs text-success">$ {command}</Text>
        {stdout ? (
          <Text className="font-mono text-xs text-zinc-300">{stdout}</Text>
        ) : null}
        {stderr ? (
          <Text className="font-mono text-xs text-danger">{stderr}</Text>
        ) : null}
      </ScrollShadow>
    </Box>
  );
}
