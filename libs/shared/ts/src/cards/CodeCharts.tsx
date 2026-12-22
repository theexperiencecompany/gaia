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
import type { CodeChartData } from "../chat";

const TITLE_CLASS = "text-sm font-medium text-zinc-200";

function ChartPictures({ charts }: { charts: CodeChartData[] }) {
  const openImage = useOpenImage();
  return (
    <Box className="space-y-3">
      {charts.map((chart) => (
        <Box key={chart.id} className="space-y-2 rounded-lg p-3">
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
              height={1000}
              className="h-auto w-full rounded-lg"
            />
          </Press>
        </Box>
      ))}
    </Box>
  );
}

function DrawnCharts({ charts }: { charts: CodeChartData[] }) {
  return (
    <Box className="space-y-3">
      {charts.map(
        (chart) =>
          chart.chart_data && (
            <Box key={chart.id} className="space-y-2 rounded-lg p-3">
              {chart.title && (
                <Heading className={TITLE_CLASS}>{chart.title}</Heading>
              )}
              <Chart data={chart.chart_data} />
              {chart.description && (
                <Paragraph className="line-clamp-2 text-xs text-zinc-400">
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
export function CodeCharts({ charts }: { charts: CodeChartData[] }) {
  const pictures = charts.filter((chart) => chart.url?.trim());
  const drawn = charts.filter((chart) => chart.chart_data);
  if (drawn.length === 0) return <ChartPictures charts={pictures} />;
  return (
    <TabPanels
      aria-label="Chart view options"
      tabs={[
        {
          id: "static",
          label: `Static (${pictures.length})`,
          icon: <Image02Icon className="h-5 w-5" />,
          content: <ChartPictures charts={pictures} />,
        },
        {
          id: "dynamic",
          label: `Dynamic (${drawn.length})`,
          icon: <ChartIcon className="h-5 w-5" />,
          content: <DrawnCharts charts={drawn} />,
        },
      ]}
    />
  );
}
