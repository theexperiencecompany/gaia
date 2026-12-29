import { BriefingPage } from "@/features/briefing/components/BriefingPage";

interface BriefPageProps {
  params: Promise<{ id: string }>;
}

export default async function BriefPage({ params }: Readonly<BriefPageProps>) {
  const { id } = await params;
  return <BriefingPage briefingId={id} />;
}
