import { readdirSync } from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";
import { APP_ICONS, OWN_ICON } from "./catalog";

it("every icon on the page ships in the app, and the other way round", () => {
  const folder = path.resolve(__dirname, "../../../assets/alternate-icons");
  const shipped = readdirSync(folder).map((file) => path.parse(file).name);
  const offered = APP_ICONS.map(({ id }) => id).filter((id) => id !== OWN_ICON);
  expect(shipped.sort()).toEqual(offered.sort());
  // A native name turns hyphens into underscores, so an id of its own with one would be lost.
  expect(offered.filter((id) => id.includes("_"))).toEqual([]);
});
