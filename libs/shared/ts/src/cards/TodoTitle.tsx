import { Text } from "@card-kit";
import { LinkPreview } from "@card-kit/app";
import { Fragment } from "react";

/** Captured, so split() returns the addresses as every second piece. */
const URLS = /(https?:\/\/[^\s<>"']+(?<![.,!?;:]))/g;

/** A todo's title, with any address in it shown as the page it leads to. */
export function TodoTitle({ title }: Readonly<{ title: string }>) {
  if (!title) return <Text>Untitled</Text>;
  let start = 0;
  return (
    <Text>
      {title.split(URLS).map((piece, index) => {
        const key = start;
        start += piece.length;
        if (index % 2 === 1) return <LinkPreview key={key} href={piece} />;
        return <Fragment key={key}>{piece}</Fragment>;
      })}
    </Text>
  );
}
