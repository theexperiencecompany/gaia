"use client";

import { createContext, type ReactNode, useContext } from "react";
import { taskIconKey } from "@/features/tasks/icons/taskIconStyle";

/**
 * Catalog icons a server parent rendered at one size, keyed by taskIconKey,
 * so cards draw them without the client catalog. They arrive as RSC output, so
 * they are placed as-is, never cloned (a Flight node is not always an element).
 */
export interface TemplateIconElements {
  readonly size: number;
  readonly elements: Readonly<Record<string, ReactNode>>;
}

const TemplateIconElementsContext = createContext<TemplateIconElements | null>(
  null,
);

export function TemplateIconElementsProvider({
  icons,
  children,
}: Readonly<{
  icons: TemplateIconElements;
  children: ReactNode;
}>) {
  return (
    <TemplateIconElementsContext.Provider value={icons}>
      {children}
    </TemplateIconElementsContext.Provider>
  );
}

/** The server-rendered icon for this slug, color and size, if a parent supplied one. */
export function useTemplateIconElement(
  icon: string | null | undefined,
  iconColor: string | null | undefined,
  size: number,
): ReactNode | undefined {
  const icons = useContext(TemplateIconElementsContext);
  if (!icon || icons?.size !== size) return undefined;
  return icons.elements[taskIconKey(icon, iconColor)];
}
