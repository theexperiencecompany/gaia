/** The numbers behind a chart, for drawing it rather than showing its picture. */
export interface ChartData {
  type: string;
  title: string;
  x_label: string;
  y_label: string;
  x_unit?: string | null;
  y_unit?: string | null;
  elements: { label: string; value: number; group: string }[];
}
