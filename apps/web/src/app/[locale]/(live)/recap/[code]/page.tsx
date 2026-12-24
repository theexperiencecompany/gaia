import type { Metadata } from "next";
import { RecapPage } from "@/features/browser/components/RecapPage";

export const metadata: Metadata = { title: "Browser recap" };

interface RecapRouteProps {
  params: Promise<{ code: string }>;
}

export default async function RecapRoute({
  params,
}: Readonly<RecapRouteProps>) {
  const { code } = await params;
  return <RecapPage code={code} />;
}
