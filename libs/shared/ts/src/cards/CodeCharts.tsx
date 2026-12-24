import {
  Box,
  Chart,
  Heading,
  Paragraph,
  Picture,
  Press,
  TabPanels,
} from "@card-kit";
import { useOpenImage } from "@card-kit/app";
import { ChartIcon, Image02Icon } from "@icons";
import { useState } from "react";
import type { CodeChartData } from "../chat";
import { surfaceVariants } from "./surface";

const TITLE_CLASS = "text-sm font-medium text-ink";

interface ChartPicturesProps {
  charts: CodeChartData[];
  /** A picture that no longer loads: its link has expired. */
  onError: (id: string) => void;
}

function ChartPictures({ charts, onError }: Readonly<ChartPicturesProps>) {
  const openImage = useOpenImage();
  return (
    <Box className="space-y-3">
      {charts.map((chart) => (
        <Box
          key={chart.id}
          className={surfaceVariants({
            tone: "inset",
            size: "sm",
            className: "space-y-2",
          })}
        >
          {chart.title && (
            <Heading className={TITLE_CLASS}>{chart.title}</Heading>
          )}
          <Press
            className="block w-full"
            aria-label={`Enlarge ${chart.title || chart.text}`}
            onPress={() => openImage(chart.url)}
          >
            <Picture
              src={chart.url}
              alt={chart.text}
              width={1000}
              height={625}
              className="h-auto w-full rounded-xl"
              onError={() => onError(chart.id)}
            />
          </Press>
        </Box>
      ))}
    </Box>
  );
}

function DrawnCharts({ charts }: Readonly<{ charts: CodeChartData[] }>) {
  return (
    <Box className="space-y-3">
      {charts.map(
        (chart) =>
          chart.chart_data && (
            <Box
              key={chart.id}
              className={surfaceVariants({
                tone: "inset",
                size: "sm",
                className: "space-y-2",
              })}
            >
              {chart.title && (
                <Heading className={TITLE_CLASS}>{chart.title}</Heading>
              )}
              <Chart data={chart.chart_data} />
              {chart.description && (
                <Paragraph className="line-clamp-2 text-xs text-ink-muted">
                  {chart.description}
                </Paragraph>
              )}
            </Box>
          ),
      )}
    </Box>
  );
}

/** The charts a run drew: its pictures, and the ones it sent the numbers for. */
export function CodeCharts({ charts }: Readonly<{ charts: CodeChartData[] }>) {
  const [broken, setBroken] = useState<ReadonlySet<string>>(new Set());
  const pictures = charts.filter(
    ({ id, url }) => url?.trim() && !broken.has(id),
  );
  const shownPictures = (
    <ChartPictures
      charts={pictures}
      onError={(id) => setBroken((prev) => new Set(prev).add(id))}
    />
  );
  const drawn = charts.filter((chart) => chart.chart_data);
  if (drawn.length === 0) return shownPictures;
  if (pictures.length === 0) return <DrawnCharts charts={drawn} />;
  return (
    <TabPanels
      aria-label="Chart view options"
      tabs={[
        {
          id: "static",
          label: "Image",
          icon: <Image02Icon className="size-4" />,
          content: shownPictures,
        },
        {
          id: "dynamic",
          label: "Interactive",
          icon: <ChartIcon className="size-4" />,
          content: <DrawnCharts charts={drawn} />,
        },
      ]}
    />
  );
}
