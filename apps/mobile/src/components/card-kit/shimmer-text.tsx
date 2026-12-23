import { Box, Text } from "./elements";

/** What GAIA is doing right now, breathing while it does. */
export function ShimmerText({ text }: { text: string }) {
  return (
    <Box className="animate-pulse">
      <Text>{text}</Text>
    </Box>
  );
}
