import type { ChartData } from "@shared/chat";
import { useEffect, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import {
  type ChartConfig,
  ChartContainer,
  ChartTooltip,
  ChartTooltipContent,
} from "@/components/ui/chart";
import {
  loadRecharts,
  type RechartsModule,
} from "@/components/ui/chart-loader";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";

const createChartConfig = (yLabel: string): ChartConfig => ({
  value: {
    label: yLabel || "Value",
    color: "var(--color-accent)",
  },
});

const transformChartData = (
  elements: Array<{ label: string; value: number; group: string }>,
) =>
  elements.map((element) => ({
    name: element.label,
    value: element.value,
    group: element.group,
  }));

/** A chart drawn from its numbers. recharts is heavy and rarely needed, so it loads on demand. */
export function Chart({ data: chart_data }: Readonly<{ data: ChartData }>) {
  const [Recharts, setRecharts] = useState<RechartsModule | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoadFailed(false);
    loadRecharts()
      .then((loaded) => {
        if (!cancelled) setRecharts(loaded);
      })
      .catch((error: unknown) => {
        console.error("Failed to load chart library:", error);
        if (!cancelled) setLoadFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [loadAttempt]);

  if (!Recharts) {
    if (loadFailed) {
      // Same box as the spinner state so the card doesn't jump when swapping.
      return (
        <div className="flex h-64 w-full flex-col items-center justify-center gap-2 rounded-lg bg-inset">
          <p className="text-xs text-ink-faint">Chart failed to load.</p>
          <GaiaButton
            size="sm"
            variant="default-soft"
            onPress={() => setLoadAttempt((attempt) => attempt + 1)}
          >
            Retry
          </GaiaButton>
        </div>
      );
    }
    return (
      <div className="flex h-64 w-full items-center justify-center rounded-lg bg-inset">
        <MascotSpinner size="inline" />
      </div>
    );
  }

  const {
    Bar,
    BarChart,
    CartesianGrid,
    Line,
    LineChart,
    Pie,
    PieChart,
    XAxis,
    YAxis,
  } = Recharts;

  const chartConfig = createChartConfig(chart_data.y_label);
  const data = transformChartData(chart_data.elements);

  const renderChart = () => {
    const commonProps = { data, config: chartConfig, className: "h-64 w-full" };

    switch (chart_data.type) {
      case "bar":
        return (
          <ChartContainer {...commonProps}>
            <BarChart data={data}>
              <CartesianGrid strokeDasharray="3 3" />
              <XAxis dataKey="name" />
              <YAxis />
              <ChartTooltip content={<ChartTooltipContent />} />
              <Bar dataKey="value" fill="var(--color-value)" />
            </BarChart>
          </ChartContainer>
        );
      case "line":
        return (
          <ChartContainer {...commonProps}>
            <LineChart data={data}>
              <CartesianGrid strokeDasharray="3 3" />
              <XAxis dataKey="name" />
              <YAxis />
              <ChartTooltip content={<ChartTooltipContent />} />
              <Line
                type="monotone"
                dataKey="value"
                stroke="var(--color-value)"
              />
            </LineChart>
          </ChartContainer>
        );
      case "pie":
        return (
          <ChartContainer {...commonProps}>
            <PieChart>
              <Pie
                data={data}
                dataKey="value"
                nameKey="name"
                cx="50%"
                cy="50%"
                outerRadius={80}
                fill="var(--color-value)"
              />
              <ChartTooltip content={<ChartTooltipContent />} />
            </PieChart>
          </ChartContainer>
        );
      default:
        return (
          <div className="flex h-64 w-full items-center justify-center rounded-lg bg-inset">
            <p className="text-sm text-ink-faint">Unsupported chart type</p>
          </div>
        );
    }
  };

  return <div className="w-full">{renderChart()}</div>;
}
