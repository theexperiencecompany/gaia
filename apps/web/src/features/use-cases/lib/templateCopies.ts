interface Titled {
  readonly title: string;
}

function titleKey(title: string): string {
  return title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

/** The official template a community template republishes under the same title, if any. */
export function findCopiedTemplate<T extends Titled>(
  copy: Titled,
  templates: readonly T[],
): T | undefined {
  const key = titleKey(copy.title);
  return templates.find((template) => titleKey(template.title) === key);
}

/** The templates that do not republish an official template; a copy canonicalizes to its template, which is listed instead. */
export function withoutTemplateCopies<T extends Titled>(
  community: readonly T[],
  templates: readonly Titled[],
): T[] {
  return community.filter(
    (template) => !findCopiedTemplate(template, templates),
  );
}
