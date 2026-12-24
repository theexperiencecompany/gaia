import {
  Accordion,
  accordionVariants,
  Box,
  Heading,
  OptionToggle,
  Paragraph,
  Text,
  toneVariants,
} from "@card-kit";
import {
  CloudAngledRainIcon,
  CloudAngledZapIcon,
  CloudIcon,
  CloudLittleRainIcon,
  CloudSnowIcon,
  DropletIcon,
  FastWindIcon,
  Location01Icon,
  Moon02Icon,
  Sun03Icon,
  SunriseIcon,
  SunsetIcon,
  ThermometerWarmIcon,
  Tornado02Icon,
  VisionIcon,
} from "@icons";
import type React from "react";
import { useMemo, useState } from "react";
import type { DailyForecast, WeatherReport } from "../api/generated";
import {
  FIXED_LOCALE,
  formatTime as formatTimeOfDay,
  formatWeekday,
} from "../utils/dateUtils";
import { CloudFogIcon } from "./brand-icons";
import { WeatherDetailItem } from "./WeatherDetailItem";

const accordionStyles = accordionVariants({
  variant: "light",
  density: "compact",
});

interface WeatherCardProps {
  weatherData: WeatherReport;
}

// Helper function to convert timestamp to readable time, taking into account timezone
const formatTime = (timestamp: number, timezone: number): string => {
  const date = new Date((timestamp + timezone) * 1000);
  return formatTimeOfDay(date);
};

// Helper function to convert celsius to fahrenheit
const celsiusToFahrenheit = (celsius: number): number => {
  return (celsius * 9) / 5 + 32;
};

// Helper function to get day of week from date string
const getDayOfWeek = (dateStr: string): string => {
  const date = new Date(dateStr);
  return formatWeekday(date, "long", FIXED_LOCALE);
};

// Helper function to get weather icon component based on weather condition
const getWeatherIcon = (main: string, className: string = "", fill = "") => {
  switch (main.toLowerCase()) {
    case "thunderstorm":
      return <CloudAngledZapIcon className={className} color={fill} />;
    case "drizzle":
      return <CloudLittleRainIcon className={className} color={fill} />;
    case "rain":
      return <CloudAngledRainIcon className={className} color={fill} />;
    case "snow":
      return <CloudSnowIcon className={className} color={fill} />;
    case "haze":
      return <CloudIcon className={className} color={fill} />;
    case "mist":
    case "smoke":
    case "dust":
    case "sand":
    case "ash":
    case "squall":
      return <CloudFogIcon className={className} color={fill} />;
    case "fog":
      return <CloudIcon className={className} color={fill} />;
    case "tornado":
      return <Tornado02Icon className={className} color={fill} />;
    case "clear":
      return <Sun03Icon className={className} fill={fill} color={fill} />;
    case "clouds":
      return <CloudIcon className={className} color={"#E5E7EB"} />;
    default:
      return <CloudIcon className={className} color={"#E5E7EB"} />;
  }
};

interface WeatherTheme {
  name: string;
  icon: React.ReactNode;
  gradient: string;
  colorCode: string;
}

