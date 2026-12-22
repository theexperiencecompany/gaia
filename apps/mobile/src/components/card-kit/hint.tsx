import { Box, type BoxProps } from "./elements";

/** Web explains on hover; a phone shows the content alone. */
export function Hint({ className, children }: BoxProps & { text: string }) {
  return <Box className={className}>{children}</Box>;
}
