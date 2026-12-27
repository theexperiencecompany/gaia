import { Accordion } from "@heroui/react";
import { skinThumb } from "@shared/mascot/composeLook";
import { type MascotLook, SKIN_GROUPS } from "@shared/mascot/options";
import { MASCOT_SKINS } from "@shared/mascot/skinCatalog";
import { type ReactNode, useCallback } from "react";
import { EyePicker } from "@/features/mascot/components/EyePicker";
import { LookTile } from "@/features/mascot/components/LookTile";
import type { MascotDraft } from "@/features/mascot/hooks/useMascotDraft";
import { usePrepareLook } from "@/features/mascot/hooks/usePrepareLook";

const EYES = "Eyes";
const ALL_FOLDS = [EYES, ...SKIN_GROUPS.map(({ label }) => label)];

function Fold({
  label,
  children,
}: Readonly<{ label: string; children: ReactNode }>) {
  return (
    <Accordion.Item id={label}>
      <Accordion.Heading>
        <Accordion.Trigger className="text-sm">
          {label}
          <Accordion.Indicator />
        </Accordion.Trigger>
      </Accordion.Heading>
      <Accordion.Panel>{children}</Accordion.Panel>
    </Accordion.Item>
  );
}

/** What GAIA itself looks like: its eyes, then every colour and skin in groups that fold away. */
export function BodyPicker({ edit }: Readonly<{ edit: MascotDraft }>) {
  const prepare = usePrepareLook(edit.draft);
  const onNear = useCallback(
    (skin: MascotLook["skin"]) => prepare({ skin }),
    [prepare],
  );
  return (
    <Accordion
      allowsMultipleExpanded
      hideSeparator
      defaultExpandedKeys={ALL_FOLDS}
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
                id={skin}
                label={MASCOT_SKINS[skin].label}
                picture={skinThumb(skin)}
                isSelected={skin === edit.draft.skin}
                onPick={edit.setSkin}
                onNear={onNear}
              />
            ))}
          </div>
        </Fold>
      ))}
    </Accordion>
  );
}
