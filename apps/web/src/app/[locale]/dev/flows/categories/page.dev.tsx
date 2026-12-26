"use client";

import { CategoryGaia, GaiaMark } from "@/features/tasks/components/GaiaMark";
import {
  CATEGORY_LOOKS,
  type TaskCategory,
} from "@/features/tasks/model/categoryLooks";

const CATEGORIES = Object.keys(CATEGORY_LOOKS) as TaskCategory[];

/** Every category's GAIA, large and as small as the list shows it. */
export default function CategoriesPage() {
  return (
    <main className="grid h-dvh grid-cols-3 gap-6 overflow-y-auto bg-page p-10 text-ink">
      {CATEGORIES.map((category) => (
        <figure key={category} className="flex items-center gap-5 pt-8">
          <CategoryGaia category={category} size={112} />
          <CategoryGaia category={category} size={32} />
          <figcaption>{category.replace("_", " ")}</figcaption>
        </figure>
      ))}
      <figure className="flex items-center gap-5 pt-8">
        <GaiaMark size={112} />
        <GaiaMark size={24} />
        <figcaption>your own GAIA</figcaption>
      </figure>
    </main>
  );
}
