import type { MenuAction } from "@gaia/shared/cards/menu";
import { MoreHorizontalIcon } from "@/components/icons";
import { Button } from "./button";
import { showActions } from "./show-actions";

interface ActionMenuProps {
  "aria-label": string;
  actions: MenuAction[];
  isDisabled?: boolean;
  isPending?: boolean;
  onOpenChange?: (isOpen: boolean) => void;
}

export function ActionMenu({
  "aria-label": label,
  actions,
  isDisabled,
  isPending,
  onOpenChange,
}: ActionMenuProps) {
  return (
    <Button
      isIconOnly
      size="sm"
      variant="ghost"
      isDisabled={isDisabled}
      isPending={isPending}
      aria-label={label}
      onPress={() => {
        onOpenChange?.(true);
        showActions(actions, () => onOpenChange?.(false));
      }}
    >
      {!isPending && <MoreHorizontalIcon width={18} height={18} />}
    </Button>
  );
}
