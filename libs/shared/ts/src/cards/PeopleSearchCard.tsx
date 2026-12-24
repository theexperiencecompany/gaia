import { Box, ScrollShadow, Text } from "@card-kit";
import { Call02Icon, Mail01Icon } from "@icons";
import type { PeopleSearchData } from "../chat";
import { Gmail } from "./brand-icons";
import { CollapsibleList } from "./CollapsibleList";
import { surfaceVariants } from "./surface";

interface PeopleSearchCardProps {
  people: PeopleSearchData[];
}

export function PeopleSearchCard({ people }: Readonly<PeopleSearchCardProps>) {
  return (
    <CollapsibleList
      icon={<Gmail width={20} height={20} />}
      count={people.length}
      label="Person/People"
      isCollapsible={true}
    >
      <Box
        className={surfaceVariants({
          size: "sm",
          className: "w-full max-w-2xl text-ink-strong",
        })}
      >
        {/* People List */}
        <ScrollShadow className="max-h-100 divide-y divide-line-strong">
          {people.map((person) => (
            <Box
              key={`${person.email ?? ""}${person.phone ?? ""}`}
              className="group flex cursor-default items-start gap-4 p-3 transition-colors hover:bg-tint"
            >
              {/* Name Column */}
              <Box className="w-28 flex-shrink-0 sm:w-40">
                <Text className="block truncate text-sm font-medium text-ink-body">
                  {person.name}
                </Text>
              </Box>

              {/* Details Column */}
              <Box className="min-w-0 flex-1 space-y-1">
                {person.email && (
                  <Box className="flex items-center gap-2 text-sm text-ink-muted">
                    <Mail01Icon className="h-3.5 w-3.5 flex-shrink-0" />
                    <Text className="truncate">{person.email}</Text>
                  </Box>
                )}
                {person.phone && (
                  <Box className="flex items-center gap-2 text-sm text-ink-muted">
                    <Call02Icon className="h-3.5 w-3.5 flex-shrink-0" />
                    <Text>{person.phone}</Text>
                  </Box>
                )}
              </Box>
            </Box>
          ))}
        </ScrollShadow>
      </Box>
    </CollapsibleList>
  );
}
