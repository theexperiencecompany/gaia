import { useCSSVariable, useResolveClassNames } from "uniwind";

const COLORED_TEXT =
  /(?:^|\s)text-(accent|success|warning|danger|reddit|x-blue|discord|whatsapp|tag-[a-z]+)(?=\s|$)/;

/** An icon's colour from text classes: a role's full colour, where the words beside it take the readable one. */
export function useIconColor(classes: string): string | undefined {
  const role = COLORED_TEXT.exec(classes)?.[1];
  const full = useCSSVariable(`--color-${role ?? "accent"}`);
  const { color } = useResolveClassNames(classes);
  return role ? String(full) : (color as string | undefined);
}
