/** The drawing half of `@card-kit`, on its own so a page needing one mark loads no cards. */

import type { ComponentProps } from "react";

export type IconProps = ComponentProps<"svg">;

export function Svg(props: IconProps) {
  return (
    <svg xmlns="http://www.w3.org/2000/svg" aria-hidden="true" {...props} />
  );
}

export const Path = "path";
