import { BRAND_NAMING } from "@/features/landing/data/brandContent";

export function BrandGuidelines() {
  return (
    <div className="mx-auto max-w-3xl">
      <h2 className="mb-8 text-3xl font-medium">Naming</h2>
      <div className="space-y-3 text-ink-body dark:text-ink-faint">
        {BRAND_NAMING.map((item) => (
          <p key={item.term}>
            <strong>{item.term}</strong> {item.body}
          </p>
        ))}
      </div>
    </div>
  );
}
