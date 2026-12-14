import { loadExploreApps, realDataDir } from "../tasks/real/realData";
import { Editorial } from "./editorial/Editorial";
import { DEMO_MY_APPS } from "./myApps";

/** Explore on a founder's real connections (?user=1|2) when TASKS_REAL_DATA_DIR is set, else the demo set. */
export default async function ExplorePage({
  searchParams,
}: {
  /** ?as=guest shows the page a signed-out visitor sees. */
  searchParams: Promise<{ user?: string; as?: string }>;
}) {
  const dir = realDataDir();
  const people = dir ? Object.values((await loadExploreApps(dir)).users) : [];
  const { user, as } = await searchParams;
  const index = Math.max(Number(user) || 1, 1) - 1;
  return (
    <Editorial
      mine={people[index] ?? DEMO_MY_APPS}
      isSignedIn={as !== "guest"}
    />
  );
}
