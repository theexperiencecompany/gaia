import { useContext } from "react";
import { FooterContext, type FooterPlace } from "../thread-context";

/** What floats at the end of the conversation this is part of. */
export function useFooterPlace(): FooterPlace {
  const place = useContext(FooterContext);
  if (!place) throw new Error("This belongs in a Conversation");
  return place;
}
