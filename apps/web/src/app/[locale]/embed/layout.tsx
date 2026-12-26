import type { ReactNode } from "react";
import RootProviders from "@/layouts/RootProviders";

/** Pages other sites and chat apps frame. */
export default function Layout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return <RootProviders>{children}</RootProviders>;
}
