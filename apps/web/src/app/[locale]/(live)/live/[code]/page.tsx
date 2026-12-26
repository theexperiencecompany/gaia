import { LiveViewPage } from "@/features/chat/components/browser/LiveViewPage";

interface LivePageProps {
  params: Promise<{ code: string }>;
  searchParams: Promise<{ t?: string | string[]; chat?: string | string[] }>;
}

export default async function LivePage({
  params,
  searchParams,
}: Readonly<LivePageProps>) {
  const { code } = await params;
  const { t, chat } = await searchParams;
  return (
    <LiveViewPage
      code={code}
      token={typeof t === "string" ? t : null}
      chat={typeof chat === "string" ? chat : null}
    />
  );
}
