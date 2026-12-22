import { Accordion } from "@heroui/react";
import type { ReactNode } from "react";
import { accordionVariants } from "@/components/shared/accordionVariants";
import { EyePicker } from "@/features/mascot/components/EyePicker";
import { LookTile } from "@/features/mascot/components/LookTile";
import { MASCOT_SKINS } from "@/features/mascot/config/lookCatalog";
import { SKIN_GROUPS } from "@/features/mascot/config/mascot";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import { skinThumb } from "@/features/mascot/utils/composeLook";

const FOLDS = accordionVariants({ density: "compact" });
const EYES = "Eyes";

function Fold({
  label,
  children,
}: Readonly<{ label: string; children: ReactNode }>) {
  return (
    <Accordion.Item id={label}>
      <Accordion.Heading>
        <Accordion.Trigger
          className={FOLDS.trigger({
            className: "text-sm font-medium text-zinc-300",
          })}
        >
          {label}
          <Accordion.Indicator className={FOLDS.indicator()} />
        </Accordion.Trigger>
      </Accordion.Heading>
      <Accordion.Panel>
        <div className={FOLDS.content({ className: "pb-3" })}>{children}</div>
      </Accordion.Panel>
    </Accordion.Item>
  );
}

/** What GAIA itself looks like: its eyes, then every colour and skin in groups that fold away. */
export function BodyPicker({ edit }: Readonly<{ edit: MascotDraft }>) {
  const { draft } = edit;
  return (
    <Accordion
      allowsMultipleExpanded
      hideSeparator
      defaultExpandedKeys={[EYES, ...SKIN_GROUPS.map(({ label }) => label)]}
      className={FOLDS.base()}
    >
      <Fold label={EYES}>
        <EyePicker edit={edit} />
      </Fold>
      {SKIN_GROUPS.map(({ label, skins }) => (
        <Fold key={label} label={label}>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(5rem,1fr))] gap-2">
            {skins.map((skin) => (
              <LookTile
                key={skin}
                label={MASCOT_SKINS[skin].label}
                src={skinThumb(skin)}
                isSelected={skin === draft.skin}
                onPress={() => edit.setSkin(skin)}
              />
            ))}
          </div>
        </Fold>
      ))}
    </Accordion>
  );
}
