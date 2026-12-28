import { AREA_ROUTES } from "@/app/styles/generated/areaRoutes";

/** The area whose stylesheet a page uses. */
export function areaOfPath(pathname: string): string | undefined {
  const [, first = ""] = pathname.split("/");
  return AREA_ROUTES[first] ?? AREA_ROUTES["*"];
}
