/** A paid placement: who the sponsor is and the card copy it gets wherever it appears. */
export interface SponsoredPlacementData {
  /** The disclosure shown next to the sponsor's name. */
  readonly label: string;
  readonly name: string;
  /** Key of the sponsor's logo in brandLogos. */
  readonly slug: string;
  readonly href: string;
  readonly tagline: string;
  readonly paragraphs: readonly string[];
  readonly links: readonly { readonly href: string; readonly label: string }[];
}
