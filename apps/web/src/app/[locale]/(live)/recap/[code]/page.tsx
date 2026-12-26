import type { Metadata } from "next";
import { RecapPage } from "@/features/browser/components/RecapPage";
import { generatePageMetadata } from "@/lib/seo";

const TITLE = "Browser recap";

interface RecapRouteProps {
  params: Promise<{ code: string }>;
}

/** The preview names the page and nothing of the run: a chat app keeps what it previews. */
export async function generateMetadata({
  params,
}: Readonly<RecapRouteProps>): Promise<Metadata> {
  const { code } = await params;
  return generatePageMetadata({
    title: TITLE,
    description: "See what GAIA did in the browser, step by step.",
    path: `/recap/${code}`,
    card: { title: TITLE, pose: "browser" },
    noIndex: true,
  });
}

export default async function RecapRoute({
  params,
}: Readonly<RecapRouteProps>) {
  const { code } = await params;
  return <RecapPage code={code} />;
}
