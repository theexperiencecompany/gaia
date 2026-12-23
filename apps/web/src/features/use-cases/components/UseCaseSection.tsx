import { Chip } from "@heroui/react";
import { StarAward01Icon } from "@icons";
import type { TaskTemplateResponse } from "@shared/api/generated";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronUp } from "@/components/shared/icons";
import { toneVariants } from "@/components/shared/tone";
import TemplateCard from "@/features/use-cases/components/TemplateCard";
import { useScrollContainer } from "../hooks/useScrollContainer";
import { useUseCaseCategories } from "../hooks/useUseCaseCategories";

// Smoothly scroll the given scroll region (or window) back to the top.
function scrollToTop(
  scrollContainer: HTMLElement | null,
  useWindowScroll: boolean,
): void {
  if (useWindowScroll) {
    window.scrollTo({ top: 0, behavior: "smooth" });
  } else if (scrollContainer) {
    scrollContainer.scrollTo({ top: 0, behavior: "smooth" });
  }
}

// Scroll just enough to bring `section` fully into view within its scroll
// region. No-op when the section is already visible.
function scrollSectionIntoView(
  section: HTMLElement,
  scrollContainer: HTMLElement | null,
  useWindowScroll: boolean,
): void {
  const sectionRect = section.getBoundingClientRect();
  const containerRect = useWindowScroll
    ? { top: 0, bottom: window.innerHeight }
    : scrollContainer
      ? scrollContainer.getBoundingClientRect()
      : null;
  if (!containerRect) return;

  const currentScrollTop = useWindowScroll
    ? window.scrollY
    : (scrollContainer?.scrollTop ?? 0);

  const isSectionFullyVisible =
    sectionRect.top >= containerRect.top &&
    sectionRect.bottom <= containerRect.bottom;

  if (isSectionFullyVisible) return;

  const top = Math.max(
    0,
    currentScrollTop + (sectionRect.bottom - containerRect.bottom) + 100,
  );

  if (useWindowScroll) {
    window.scrollTo({ top, behavior: "smooth" });
  } else if (scrollContainer) {
    scrollContainer.scrollTo({ top, behavior: "smooth" });
  }
}

// Filter the templates down to the selected category (null = featured fallback,
// "all" = everything).
function filterTemplates(
  templates: TaskTemplateResponse[],
  selectedCategory: string | null,
): TaskTemplateResponse[] {
  if (selectedCategory === "all") return templates;
  const category = selectedCategory ?? "featured";
  return templates.filter((template) => template.categories.includes(category));
}

// Static class strings per column count — Tailwind only emits classes it can
// find literally in the source, so these can't be built by interpolation.
const COLUMN_CLASSES: Record<number, string> = {
  2: "lg:grid-cols-2 xl:grid-cols-2",
  3: "lg:grid-cols-3 xl:grid-cols-3",
  4: "lg:grid-cols-4 xl:grid-cols-4",
};

// Cap the rendered templates by an explicit slice count or a rows x columns grid.
function sliceTemplates(
  templates: TaskTemplateResponse[],
  slicePerTab: number | undefined,
  rows: number | undefined,
  columns: number,
): TaskTemplateResponse[] {
  if (!slicePerTab && !rows) return templates;
  return templates.slice(0, slicePerTab || (rows ? rows * columns : undefined));
}

// A single animated, selectable category filter chip.
function CategoryChip({
  category,
  index,
  isSelected,
  onClick,
}: {
  category: string;
  index: number;
  isSelected: boolean;
  onClick: () => void;
}) {
  return (
    <m.div
      className="shrink-0"
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{
        duration: 0.3,
        delay: index * 0.05,
        ease: "easeOut",
      }}
    >
      <Chip
        variant={isSelected ? "primary" : "soft"}
        color={isSelected ? "accent" : "default"}
        className={`${toneVariants({ tone: isSelected ? "default" : "muted" })} cursor-pointer capitalize ${isSelected ? "" : "bg-white/5!"} font-light! backdrop-blur-2xl!`}
        size="lg"
        onClick={onClick}
      >
        {category === "featured" ? (
          <StarAward01Icon width={18} height={18} />
        ) : undefined}
        <Chip.Label>
          {category === "all"
            ? "All"
            : category === "featured"
              ? "Featured"
              : category}
        </Chip.Label>
      </Chip>
    </m.div>
  );
}

interface UseCaseSectionOptions {
  /** Center the category chip row horizontally. */
  centered?: boolean;
  /** Render card descriptions as tooltips instead of inline text. */
  showDescriptionAsTooltip?: boolean;
  /** Enable the blur backdrop effect on cards. */
  useBlurEffect?: boolean;
  /** Disable horizontal auto-centering of the workflow grids. */
  disableCentering?: boolean;
  /** Remove the max-width cap from the workflow grids. */
  noMaxWidth?: boolean;
  /** Hide the "All" category chip. */
  hideAllCategory?: boolean;
  /** The section opens in the first viewport, so its grid's first row loads eagerly. */
  opensInView?: boolean;
}

