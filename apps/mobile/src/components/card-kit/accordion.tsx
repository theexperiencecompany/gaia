import { ChevronDown } from "@gaia/shared/cards/brand-icons";
import { nativeClasses } from "@gaia/shared/cards/native-classes";
import { Accordion as Hero, useAccordionItem } from "heroui-native/accordion";
import type { ReactNode } from "react";
import Animated, {
  useAnimatedStyle,
  withTiming,
} from "react-native-reanimated";
import { Box } from "./elements";

interface AccordionProps {
  className?: string;
  children?: ReactNode;
  allowsMultipleExpanded?: boolean;
  defaultExpandedKeys?: Iterable<string>;
  /** Set when the card owns which items are open. */
  expandedKeys?: Iterable<string>;
  onExpandedChange?: (keys: Set<string>) => void;
}

/** HeroUI Native's accordion under the web accordion's names. */
function Root({
  className,
  children,
  allowsMultipleExpanded = false,
  defaultExpandedKeys = [],
  expandedKeys,
  onExpandedChange,
}: AccordionProps) {
  // Always a list inside, so one shape serves both modes; a single-open one keeps the newest.
  const change = (value: string[] | string | undefined) => {
    const keys = [value ?? []].flat();
    onExpandedChange?.(new Set(allowsMultipleExpanded ? keys : keys.slice(-1)));
  };
  return (
    <Hero
      selectionMode="multiple"
      hideSeparator
      className={nativeClasses(className).box}
      defaultValue={[...defaultExpandedKeys]}
      value={expandedKeys ? [...expandedKeys] : undefined}
      onValueChange={change}
    >
      {children}
    </Hero>
  );
}

interface PartProps {
  className?: string;
  children?: ReactNode;
}

function Item({ id, className, children }: PartProps & { id: string }) {
  return (
    <Hero.Item value={id} className={nativeClasses(className).box}>
      {children}
    </Hero.Item>
  );
}

function Trigger({ className, children }: PartProps) {
  return (
    <Hero.Trigger className="active:opacity-70">
      <Box className={`flex items-center justify-between ${className ?? ""}`}>
        {children}
      </Box>
    </Hero.Trigger>
  );
}

/** Points down when open and right when closed, as web's does. */
function Indicator({ className }: { className?: string }) {
  const { isExpanded } = useAccordionItem();
  const turn = useAnimatedStyle(() => ({
    transform: [
      { rotate: withTiming(isExpanded ? "0deg" : "-90deg", { duration: 180 }) },
    ],
  }));
  return (
    <Animated.View style={turn}>
      <ChevronDown className={className?.replace(/\S*rotate-\S+/g, "")} />
    </Animated.View>
  );
}

function Panel({ className, children }: PartProps) {
  return (
    <Hero.Content>
      <Box className={className}>{children}</Box>
    </Hero.Content>
  );
}

export const Accordion = Object.assign(Root, {
  Item,
  Heading: Box,
  Trigger,
  Indicator,
  Panel,
});