// Atmospheric conditions (weather codes 7xx) each have a distinct look.
const getAtmosphereTheme = (weatherId: number): WeatherTheme => {
  if (weatherId === 701) {
    // Mist
    return {
      name: "Mist",
      icon: (
        <CloudFogIcon className="h-16 w-16" fill="#D1D5DB" color="#D1D5DB" />
      ),
      gradient: "bg-linear-to-br from-slate-400/80 to-slate-500/80",
      colorCode: "#D1D5DB", // gray-300
    };
  } else if (weatherId === 711) {
    // Smoke
    return {
      name: "Smoke",
      icon: (
        <CloudFogIcon className="h-16 w-16" fill="#9CA3AF" color="#9CA3AF" />
      ),
      gradient: "bg-linear-to-br from-gray-500/80 to-gray-700/80",
      colorCode: "#9CA3AF", // gray-400
    };
  } else if (weatherId === 721) {
    // Haze
    return {
      name: "Haze",
      icon: <CloudIcon className="h-16 w-16" fill="#FDE68A" color="#FDE68A" />,
      gradient: "bg-linear-to-br from-amber-300/80 to-amber-500/80",
      colorCode: "#FDE68A", // amber-200
    };
  } else if (weatherId === 731 || weatherId === 761) {
    // Dust/Sand
    return {
      name: "Dust",
      icon: (
        <CloudFogIcon className="h-16 w-16" fill="#FEF08A" color="#FEF08A" />
      ),
      gradient: "bg-linear-to-br from-yellow-400/80 to-yellow-600/80",
      colorCode: "#FEF08A", // yellow-200
    };
  } else if (weatherId === 741) {
    // Fog
    return {
      name: "Fog",
      icon: <CloudIcon className="h-16 w-16" fill="#D1D5DB" color="#D1D5DB" />,
      gradient: "bg-linear-to-br from-gray-400/80 to-gray-600/80",
      colorCode: "#D1D5DB", // gray-300
    };
  } else if (weatherId === 751) {
    // Sand
    return {
      name: "Sand",
      icon: (
        <CloudFogIcon className="h-16 w-16" fill="#FDBA74" color="#FDBA74" />
      ),
      gradient: "bg-linear-to-br from-orange-300/80 to-orange-500/80",
      colorCode: "#FDBA74", // orange-300
    };
  } else if (weatherId === 762) {
    // Volcanic Ash
    return {
      name: "Volcanic Ash",
      icon: (
        <CloudFogIcon className="h-16 w-16" fill="#D4D4D8" color="#D4D4D8" />
      ),
      gradient: "bg-linear-to-br from-zinc-600/80 to-zinc-800/80",
      colorCode: "#D4D4D8", // zinc-300
    };
  } else if (weatherId === 771) {
    // Squall
    return {
      name: "Squall",
      icon: (
        <FastWindIcon className="h-16 w-16" fill="#93C5FD" color="#93C5FD" />
      ),
      gradient: "bg-linear-to-br from-blue-500/80 to-blue-700/80",
      colorCode: "#93C5FD", // blue-300
    };
  } else if (weatherId === 781) {
    // Tornado
    return {
      name: "Tornado",
      icon: (
        <Tornado02Icon className="h-16 w-16" fill="#CBD5E1" color="#CBD5E1" />
      ),
      gradient: "bg-linear-to-br from-slate-600/80 to-slate-900/80",
      colorCode: "#CBD5E1", // slate-300
    };
  } else {
    return {
      name: "Atmosphere",
      icon: (
        <CloudFogIcon className="h-16 w-16" fill="#D1D5DB" color="#D1D5DB" />
      ),
      gradient: "bg-linear-to-br from-slate-400/80 to-slate-600/80",
      colorCode: "#D1D5DB", // gray-300
    };
  }
};

