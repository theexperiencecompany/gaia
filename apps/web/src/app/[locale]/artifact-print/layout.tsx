import type { ReactNode } from "react";
import RootProviders from "@/layouts/RootProviders";

/** What the PDF export opens and prints. */
export default function Layout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return <RootProviders>{children}</RootProviders>;
}
