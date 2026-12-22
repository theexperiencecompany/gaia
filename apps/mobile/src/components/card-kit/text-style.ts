import { createContext, useContext } from "react";

/** Text classes set on an enclosing Box, which web text would inherit through CSS. */
export const InheritedTextStyle = createContext("");

export function useInheritedTextStyle(): string {
  return useContext(InheritedTextStyle);
}
