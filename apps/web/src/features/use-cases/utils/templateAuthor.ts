import type { TaskTemplateResponse } from "@shared/api/generated";

/** GAIA's mark, for a template of its own; its author is null. */
const GAIA_AUTHOR = { name: "GAIA Team", picture: "/brand/gaia_logo.svg" };

export const authorOf = (template: Pick<TaskTemplateResponse, "author">) =>
  template.author ?? GAIA_AUTHOR;
