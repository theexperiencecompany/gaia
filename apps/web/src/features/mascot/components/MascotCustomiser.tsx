import { ScrollShadow } from "@heroui/react";
import { AccessoryPicker } from "@/features/mascot/components/AccessoryPicker";
import { BodyPicker } from "@/features/mascot/components/BodyPicker";
import { MascotPreview } from "@/features/mascot/components/MascotPreview";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import { cn } from "@/lib/utils";

/** The makeover: skins on the left, GAIA in the middle, what it wears on the right. On a phone GAIA comes first. */
export function MascotCustomiser({
  edit,
  isPage = false,
}: Readonly<{
  edit: MascotDraft;
  /** A page of its own: it scrolls with the page while GAIA stays in view. In a pop-up its sides scroll instead. */
  isPage?: boolean;
}>) {
  return (
    <div
      className={cn(
        "flex flex-col gap-5 lg:grid lg:grid-cols-[minmax(17rem,1fr)_minmax(0,1.4fr)_minmax(17rem,1fr)] lg:gap-4",
        !isPage && "lg:h-[min(32rem,62vh)]",
      )}
    >
      <div
        className={cn(
          "lg:order-2",
          isPage ? "lg:sticky lg:top-0 lg:self-start" : "lg:min-h-0",
        )}
      >
        <MascotPreview edit={edit} canSurprise={isPage} />
      </div>
      <ScrollShadow
        hideScrollBar
        className="lg:order-1 lg:min-h-0 lg:overflow-y-auto"
      >
        <BodyPicker edit={edit} />
      </ScrollShadow>
      <div className="lg:order-3 lg:min-h-0">
        <AccessoryPicker look={edit.draft} onToggle={edit.toggleAccessory} />
      </div>
    </div>
  );
}
