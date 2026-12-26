import { Box, Text } from "./elements";

/** What GAIA is doing right now on one line, breathing while it does. */
export function ShimmerText({ text }: { text: string }) {
  return (
    <Box className="animate-pulse">
      <Text className="truncate">{text}</Text>
    </Box>
  );
}
