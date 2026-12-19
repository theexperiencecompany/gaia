import "../../../styles/content.css";
import type { Metadata } from "next";

import BestAssistantHub from "@/components/seo/BestAssistantHub";
import { generateBestHubMetadata } from "@/components/seo/bestAssistantHubConfig";
import { CONFIG } from "@/features/landing/data/bestAssistants/best-ai-calendar-assistant";

export function generateMetadata(): Metadata {
  return generateBestHubMetadata(CONFIG);
}

export default function BestAiCalendarAssistantPage() {
  return <BestAssistantHub config={CONFIG} />;
}