// Map an OpenWeather condition code to the card's visual theme.
// Codes: https://openweathermap.org/weather-conditions
const getWeatherTheme = (weatherData: WeatherReport): WeatherTheme | null => {
  if (!weatherData?.weather?.[0]) return null;
  const weatherId = weatherData.weather[0].id;

  if (weatherId >= 200 && weatherId < 300) {
    return {
      name: "Thunderstorm",
      icon: (
        <CloudAngledZapIcon
          className="h-16 w-16"
          fill="#FCD34D"
          color="#FCD34D"
        />
      ),
      gradient: "bg-linear-to-br from-slate-800/80 to-purple-900/80",
      colorCode: "#FCD34D", // yellow-300
    };
  } else if (weatherId >= 300 && weatherId < 400) {
    return {
      name: "Drizzle",
      icon: (
        <CloudLittleRainIcon
          className="h-16 w-16"
          fill="#93C5FD"
          color="#93C5FD"
        />
      ),
      gradient: "bg-linear-to-br from-slate-700/80 to-blue-800/80",
      colorCode: "#93C5FD", // blue-300
    };
  } else if (weatherId >= 500 && weatherId < 600) {
    return {
      name: "Rain",
      icon: (
        <CloudAngledRainIcon
          className="h-16 w-16"
          fill="#60A5FA"
          color="#60A5FA"
        />
      ),
      gradient: "bg-linear-to-br from-slate-800/80 to-blue-900/80",
      colorCode: "#60A5FA", // blue-400
    };
  } else if (weatherId >= 600 && weatherId < 700) {
    return {
      name: "Snow",
      icon: (
        <CloudSnowIcon className="h-16 w-16" fill="#E0F2FE" color="#E0F2FE" />
      ),
      gradient: "bg-linear-to-br from-blue-100/80 to-indigo-300/80",
      colorCode: "#E0F2FE", // blue-100
    };
  } else if (weatherId >= 700 && weatherId < 800) {
    return getAtmosphereTheme(weatherId);
  } else if (weatherId === 800) {
    return {
      name: "Clear",
      icon: <Sun03Icon className="h-16 w-16" fill="#FBBF24" color="#FBBF24" />,
      gradient: "bg-linear-to-br from-yellow-500/80 to-orange-500/80",
      colorCode: "#FBBF24", // yellow-400
    };
  } else if (weatherId >= 801 && weatherId <= 802) {
    // Few/Scattered clouds
    return {
      name: "Partly Cloudy",
      icon: <CloudIcon className="h-16 w-16" fill="#E5E7EB" color="#E5E7EB" />,
      gradient: "bg-linear-to-br from-blue-400/80 to-blue-600/80",
      colorCode: "#E5E7EB", // gray-200
    };
  } else if (weatherId >= 803 && weatherId <= 804) {
    // Broken/Overcast clouds
    return {
      name: "Cloudy",
      icon: <CloudIcon className="h-16 w-16" fill="#E5E7EB" color="#E5E7EB" />,
      gradient: "bg-linear-to-br from-slate-500/80 to-slate-700/80",
      colorCode: "#E5E7EB", // gray-200
    };
  } else {
    return {
      name: "Unknown",
      icon: <CloudIcon className="h-16 w-16" fill="#E5E7EB" color="#E5E7EB" />,
      gradient: "bg-linear-to-br from-slate-500/80 to-slate-700/80",
      colorCode: "#E5E7EB", // gray-200
    };
  }
};

export const WeatherCard: React.FC<WeatherCardProps> = ({ weatherData }) => {
  const [useFahrenheit, setUseFahrenheit] = useState(false);

  // Determine the weather theme based on weather conditions
  const weatherTheme = useMemo(
    () => getWeatherTheme(weatherData),
    [weatherData],
  );

  if (!weatherTheme) {
    return <Box>Loading weather...</Box>;
  }

  const displayTemp = useFahrenheit
    ? Math.round(celsiusToFahrenheit(weatherData.main?.temp ?? 0))
    : Math.round(weatherData.main?.temp ?? 0);
  const displayFeelsLike = useFahrenheit
    ? Math.round(celsiusToFahrenheit(weatherData.main?.feels_like ?? 0))
    : Math.round(weatherData.main?.feels_like ?? 0);
  const sunriseTime = weatherData.sys?.sunrise
    ? formatTime(weatherData.sys.sunrise, weatherData.timezone ?? 0)
    : "N/A";
  const sunsetTime = weatherData.sys?.sunset
    ? formatTime(weatherData.sys.sunset, weatherData.timezone ?? 0)
    : "N/A";

  return (
    <Box
      className={`on-media w-full rounded-3xl sm:w-screen sm:max-w-md ${weatherTheme.gradient} relative overflow-hidden p-6 backdrop-blur-xs`}
    >
      <WeatherLocationHeader
        weatherData={weatherData}
        weatherTheme={weatherTheme}
        useFahrenheit={useFahrenheit}
        onUseFahrenheitChange={setUseFahrenheit}
      />

      <MainWeatherDisplay
        weatherTheme={weatherTheme}
        displayTemp={displayTemp}
        displayFeelsLike={displayFeelsLike}
        useFahrenheit={useFahrenheit}
        description={weatherData.weather?.[0].description}
      />

      {/* weather Details Accordion */}
      <Accordion
        className={accordionStyles.base({ className: "mt-2" })}
        allowsMultipleExpanded
        defaultExpandedKeys={["weekly-forecast"]}
      >
        {weatherData.forecast && weatherData.forecast.length > 0 ? (
          <Accordion.Item id="weekly-forecast">
            <Accordion.Heading>
              <Accordion.Trigger
                className={accordionStyles.trigger({
                  className: "cursor-pointer",
                })}
              >
                <Box className="flex items-center">
                  <Text className="text-sm font-normal text-ink-strong">
                    Weekly Forecast
                  </Text>
                </Box>
                <Accordion.Indicator
                  className={accordionStyles.indicator({
                    className: toneVariants({ tone: "strong" }),
                  })}
                />
              </Accordion.Trigger>
            </Accordion.Heading>
            <Accordion.Panel>
              <Box className={accordionStyles.content()}>
                <Box className="space-y-2 pb-2">
                  {weatherData.forecast.map((day) => (
                    <WeeklyForecastRow
                      key={`${day.temp_max}-${day.temp_min}`}
                      day={day}
                      useFahrenheit={useFahrenheit}
                      weatherTheme={weatherTheme}
                    />
                  ))}
                </Box>
              </Box>
            </Accordion.Panel>
          </Accordion.Item>
        ) : null}

        <Accordion.Item id="weather-details">
          <Accordion.Heading>
            <Accordion.Trigger
              className={accordionStyles.trigger({
                className: "cursor-pointer",
              })}
            >
              <Box className="flex items-center">
                <Text className="text-sm font-normal text-ink-strong">
                  Additional Information
                </Text>
              </Box>
              <Accordion.Indicator
                className={accordionStyles.indicator({
                  className: toneVariants({ tone: "strong" }),
                })}
              />
            </Accordion.Trigger>
          </Accordion.Heading>
          <Accordion.Panel>
            <Box className={accordionStyles.content()}>
              <WeatherDetailsGrid
                weatherData={weatherData}
                weatherTheme={weatherTheme}
                sunriseTime={sunriseTime}
                sunsetTime={sunsetTime}
              />
            </Box>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Box>
  );
};

