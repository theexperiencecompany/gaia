import { createContext, type ReactNode, useContext, useState } from "react";
import { ArrowDown01Icon } from "@/components/icons";
import { Box } from "./elements";
import { Press } from "./press";

const Expansion = createContext<{
  expanded: ReadonlySet<string>;
  toggle: (id: string) => void;
}>({ expanded: new Set(), toggle: () => undefined });
const ItemId = createContext("");

interface AccordionProps {
  className?: string;
  children?: ReactNode;
  allowsMultipleExpanded?: boolean;
  defaultExpandedKeys?: Iterable<string>;
  /** Set when the card owns which items are open. */
  expandedKeys?: ReadonlySet<string>;
  onExpandedChange?: (keys: Set<string>) => void;
}

function Root({
  className,
  children,
  allowsMultipleExpanded = false,
  defaultExpandedKeys = [],
  expandedKeys,
  onExpandedChange,
}: AccordionProps) {
  const [own, setOwn] = useState<ReadonlySet<string>>(
    () => new Set(defaultExpandedKeys),
  );
  const expanded = expandedKeys ?? own;
  const toggle = (id: string) => {
    const next = new Set(allowsMultipleExpanded ? expanded : []);
    if (expanded.has(id)) next.delete(id);
    else next.add(id);
    setOwn(next);
    onExpandedChange?.(next);
  };
  return (
    <Expansion.Provider value={{ expanded, toggle }}>
      <Box className={className}>{children}</Box>
    </Expansion.Provider>
  );
}

interface PartProps {
  className?: string;
  children?: ReactNode;
}

function Item({ id, className, children }: PartProps & { id: string }) {
  return (
    <ItemId.Provider value={id}>
      <Box className={className}>{children}</Box>
    </ItemId.Provider>
  );
}

function Trigger({ className, children }: PartProps) {
  const id = useContext(ItemId);
  const { toggle } = useContext(Expansion);
  return (
    <Press
      className={`flex items-center justify-between ${className ?? ""}`}
      onPress={() => toggle(id)}
    >
      {children}
    </Press>
  );
}

function Indicator({ className }: { className?: string }) {
  const isExpanded = useContext(Expansion).expanded.has(useContext(ItemId));
  return (
    <Box className={isExpanded ? "rotate-0" : "-rotate-90"}>
      <ArrowDown01Icon className={className?.replace(/\S*rotate-\S+/g, "")} />
    </Box>
  );
}

function Panel({ className, children }: PartProps) {
  const isExpanded = useContext(Expansion).expanded.has(useContext(ItemId));
  return isExpanded ? <Box className={className}>{children}</Box> : null;
}

export const Accordion = Object.assign(Root, {
  Item,
  Heading: Box,
  Trigger,
  Indicator,
  Panel,
});
