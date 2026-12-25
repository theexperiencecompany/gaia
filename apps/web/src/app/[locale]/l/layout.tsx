import type { ReactNode } from "react";
import RootProviders from "@/layouts/RootProviders";

/** A short link's page. */
export default function Layout({
  children,
}: Readonly<{ children: ReactNode }>) {
  return <RootProviders>{children}</RootProviders>;
}
