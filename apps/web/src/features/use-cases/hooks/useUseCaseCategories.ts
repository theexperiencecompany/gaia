import type { TaskTemplateResponse } from "@shared/api/generated";
import { useQuery } from "@tanstack/react-query";

import {
  templateKeys,
  templatesApi,
} from "@/features/use-cases/api/templatesApi";
import { FEATURED_USE_CASE_CATEGORY } from "@/features/use-cases/constants";

const STALE_MS = 5 * 60 * 1000;
const NONE: TaskTemplateResponse[] = [];

/** GAIA's templates and the category chips found in them: "all" (optional), "featured", then the rest, sorted. */
export function useUseCaseCategories({
  hideAllCategory,
}: {
  hideAllCategory: boolean;
}) {
  const { data } = useQuery({
    queryKey: templateKeys.featured,
    queryFn: templatesApi.featured,
    staleTime: STALE_MS,
  });
  const templates = data?.templates ?? NONE;
  const found = [
    ...new Set(templates.flatMap((template) => template.categories)),
  ].toSorted((a, b) => a.localeCompare(b));
  return {
    templates,
    categories: [
      ...(hideAllCategory ? [] : ["all"]),
      FEATURED_USE_CASE_CATEGORY,
      ...found.filter((category) => category !== FEATURED_USE_CASE_CATEGORY),
    ],
  };
}