interface WeatherLocationHeaderProps {
  weatherData: WeatherReport;
  weatherTheme: WeatherTheme;
  useFahrenheit: boolean;
  onUseFahrenheitChange: (value: boolean) => void;
}

function WeatherLocationHeader({
  weatherData,
  weatherTheme,
  useFahrenheit,
  onUseFahrenheitChange,
}: Readonly<WeatherLocationHeaderProps>) {
  return (
    <Box className="mb-3 flex items-start justify-between gap-4 sm:gap-10">
      <Box className="flex min-w-0 flex-1 items-start">
        <Location01Icon
          className="relative top-1 mr-2 h-5 w-5"
          color={"white"}
        />
        <Box>
          <Heading className="flex items-center text-xl font-semibold text-ink-strong">
            {weatherData.location.city}
            {weatherData.location.region
              ? `, ${weatherData.location.region}`
              : ""}
          </Heading>
          <Paragraph
            className="text-xs"
            style={{ color: weatherTheme.colorCode }}
          >
            {weatherData.location.country}
          </Paragraph>
        </Box>
      </Box>

      <Box className="flex items-center">
        <OptionToggle
          aria-label="Temperature settings"
          title="Temperature Unit"
          options={["°F", "°C"]}
          isSelected={useFahrenheit}
          onChange={onUseFahrenheitChange}
          className="flex h-8 w-8 items-center justify-center rounded-full bg-tint p-1 text-ink-strong hover:bg-gleam/20"
        >
          <ThermometerWarmIcon className="h-5 w-5" />
        </OptionToggle>
      </Box>
    </Box>
  );
}

interface MainWeatherDisplayProps {
  weatherTheme: WeatherTheme;
  displayTemp: number;
  displayFeelsLike: number;
  useFahrenheit: boolean;
  description: string | undefined;
}

function MainWeatherDisplay({
  weatherTheme,
  displayTemp,
  displayFeelsLike,
  useFahrenheit,
  description,
}: Readonly<MainWeatherDisplayProps>) {
  return (
    <Box className="mb-2 flex items-center justify-between gap-5">
      <Box className="flex items-center justify-center">
        {weatherTheme.icon}
      </Box>

      <Box>
        <Box className="flex items-baseline">
          <Text className="text-4xl font-semibold text-ink-strong">
            {displayTemp}°
          </Text>
          <Text className="ml-1 text-sm font-medium text-ink-body">
            {useFahrenheit ? "F" : "C"}
          </Text>
        </Box>
        <Paragraph
          className="text-xs"
          style={{
            color: weatherTheme.colorCode,
            filter: "brightness(1.3)",
          }}
        >
          Feels like: {displayFeelsLike}°
        </Paragraph>
      </Box>

      <Paragraph className="font-medium text-ink-strong capitalize">
        {description}
      </Paragraph>
    </Box>
  );
}

