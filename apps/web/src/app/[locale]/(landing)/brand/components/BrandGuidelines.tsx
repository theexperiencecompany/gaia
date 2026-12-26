import { BRAND_NAMING } from "@/features/landing/data/brandContent";

export function BrandGuidelines() {
  return (
    <div className="mx-auto max-w-3xl">
      <h2 className="title-section mb-8">Naming</h2>
      <div className="space-y-3 text-ink-body">
        {BRAND_NAMING.map((item) => (
          <p key={item.term}>
            <strong>{item.term}</strong> {item.body}
          </p>
        ))}
      </div>
    </div>
  );
}
