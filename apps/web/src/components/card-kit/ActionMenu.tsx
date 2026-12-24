import { Description, Dropdown, Label, Menu } from "@heroui/react";
import { MoreHorizontalIcon } from "@icons";
import type { MenuAction } from "@shared/cards/menu";
import { GaiaButton } from "@/components/shared/GaiaButton";

interface ActionMenuProps {
  "aria-label": string;
  actions: MenuAction[];
  isDisabled?: boolean;
  isPending?: boolean;
  onOpenChange?: (isOpen: boolean) => void;
}

/** A function, not a component: a menu takes its items as direct children. */
export function menuItems(actions: MenuAction[]) {
  return actions.map(
    ({ id, label, hint, icon: Icon, isDestructive, onPress }) => (
      <Menu.Item
        key={id}
        id={id}
        textValue={label}
        variant={isDestructive ? "danger" : "default"}
        onAction={onPress}
      >
        {Icon && <Icon width={16} height={16} />}
        <Label>{label}</Label>
        {hint && <Description>{hint}</Description>}
      </Menu.Item>
    ),
  );
}

/** The "more" button: a dropdown here, the system's action sheet on the phone. */
export function ActionMenu({
  "aria-label": label,
  actions,
  isDisabled,
  isPending,
  onOpenChange,
}: Readonly<ActionMenuProps>) {
  return (
    <Dropdown onOpenChange={onOpenChange}>
      <GaiaButton
        isIconOnly
        size="sm"
        variant="ghost"
        isDisabled={isDisabled}
        isPending={isPending}
        aria-label={label}
      >
        <MoreHorizontalIcon width={18} />
      </GaiaButton>
      <Dropdown.Popover placement="bottom end">
        <Menu aria-label={label}>{menuItems(actions)}</Menu>
      </Dropdown.Popover>
    </Dropdown>
  );
}
