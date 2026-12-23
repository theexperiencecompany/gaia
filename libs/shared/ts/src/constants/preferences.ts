/** The jobs a user can pick, in onboarding and in settings. */
export const PROFESSIONS = [
  { label: "Founder / CEO", value: "founder" },
  { label: "Executive", value: "executive" },
  { label: "Sales", value: "sales" },
  { label: "Product", value: "product" },
  { label: "Creative", value: "creative" },
  { label: "Engineering", value: "engineering" },
  { label: "Marketing", value: "marketing" },
  { label: "Finance", value: "finance" },
  { label: "Student", value: "student" },
  { label: "Other", value: "other" },
] as const;

/** The reply styles GAIA knows by name; any other stored text is the user's own. */
export const RESPONSE_STYLES = [
  { value: "brief", label: "Brief", hint: "Concise and to the point" },
  { value: "detailed", label: "Detailed", hint: "Comprehensive explanations" },
  { value: "casual", label: "Casual", hint: "A friendly, informal tone" },
  {
    value: "professional",
    label: "Professional",
    hint: "A formal, business-like tone",
  },
] as const;
