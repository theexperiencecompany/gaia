import { UserCircle02Icon } from "@icons";
import type { TaskTemplateResponse } from "@shared/api/generated";
import Image, { type ImageProps } from "next/image";

/** GAIA's mark, for a template of its own; its author is null. */
const GAIA_AUTHOR = { name: "GAIA Team", picture: "/brand/gaia_logo.svg" };

export const authorOf = (template: Pick<TaskTemplateResponse, "author">) =>
  template.author ?? GAIA_AUTHOR;

/** An author's picture, or a plain figure without one. */
export function AuthorPicture({
  author,
  loading,
}: {
  author: ReturnType<typeof authorOf>;
  /** Eager for one that opens in the first viewport. */
  loading?: ImageProps["loading"];
}) {
  return (
    <span className="flex size-6 shrink-0 items-center justify-center overflow-hidden rounded-full">
      {author.picture ? (
        <Image
          src={author.picture}
          alt={author.name}
          width={100}
          height={100}
          className="object-contain"
          loading={loading}
        />
      ) : (
        <UserCircle02Icon className="size-6 text-zinc-300" />
      )}
    </span>
  );
}
