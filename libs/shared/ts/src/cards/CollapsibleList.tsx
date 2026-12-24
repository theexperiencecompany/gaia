import { Accordion, accordionVariants, Box } from "@card-kit";
import { type ReactNode, useState } from "react";

const accordionStyles = accordionVariants({ density: "compact" });

interface CollapsibleListProps {
  children: ReactNode;
  icon: ReactNode;
  count: number;
  label: string;
  isCollapsible?: boolean;
  defaultExpanded?: boolean;
}

export function CollapsibleList({
  children,
  icon,
  count,
  label,
  isCollapsible = true,
  defaultExpanded = true,
}: Readonly<CollapsibleListProps>) {
  const [isExpanded, setIsExpanded] = useState(defaultExpanded);

  const getCountLabel = () => {
    if (label === "Person/People") {
      return `${count} ${count === 1 ? "Person" : "People"}`;
    }
    return `${count} ${label}${count !== 1 ? "s" : ""}`;
  };

  if (!isCollapsible) {
    return <Box className="w-full">{children}</Box>;
  }

  return (
    <Box className="w-full">
      <Accordion
        className="w-full max-w-(--breakpoint-sm)"
        defaultExpandedKeys={defaultExpanded ? ["1"] : []}
        onExpandedChange={(keys) => {
          setIsExpanded(keys.has("1"));
        }}
      >
        <Accordion.Item id="1" className="w-screen max-w-(--breakpoint-sm)">
          <Accordion.Heading>
            <Accordion.Trigger
              className={accordionStyles.trigger({
                className: "cursor-pointer",
              })}
            >
              <Box className="flex items-center gap-2 text-sm font-normal text-ink-muted transition hover:text-ink-strong">
                {icon}
                <Box>
                  {isExpanded ? "Hide" : "Show"} {getCountLabel()}
                </Box>
              </Box>
              <Accordion.Indicator className={accordionStyles.indicator()} />
            </Accordion.Trigger>
          </Accordion.Heading>
          <Accordion.Panel>
            <Box className={accordionStyles.content()}>{children}</Box>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Box>
  );
}
