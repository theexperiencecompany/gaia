import "../../../styles/content.css";
import GuideLanding from "@/components/seo/GuideLanding";
import { generateGuideMetadata } from "@/components/seo/guideLandingMetadata";

const SLUG = "ai-assistant";

export function generateMetadata() {
  return generateGuideMetadata(SLUG);
}

export default function AiAssistantPage() {
  return <GuideLanding slug={SLUG} />;
}
