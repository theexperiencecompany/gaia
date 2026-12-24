import { Chip } from "@heroui/react";

interface AllowedAreasProps {
  areas: string[];
}

export function AllowedAreas({ areas }: Readonly<AllowedAreasProps>) {
  if (areas.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-1.5 pt-1">
      {areas.map((area) => (
        <li key={area}>
          <Chip size="sm" variant="secondary">
            {area}
          </Chip>
        </li>
      ))}
    </ul>
  );
}
