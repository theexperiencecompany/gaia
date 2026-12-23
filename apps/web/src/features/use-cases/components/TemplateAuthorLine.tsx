import { UserCircle02Icon } from "@icons";
import Image, { type ImageProps } from "next/image";
import type { authorOf } from "@/features/use-cases/utils/templateAuthor";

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
