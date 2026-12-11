import { redirect } from "next/navigation";

/** Apps live on Explore now, below the templates that use them. */
export default function MarketplacePage() {
  redirect("/dev/explore#apps");
}
