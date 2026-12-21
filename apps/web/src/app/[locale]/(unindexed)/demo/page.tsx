import "../../../styles/marketing.css";
import type { Metadata } from "next";

import { DemoPage } from "@/features/demo/components/DemoPage";
import {
  type DemoSearchParams,
  presetsFrom,
} from "@/features/demo/utils/presets";
import { generatePageMetadata } from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "See Your Day With GAIA: An Interactive Demo",
  description:
    "Pick your role, what you want off your plate and your chat app, then watch GAIA run a day built for you and see how much time it gives back.",
  path: "/demo",
  keywords: ["GAIA demo", "AI assistant demo", "personal AI assistant"],
  noIndex: true,
});

export default async function Page({
  searchParams,
}: {
  searchParams: Promise<DemoSearchParams>;
}) {
  return <DemoPage presets={presetsFrom(await searchParams)} />;
}
