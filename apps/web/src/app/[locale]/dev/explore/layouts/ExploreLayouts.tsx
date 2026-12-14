"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";

import Segmented from "../../tasks/Segmented";
import { DEMO_MY_APPS, type MyApps } from "../myApps";
import { AppFirst } from "./AppFirst";
import { OnePage } from "./OnePage";
import { Refined } from "./Refined";
import { SideRail } from "./SideRail";
import { useCatalogue } from "./useCatalogue";

type Layout = "refined" | "page" | "rail" | "apps";

const LAYOUTS: { key: Layout; label: string }[] = [
  { key: "refined", label: "D. Refined" },
  { key: "page", label: "A. One page" },
  { key: "rail", label: "B. Side rail" },
  { key: "apps", label: "C. Apps first" },
];

const isLayout = (value: string | null): value is Layout =>
  LAYOUTS.some((layout) => layout.key === value);

function Body({ layout, mine }: { layout: Layout; mine: MyApps }) {
  const catalogue = useCatalogue(mine);
  if (layout === "rail") return <SideRail catalogue={catalogue} />;
  if (layout === "apps") return <AppFirst catalogue={catalogue} />;
  if (layout === "page") return <OnePage catalogue={catalogue} />;
  return <Refined catalogue={catalogue} />;
}

/** Explore three ways, for one founder's real apps (?user=1|2) or the demo set when none is loaded. */
export function ExploreLayouts({ people }: { people: MyApps[] }) {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const layoutParam = params.get("layout");
  const layout: Layout = isLayout(layoutParam) ? layoutParam : "refined";
  const person = Math.min(
    Math.max(Number(params.get("user")) || 1, 1),
    Math.max(people.length, 1),
  );
  const mine = people[person - 1] ?? DEMO_MY_APPS;
  const go = (patch: Record<string, string>) =>
    router.replace(
      `${pathname}?${new URLSearchParams({ layout, user: String(person), ...patch })}`,
    );

  return (
    <>
      <div className="dark fixed bottom-4 left-1/2 z-50 flex -translate-x-1/2 items-center gap-2 rounded-2xl bg-zinc-800 p-1.5 shadow-lg">
        <Segmented
          label="Layout"
          value={layout}
          options={LAYOUTS}
          onChange={(key) => go({ layout: key })}
        />
        {people.length > 1 && (
          <Segmented
            label="User"
            value={String(person)}
            options={people.map((_, index) => ({
              key: String(index + 1),
              label: `User ${index + 1}`,
            }))}
            onChange={(key) => go({ user: key })}
          />
        )}
      </div>
      <Body key={`${layout}-${person}`} layout={layout} mine={mine} />
    </>
  );
}
