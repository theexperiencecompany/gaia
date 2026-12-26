import { BrandIcon } from "@/components/seo/BrandIcon";
import ComparisonTable from "@/components/seo/ComparisonTable";

interface ComparedBrand {
  readonly name: string;
  readonly slug: string;
}

interface GaiaVsTableProps {
  readonly competitor: ComparedBrand;
  readonly featureLabel: string;
  readonly gaiaLabel: string;
  readonly rows: readonly {
    readonly feature: string;
    readonly gaia: string;
    readonly competitor: string;
  }[];
}

function BrandColumnLabel({
  brand,
  label,
}: {
  readonly brand: ComparedBrand;
  readonly label: string;
}) {
  return (
    <span className="inline-flex items-center gap-2">
      <BrandIcon
        name={brand.name}
        slug={brand.slug}
        size={18}
        loading="eager"
        decorative
      />
      <span>{label}</span>
    </span>
  );
}

/** The feature-by-feature GAIA vs competitor table every comparison and alternative page leads with. */
export function GaiaVsTable({
  competitor,
  featureLabel,
  gaiaLabel,
  rows,
}: GaiaVsTableProps) {
  return (
    <ComparisonTable
      ariaLabel={`GAIA vs ${competitor.name} feature comparison`}
      columns={[
        {
          key: "feature",
          label: featureLabel,
          headerClassName: "text-ink-faint",
          cellClassName: "font-medium text-ink-body",
        },
        {
          key: "gaia",
          label: (
            <BrandColumnLabel
              brand={{ name: "GAIA", slug: "gaia" }}
              label={gaiaLabel}
            />
          ),
          headerClassName: "text-ink-strong",
          cellClassName: "text-ink",
        },
        {
          key: "competitor",
          label: (
            <BrandColumnLabel brand={competitor} label={competitor.name} />
          ),
          headerClassName: "text-ink-muted",
          cellClassName: "text-ink-muted",
        },
      ]}
      rows={rows}
    />
  );
}
