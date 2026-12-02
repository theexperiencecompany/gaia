import { toTask } from "./mapTask";
import NoRealData from "./NoRealData";
import RealTasks from "./RealTasks";
import { loadMigrated, pickUser, realDataDir, userIds } from "./realData";

export default async function RealTasksPage({
  searchParams,
}: {
  searchParams: Promise<{ user?: string; task?: string }>;
}) {
  const dir = realDataDir();
  if (!dir) return <NoRealData />;
  const { user, task } = await searchParams;
  const migrated = await loadMigrated(dir);
  const current = pickUser(migrated, user);
  return (
    <RealTasks
      users={userIds(migrated).map((id, position) => ({
        index: position + 1,
        taskCount: migrated.users[id].tasks.length,
      }))}
      current={current.index}
      tasks={migrated.users[current.id].tasks.map(toTask)}
      openId={task}
    />
  );
}
