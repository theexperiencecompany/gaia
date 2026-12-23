import { tv } from "tailwind-variants";

export const shapeVariants = tv({
  variants: {
    shape: {
      default: "",
      sm: "rounded-lg",
      md: "rounded-xl",
      pill: "rounded-full",
    },
  },
});
