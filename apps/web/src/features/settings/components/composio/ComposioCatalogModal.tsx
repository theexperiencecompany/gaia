"use client";

import { InputGroup, ListBox, Modal, Select, Skeleton } from "@heroui/react";
import { Search01Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { useDeferredValue, useState } from "react";
import { modalVariants } from "@/components/shared/controlVariants";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { GaiaListBoxItem } from "@/components/shared/GaiaListBoxItem";
import { GaiaSelectValue } from "@/components/shared/GaiaSelectValue";
import { COMPOSIO_APP_COUNT } from "@/features/settings/api/composioSetupApi";
import { ComposioKeyMissing } from "@/features/settings/components/composio/ComposioKeyMissing";
import { ComposioToolkitDetail } from "@/features/settings/components/composio/ComposioToolkitDetail";
import { ComposioToolkitListItem } from "@/features/settings/components/composio/ComposioToolkitListItem";
import { useComposioCatalog } from "@/features/settings/hooks/useComposioToolkits";
import { apiErrorMessage } from "@/lib/api/errorMessage";

const LIST_SKELETON_KEYS = ["a", "b", "c", "d", "e", "f"];

interface ComposioCatalogModalProps {
  isOpen: boolean;
  onClose: () => void;
  /** Toolkit to show first, e.g. the integration whose setup row opened the modal. */
  initialSlug?: string | null;
}

/** Search Composio's full toolkit catalog and enable any toolkit on this instance. */
export function ComposioCatalogModal({
  isOpen,
  onClose,
  initialSlug = null,
}: Readonly<ComposioCatalogModalProps>) {
  const [search, setSearch] = useState(initialSlug ?? "");
  const [category, setCategory] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(initialSlug);
  const query = useDeferredValue(search);
  const catalog = useComposioCatalog(query, category);

  const entries = catalog.data?.pages.flatMap((page) => page.items) ?? [];
  const total = catalog.data?.pages[0]?.total ?? 0;
  const categories = catalog.data?.pages[0]?.categories ?? [];
  const needsKey = catalog.data?.pages[0]?.composio_configured === false;

  return (
    <Modal isOpen={isOpen} onOpenChange={(nextOpen) => !nextOpen && onClose()}>
      <Modal.Backdrop variant="blur">
        <Modal.Container placement="center" scroll="inside">
          <Modal.Dialog
            className={modalVariants({
              size: "4xl",
              className: "max-w-4xl shadow-none",
            })}
          >
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header className="flex flex-col gap-1">
              <Modal.Heading className="text-xl font-semibold">
                Composio catalog
              </Modal.Heading>
              <p className="text-sm font-normal text-ink-muted">
                Enable any app Composio supports. GAIA creates its auth config
                in your Composio project, then everyone on this instance can
                connect it from the integrations page.
              </p>
            </Modal.Header>
            <Modal.Body className="pb-6">
              {needsKey ? (
                <ComposioKeyMissing onNavigate={onClose} />
              ) : (
                <>
                  <div className="flex gap-2">
                    <InputGroup className="flex-1">
                      <InputGroup.Prefix>
                        <Search01Icon className="size-4 text-ink-faint" />
                      </InputGroup.Prefix>
                      <InputGroup.Input
                        aria-label="Search toolkits"
                        placeholder={`Search ${COMPOSIO_APP_COUNT} apps`}
                        value={search}
                        onChange={(event) => setSearch(event.target.value)}
                        autoFocus
                      />
                    </InputGroup>
                    <Select
                      aria-label="Category"
                      placeholder="All categories"
                      className="w-56"
                      selectedKey={category}
                      onSelectionChange={(key) =>
                        setCategory(key === null ? null : String(key))
                      }
                    >
                      <Select.Trigger>
                        <GaiaSelectValue />
                        <Select.Indicator />
                      </Select.Trigger>
                      <Select.Popover>
                        <ListBox>
                          {categories.map((name) => (
                            <GaiaListBoxItem
                              key={name}
                              id={name}
                              textValue={name}
                            />
                          ))}
                        </ListBox>
                      </Select.Popover>
                    </Select>
                  </div>

                  <div className="grid min-h-105 grid-cols-1 gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
                    <div
                      className={surfaceVariants({
                        tone: "panel",
                        size: "sm",
                        className:
                          "flex max-h-120 flex-col gap-1 overflow-y-auto",
                      })}
                    >
                      {catalog.isLoading &&
                        LIST_SKELETON_KEYS.map((key) => (
                          <Skeleton
                            key={key}
                            className="h-12 w-full rounded-xl"
                          />
                        ))}
                      {catalog.error && (
                        <p className="p-3 text-sm text-ink-muted">
                          {apiErrorMessage(catalog.error) ??
                            "Couldn't load the catalog. Try again in a moment."}
                        </p>
                      )}
                      {!catalog.isLoading &&
                        !catalog.error &&
                        entries.length === 0 && (
                          <EmptyState
                            size="card"
                            title="No app matches that search"
                            description="Try fewer words."
                          />
                        )}
                      {entries.map((toolkit) => (
                        <ComposioToolkitListItem
                          key={toolkit.slug}
                          toolkit={toolkit}
                          isSelected={toolkit.slug === selected}
                          onSelect={setSelected}
                        />
                      ))}
                      {catalog.hasNextPage && (
                        <GaiaButton
                          size="sm"
                          variant="default-soft"
                          isPending={catalog.isFetchingNextPage}
                          onPress={() => void catalog.fetchNextPage()}
                        >
                          Show more ({total - entries.length} left)
                        </GaiaButton>
                      )}
                    </div>

                    <div className={surfaceVariants()}>
                      {selected ? (
                        <ComposioToolkitDetail key={selected} slug={selected} />
                      ) : (
                        <p className="text-sm text-ink-muted">
                          Pick an app to see what enabling it takes.
                        </p>
                      )}
                    </div>
                  </div>
                </>
              )}
            </Modal.Body>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
