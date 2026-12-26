/** The one value a sign-in link gives a parameter, or undefined when it is missing or blank. */
export function firstParam(
  value: string | string[] | undefined,
): string | undefined {
  const first = Array.isArray(value) ? value[0] : value;
  return first?.trim() || undefined;
}
