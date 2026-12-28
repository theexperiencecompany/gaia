"use client";

import { Chip } from "@heroui/react";
import { ALL_CATEGORIES, getCategoryLabel } from "@shared/integrations";
import { CategoryRow } from "./CategoryRow";

interface CategoryFilterProps {
  categories: string[];
  selectedCategory: string;
  onCategoryChange: (category: string) => void;
}

export function CategoryFilter({
  categories,
  selectedCategory,
  onCategoryChange,
}: Readonly<CategoryFilterProps>) {
  return (
    <CategoryRow
      categories={[ALL_CATEGORIES, ...categories]}
      selected={selectedCategory}
    >
      {(category) => (
        <Chip
          variant={selectedCategory === category ? "primary" : "soft"}
          color={selectedCategory === category ? "accent" : "default"}
          className="cursor-pointer transition-colors duration-200"
          onClick={() => onCategoryChange(category)}
        >
          {getCategoryLabel(category)}
        </Chip>
      )}
    </CategoryRow>
  );
}
