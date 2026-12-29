import { type BriefCard, foldedBrief } from "@shared/cards/brief";
import type { SurfaceTone } from "@shared/cards/surface";
import { BriefingFold } from "@/features/briefing/components/BriefingFold";
import { BriefLetter } from "@/features/briefing/components/BriefLetter";
import { FoldedBriefCard } from "@/features/briefing/components/FoldedBriefCard";

/** The edition attached to GAIA's brief message: a folded letter that unfolds when pressed. */
export function BriefMessage({ card }: Readonly<{ card: BriefCard }>) {
  const brief = foldedBrief(card);
  return (
    <BriefingFold briefingId={card.briefing_id} brief={brief}>
      {(trigger) => <BriefLetter brief={brief} trigger={trigger} />}
    </BriefingFold>
  );
}

interface FoldedBriefProps {
  card: BriefCard;
  tone: SurfaceTone;
}

/** A brief named in another card, small enough to sit in it. */
export function FoldedBrief({ card, tone }: Readonly<FoldedBriefProps>) {
  const brief = foldedBrief(card);
  return (
    <BriefingFold briefingId={card.briefing_id} brief={brief}>
      {(trigger) => (
        <FoldedBriefCard brief={brief} tone={tone} trigger={trigger} />
      )}
    </BriefingFold>
  );
}
