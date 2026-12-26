"use client";

import { SearchField } from "@heroui/react";
import { itemText } from "@shared/conversation";
import { useEffect, useMemo, useState } from "react";
import { hairlineVariants } from "@/components/shared/controlVariants";
import { EmptyState } from "@/components/shared/EmptyState";
import { shapeVariants } from "@/components/shared/shape";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import { PinCard } from "@/features/pins/components/PinCard";
import { usePins } from "@/features/pins/hooks/usePins";

export default function Pins() {
  const { pins: fetchedResults, loading, fetchPins } = usePins();
  const [searchQuery, setSearchQuery] = useState<string>("");
  const isSearching = searchQuery.trim() !== "";

  useEffect(() => {
    fetchPins();
  }, [fetchPins]);

  const filteredResults = useMemo(() => {
    if (!searchQuery.trim()) return fetchedResults;
    return fetchedResults.filter((result) =>
      itemText(result.item).toLowerCase().includes(searchQuery.toLowerCase()),
    );
  }, [fetchedResults, searchQuery]);

  return (
    <div className="flex h-full flex-col justify-between">
      <div className="overflow-y-auto">
        {loading ? (
          <div className="flex h-[90vh] items-center justify-center">
            <MascotSpinner />
          </div>
        ) : (
          <div className="flex flex-wrap justify-center gap-4 pb-8">
            <div className="flex flex-wrap justify-center gap-4 pb-8 sm:px-[10vw]">
              {/* // <div className="grid gap-3 px-1 sm:px-[10%] sm:grid-cols-[repeat(auto-fill,minmax(15vw,1fr))] grid-cols-[repeat(auto-fill,minmax(1fr,1fr))] pb-24 sm:pb-20"> */}
              {filteredResults && filteredResults.length > 0 ? (
                <div className="grid grid-cols-1 gap-4 pt-10 pb-24 sm:grid-cols-3 sm:pb-20">
                  {filteredResults.map((result) => (
                    <PinCard
                      key={result.item.id}
                      conversation_id={result.conversation_id}
                      item={result.item}
                    />
                  ))}
                </div>
              ) : (
                <EmptyState
                  className="h-[90vh] justify-center"
                  pose={isSearching ? "box" : "folder"}
                  title={
                    isSearching
                      ? "No pins match your search"
                      : "No pinned messages yet"
                  }
                  description={
                    isSearching
                      ? "Try other words, or clear the search."
                      : "Pin a message in any chat and it waits for you here."
                  }
                />
              )}
            </div>
          </div>
        )}
      </div>

      <div className="absolute bottom-4 left-0 z-10 flex w-full flex-col items-center justify-center px-3 sm:bottom-5">
        <div className="relative flex w-full max-w-(--breakpoint-sm) items-center gap-3">
          <SearchField
            autoFocus
            aria-label="Filter pins"
            className={shapeVariants({ shape: "pill", className: "w-full" })}
            variant="secondary"
            value={searchQuery}
            onChange={setSearchQuery}
          >
            <SearchField.Group
              className={hairlineVariants({
                tone: "strong",
                className: "h-12 border-2 text-base",
              })}
            >
              <SearchField.Input placeholder="Enter a message to filter pins" />
              <SearchField.ClearButton />
            </SearchField.Group>
          </SearchField>
        </div>
      </div>
    </div>
  );
}