interface WeeklyForecastRowProps {
  day: DailyForecast;
  useFahrenheit: boolean;
  weatherTheme: WeatherTheme;
}

function WeeklyForecastRow({
  day,
  useFahrenheit,
  weatherTheme,
}: Readonly<WeeklyForecastRowProps>) {
  const dayTemp = useFahrenheit
    ? Math.round(celsiusToFahrenheit(day.temp_max))
    : Math.round(day.temp_max);
  const nightTemp = useFahrenheit
    ? Math.round(celsiusToFahrenheit(day.temp_min))
    : Math.round(day.temp_min);

  return (
    <Box className="flex items-center justify-start rounded-xl bg-scrim/15 px-2 py-1 text-on-dark">
      <Box className="flex w-full flex-1 items-center justify-start gap-2">
        <Box className="flex items-center justify-center">
          {getWeatherIcon(day.weather.main, "h-7 w-7", weatherTheme.colorCode)}
        </Box>
        <Box className="w-24">
          <Text className="font-semibold text-ink-strong">
            {getDayOfWeek(day.date)}
          </Text>
        </Box>
      </Box>

      <Box className="flex w-24 justify-end">
        <Box className="flex flex-row items-end gap-2">
          <Box className="flex items-center">
            <Sun03Icon
              className="mr-1.5 h-7 w-7"
              color="#FCD34D"
              fill="#FCD34D"
            />
            <Text className="w-8 font-medium text-ink-strong">{dayTemp}°</Text>
          </Box>
          <Box className="mt-1 flex items-center">
            <Moon02Icon
              className="mr-1.5 h-7 w-7"
              color="#93C5FD"
              fill="#93C5FD"
            />
            <Text className="w-8 text-ink-body">{nightTemp}°</Text>
          </Box>
        </Box>
      </Box>
    </Box>
  );
}

interface WeatherDetailsGridProps {
  weatherData: WeatherReport;
  weatherTheme: WeatherTheme;
  sunriseTime: string;
  sunsetTime: string;
}

function WeatherDetailsGrid({
  weatherData,
  weatherTheme,
  sunriseTime,
  sunsetTime,
}: Readonly<WeatherDetailsGridProps>) {
  return (
    <Box className="mt-2 grid grid-cols-3 gap-2">
      {[
        ...(weatherData.wind
          ? [
              {
                icon: (
                  <FastWindIcon
                    className="h-6 w-6"
                    color={weatherTheme.colorCode}
                  />
                ),
                label: "Wind",
                value: `${weatherData.wind.speed} m/s`,
                tooltipText: "Wind speed in meters per second",
              },
            ]
          : []),
        {
          icon: (
            <DropletIcon className="h-6 w-6" color={weatherTheme.colorCode} />
          ),
          label: "Humidity",
          value: `${weatherData.main?.humidity ?? 0}%`,
          tooltipText: "Amount of water vapor in the air",
        },
        ...(weatherData.visibility
          ? [
              {
                icon: (
                  <VisionIcon
                    className="h-6 w-6"
                    color={weatherTheme.colorCode}
                  />
                ),
                label: "Visibility",
                value: `${(weatherData.visibility / 1000).toFixed(1)} km`,
                tooltipText: "Maximum visibility distance",
              },
            ]
          : []),
        {
          icon: (
            <CloudIcon className="h-6 w-6" color={weatherTheme.colorCode} />
          ),
          label: "Pressure",
          value: `${weatherData.main?.pressure ?? 0} hPa`,
          tooltipText: "Atmospheric pressure in hectopascals",
        },
        {
          icon: (
            <SunriseIcon className="h-6 w-6" color={weatherTheme.colorCode} />
          ),
          label: "Sunrise",
          value: sunriseTime,
          tooltipText: "Time when the sun rises above the horizon",
        },
        {
          icon: (
            <SunsetIcon className="h-6 w-6" color={weatherTheme.colorCode} />
          ),
          label: "Sunset",
          value: sunsetTime,
          tooltipText: "Time when the sun disappears below the horizon",
        },
      ].map((detail) => (
        <WeatherDetailItem
          key={detail.value}
          icon={detail.icon}
          label={detail.label}
          value={detail.value}
          tooltipText={detail.tooltipText}
        />
      ))}
    </Box>
  );
}
