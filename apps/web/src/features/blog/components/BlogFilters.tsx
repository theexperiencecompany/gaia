"use client";

import { Chip, Description, InputGroup, Label, TextField } from "@heroui/react";
import { SearchIcon } from "@icons";
import { useCallback, useMemo, useState } from "react";
import type { BlogPostMeta } from "@/lib/blog";

interface BlogFiltersProps {
  blogs: BlogPostMeta[];
  onFilterChange: (filteredBlogs: BlogPostMeta[]) => void;
}

export function BlogFilters({
  blogs,
  onFilterChange,
}: Readonly<BlogFiltersProps>) {
  const [selectedCategory, setSelectedCategory] = useState<string>("All");
  const [searchQuery, setSearchQuery] = useState("");

  const categories = useMemo(() => {
    const categoryCounts = blogs.reduce(
      (acc, blog) => {
        acc[blog.category] = (acc[blog.category] || 0) + 1;
        return acc;
      },
      {} as Record<string, number>,
    );

    const sortedCategories = Object.entries(categoryCounts)
      .sort(([, a], [, b]) => b - a)
      .slice(0, 5)
      .map(([category]) => category);

    return ["All", ...sortedCategories];
  }, [blogs]);

  const filterBlogs = useCallback(
    (category: string, query: string) => {
      let filtered = blogs;

      if (category !== "All") {
        filtered = filtered.filter((blog) => blog.category === category);
      }

      if (query.trim()) {
        const lowerQuery = query.toLowerCase();
        filtered = filtered.filter(
          (blog) =>
            blog.title.toLowerCase().includes(lowerQuery) ||
            blog.category.toLowerCase().includes(lowerQuery) ||
            blog.authors.some((author) =>
              author.name.toLowerCase().includes(lowerQuery),
            ),
        );
      }

      onFilterChange(filtered);
    },
    [blogs, onFilterChange],
  );

  const handleCategoryChange = (category: string) => {
    setSelectedCategory(category);
    filterBlogs(category, searchQuery);
  };

  const handleSearchChange = (value: string) => {
    setSearchQuery(value);
    filterBlogs(selectedCategory, value);
  };

  return (
    <div className="mb-10 flex flex-wrap items-center justify-center gap-x-6 gap-y-4">
      <div className="flex flex-wrap justify-center">
        {categories.map((category) => (
          <Chip
            key={category}
            variant="tertiary"
            className="cursor-pointer"
            size="lg"
            color={selectedCategory === category ? "accent" : "default"}
            onClick={() => handleCategoryChange(category)}
          >
            {category}
          </Chip>
        ))}
      </div>

      <TextField
        value={searchQuery}
        onChange={handleSearchChange}
        className="w-full max-w-64"
      >
        <Label className="sr-only">Search posts</Label>
        <Description className="sr-only">
          Search blog posts by title or topic
        </Description>
        <InputGroup>
          <InputGroup.Prefix>
            <SearchIcon className="size-5 text-ink-faint" />
          </InputGroup.Prefix>
          <InputGroup.Input
            type="text"
            aria-label="Search posts"
            placeholder="Search posts..."
          />
        </InputGroup>
      </TextField>
    </div>
  );
}
