"use client";

import { useRouter } from "next/navigation";
import { AREAS, areaOf } from "../editorial/areas";

import { TEMPLATES, toTemplate } from "../templateModel";
import {
  type CollectionData,
  GlowTile,
  OutcomeTile,
  StackTile,
  TypeTile,
} from "./directions";

const COLLECTIONS: CollectionData[] = AREAS.map((area) => {
  const templates = TEMPLATES.filter(
    (data) => areaOf(data.categories) === area,
  ).map(toTemplate);
  const counts = new Map<string, number>();
  for (const { data } of templates)
    for (const id of data.integration_ids)
      counts.set(id, (counts.get(id) ?? 0) + 1);
  return {
    id: area.id,
    title: area.title,
    templates,
    apps: [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([id]) => id),
  };
});

const DIRECTIONS = [
  {
    key: "A",
    name: "Glow",
    note: "The area's colour as light, its apps floating on glass.",
    Tile: GlowTile,
  },
  {
    key: "B",
    name: "Outcome",
    note: "The message GAIA would send you. Sells the result, not the tool.",
    Tile: OutcomeTile,
  },
  {
    key: "C",
    name: "Stack",
    note: "Its real automations, fanned like a hand of cards.",
    Tile: StackTile,
  },
  {
    key: "D",
    name: "Type",
    note: "Huge cropped name, editorial. Loudest of the four.",
    Tile: TypeTile,
  },
];

/** Explore's collection tiles four ways, side by side, to pick one. */
export default function CollectionDirections() {
  const router = useRouter();
  return (
    <div className="dark min-h-dvh w-full bg-primary-bg text-zinc-100">
      <main className="mx-auto w-full max-w-[66rem] space-y-16 px-6 pt-20 pb-32">
        <h1 className="text-[32px] font-semibold tracking-[-0.02em] text-white">
          Collection tiles
        </h1>
        {DIRECTIONS.map(({ key, name, note, Tile }) => (
          <section key={key} className="space-y-4">
            <div>
              <h2 className="text-[19px] font-semibold text-zinc-50">
                {key}. {name}
              </h2>
              <p className="text-sm text-zinc-500">{note}</p>
            </div>
            <div className="grid gap-3 sm:grid-cols-3">
              {COLLECTIONS.map((data) => (
                <Tile
                  key={data.id}
                  data={data}
                  onOpen={() => router.push("/dev/explore")}
                />
              ))}
            </div>
          </section>
        ))}
      </main>
    </div>
  );
}
