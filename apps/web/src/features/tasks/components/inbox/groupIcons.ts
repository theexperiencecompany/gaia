import {
  Calendar03Icon,
  CreditCardIcon,
  CustomerService01Icon,
  Mail01Icon,
  News01Icon,
  Notification01Icon,
  UserGroupIcon,
} from "@icons";
import type { MailGroup } from "@shared/api/generated";
import type { ComponentType, SVGProps } from "react";

/** The mark of each group of mail. */
export const GROUP_ICONS: Record<
  MailGroup,
  ComponentType<SVGProps<SVGSVGElement>>
> = {
  customers: CustomerService01Icon,
  people: UserGroupIcon,
  calendar: Calendar03Icon,
  receipts: CreditCardIcon,
  alerts: Notification01Icon,
  newsletters: News01Icon,
  other: Mail01Icon,
};
