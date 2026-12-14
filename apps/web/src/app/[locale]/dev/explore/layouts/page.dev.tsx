import { Suspense } from "react";

import { loadExploreApps, realDataDir } from "../../tasks/real/realData";
import { ExploreLayouts } from "./ExploreLayouts";

/** Explore's candidate layouts side by side, on the founders' real connected apps when TASKS_REAL_DATA_DIR is set. */
export default async function ExploreLayoutsPage() {
  const dir = realDataDir();
  const people = dir ? Object.values((await loadExploreApps(dir)).users) : [];
  return (
    <Suspense>
      <ExploreLayouts people={people} />
    </Suspense>
  );
}