export default function UseCaseSection({
  dummySectionRef,
  setShowUseCases,
  slicePerTab,
  rows,
  columns = 4,
  scroller,
  options = {},
}: {
  dummySectionRef: React.RefObject<HTMLDivElement | null>;
  setShowUseCases?: React.Dispatch<React.SetStateAction<boolean>>;
  slicePerTab?: number;
  rows?: number;
  columns?: number;
  /** Pass null to skip scroll container detection (e.g. on landing page where window is the scroller). */
  scroller?: HTMLElement | null;
  /** Display/layout toggles — all optional; see {@link UseCaseSectionOptions}. */
  options?: UseCaseSectionOptions;
}) {
  const {
    centered = true,
    showDescriptionAsTooltip,
    useBlurEffect,
    disableCentering = false,
    noMaxWidth = false,
    hideAllCategory = false,
    opensInView = false,
  } = options;
  const [selectedCategory, setSelectedCategory] = useState<string | null>(
    "featured",
  );

  const { templates, categories: allCategories } = useUseCaseCategories({
    hideAllCategory,
  });

  const getScrollContainer = useScrollContainer(dummySectionRef, scroller);

  const shown = filterTemplates(templates, selectedCategory);

  const handleCategoryClick = (category: string) => {
    const scrollContainer = getScrollContainer();
    const useWindowScroll = scrollContainer === null;

    if (selectedCategory !== category) {
      setSelectedCategory(category);
      // Small delay to let state update, then bring the section into view
      setTimeout(() => {
        if (!dummySectionRef.current) return;
        scrollSectionIntoView(
          dummySectionRef.current,
          scrollContainer,
          useWindowScroll,
        );
      }, 50);
      return;
    }
    if (category === "featured") {
      // Featured clicked again: briefly unselect then reselect for feedback
      setSelectedCategory(null);
      setTimeout(() => setSelectedCategory("featured"), 100);
      return;
    }
    // Any other category unselects back to featured, at the top
    setSelectedCategory("featured");
    scrollToTop(scrollContainer, useWindowScroll);
  };

  return (
    <div className="w-full" ref={dummySectionRef}>
      <div
        className={`mb-6 flex flex-nowrap overflow-x-auto [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden ${setShowUseCases ? "max-w-5xl" : ""} ${centered || setShowUseCases ? "mx-auto w-fit max-w-full" : ""} items-center gap-2`}
      >
        {allCategories.map((category, index) => (
          <CategoryChip
            key={category}
            category={category}
            index={index}
            isSelected={selectedCategory === category}
            onClick={() => handleCategoryClick(category)}
          />
        ))}

        {setShowUseCases && (
          <m.div
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{
              duration: 0.3,
              delay: allCategories.length * 0.05,
              ease: "easeOut",
            }}
            className="pl-2"
          >
            <GaiaButton
              aria-label="Hide use cases"
              shape="pill"
              isIconOnly
              size="sm"
              variant="default-soft"
              onPress={() => setShowUseCases(false)}
              tone="dim"
            >
              <ChevronUp />
            </GaiaButton>
          </m.div>
        )}
      </div>

      <AnimatePresence mode="wait">
        {shown.length > 0 && selectedCategory !== null && (
          <UseCasesGrid
            key={selectedCategory}
            templates={shown}
            slicePerTab={slicePerTab}
            rows={rows}
            columns={columns}
            disableCentering={disableCentering}
            noMaxWidth={noMaxWidth}
            setShowUseCases={setShowUseCases}
            showDescriptionAsTooltip={showDescriptionAsTooltip}
            useBlurEffect={useBlurEffect}
            opensInView={opensInView}
          />
        )}
      </AnimatePresence>

      {/* Holds the grid's place until the templates arrive. */}
      {shown.length === 0 && selectedCategory !== null && (
        <div className="h-48" />
      )}
    </div>
  );
}

function gridClassName(opts: {
  disableCentering: boolean;
  noMaxWidth: boolean;
  setShowUseCases?: React.Dispatch<React.SetStateAction<boolean>>;
}): string {
  return `${opts.disableCentering ? "" : "mx-auto"} grid ${opts.noMaxWidth ? "" : opts.setShowUseCases ? "max-w-5xl" : "max-w-7xl"} grid-cols-1 gap-6 sm:grid-cols-2`;
}

interface UseCasesGridProps {
  templates: TaskTemplateResponse[];
  slicePerTab?: number;
  rows?: number;
  columns: number;
  disableCentering?: boolean;
  noMaxWidth?: boolean;
  setShowUseCases?: React.Dispatch<React.SetStateAction<boolean>>;
  showDescriptionAsTooltip?: boolean;
  useBlurEffect?: boolean;
  opensInView: boolean;
}

function UseCasesGrid({
  templates,
  slicePerTab,
  rows,
  columns,
  disableCentering = false,
  noMaxWidth = false,
  setShowUseCases,
  showDescriptionAsTooltip,
  useBlurEffect,
  opensInView,
}: UseCasesGridProps) {
  const sliced = sliceTemplates(templates, slicePerTab, rows, columns);
  return (
    <m.div
      className={`${gridClassName({ disableCentering, noMaxWidth, setShowUseCases })} ${COLUMN_CLASSES[columns] ?? COLUMN_CLASSES[4]}`}
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -20 }}
      transition={{ duration: 0.3, ease: "easeOut" }}
    >
      {sliced.map((template, index) => (
        <m.div
          key={template.id}
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{
            duration: 0.3,
            delay: index * 0.05,
            ease: "easeOut",
          }}
        >
          <TemplateCard
            template={template}
            isSummaryHidden={showDescriptionAsTooltip}
            isBlurred={useBlurEffect}
            imageLoading={opensInView && index < columns ? "eager" : "lazy"}
          />
        </m.div>
      ))}
    </m.div>
  );
}
