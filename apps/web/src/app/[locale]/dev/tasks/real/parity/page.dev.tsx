import NoRealData from "../NoRealData";
import {
  loadMigrated,
  loadParity,
  pickUser,
  realDataDir,
  userIds,
} from "../realData";
import ParityView from "./ParityView";

export default async function ParityPage({
  searchParams,
}: {
  searchParams: Promise<{ user?: string }>;
}) {
  const dir = realDataDir();
  if (!dir) return <NoRealData />;
  const { user } = await searchParams;
  const [migrated, parity] = await Promise.all([
    loadMigrated(dir),
    loadParity(dir),
  ]);
  const current = pickUser(migrated, user);
  return (
    <ParityView
      key={current.index}
      users={userIds(migrated).map((id, position) => ({
        index: position + 1,
        taskCount: migrated.users[id].tasks.length,
      }))}
      current={current.index}
      rows={parity.rows.filter((row) => row.user_id === current.id)}
      decisions={parity.decisions}
      dropImpact={parity.drop_impact}
    />
  );
}
