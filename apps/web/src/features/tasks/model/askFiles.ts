import type { ArtifactKind, AskFile } from "@shared/api/generated";

/** How a file is looked at, by what the server read in it. */
const PICTURED: AskFile["render"][] = ["image", "image_svg", "pdf"];
const READ: AskFile["render"][] = [...PICTURED, "text", "frame_active"];

export const hasPicture = ({ render }: AskFile) => PICTURED.includes(render);

/** There is something here to open it in; any other file is saved. */
export const isShownHere = ({ render, artifact }: AskFile) =>
  artifact !== null || READ.includes(render);

const MADE: Record<ArtifactKind, string> = {
  comparison: "Comparison",
  dashboard: "Dashboard",
  document: "Document",
  memo: "Memo",
  plan: "Plan",
  report: "Report",
};

/** The one thing said of a file beside its name; unset leaves its size, or its type. */
export function factOf({ pages, artifact }: AskFile): string | undefined {
  if (artifact) return MADE[artifact];
  if (pages === null) return undefined;
  return pages === 1 ? "1 page" : `${pages} pages`;
}
