import { Editorial } from "./editorial/Editorial";

/** Explore as anyone sees it; ?as=guest shows the signed-out actions. */
export default async function ExplorePage({
  searchParams,
}: {
  searchParams: Promise<{ as?: string }>;
}) {
  const { as } = await searchParams;
  return <Editorial isSignedIn={as !== "guest"} />;
}
