
import { useScrollToTop } from "@/hooks/useScrollToTop";
import ScrollToTopButton from "@/components/ScrollToTopButton";
import { useCallback, useMemo, useState } from "react";
import {
  View,
  Text,
  Pressable,
  ScrollView,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { router, useFocusEffect } from "expo-router";
import { useColorScheme } from "nativewind";

import ChevronLeft from "lucide-react-native/icons/chevron-left";
import Download from "lucide-react-native/icons/download";
import Funnel from "lucide-react-native/icons/funnel";

import { styledIcon } from "@/components/StyledIcon";
import SalesTrendChart from "@/components/SalesTrendChart";
import TopCategoriesChart from "@/components/TopCategoriesChart";
import BusinessAnalyticsSection from "@/components/reports/BusinessAnalyticsSection";
import ReversalsSection from "@/components/reports/ReversalsSection";
import ProductThumbnail from "@/components/reports/ProductThumbnail";
import DateRangeSheet from "@/components/reports/DateRangeSheet";
import ExportReportSheet from "@/components/reports/ExportReportSheet";
import {
  addDays,
  formatDayCount,
  formatRangeLabel,
  todayInReportZone,
  type DateRange,
} from "@/lib/dateRange";

import {
  fetchProductSalesReport,
  fetchSalesReport,
} from "@/lib/salesApi";

import { usePOSFormatting } from "@/hooks/usePOSFormatting";

import type {
  ProductSalesReport,
  ReportPeriod,
  ReportQuery,
  SalesReportResponse,
} from "@/types/sale";
import { useBackNavigation } from "@/hooks/useBackNavigation";

const StyledChevronLeft = styledIcon(ChevronLeft);
const StyledDownload = styledIcon(Download);
const StyledFunnel = styledIcon(Funnel);

const options = [
  { label: "Daily", value: "daily" },
  { label: "Weekly", value: "weekly" },
  { label: "Monthly", value: "monthly" },
  { label: "Yearly", value: "yearly" },
  { label: "Custom range…", value: "custom" },
] as const;

const number = (value: number) => value.toLocaleString("en-PH");

const periodLabels: Record<
  ReportPeriod,
  { current: string; previous: string }
> = {
  daily: {
    current: "Today",
    previous: "Yesterday",
  },
  weekly: {
    current: "This Week",
    previous: "Last Week",
  },
  monthly: {
    current: "This Month",
    previous: "Last Month",
  },
  yearly: {
    current: "This Year",
    previous: "Last Year",
  },
  custom: {
    current: "Selected",
    previous: "Previous",
  },
};

/** "Nov 21 – Dec 20, 2026 · 30 days" from a report's [start, end) dates. */
function describeWindow(start: string, endExclusive: string) {
  const end = addDays(endExclusive, -1);
  return `${formatRangeLabel(start, end)} · ${formatDayCount(start, end)}`;
}

function getErrorMessage(error: unknown) {
  return error instanceof Error
    ? error.message
    : "The report could not be loaded.";
}

function ComparisonCard({
  title,
  lifetimeTotal,
  current,
  previous,
  period,
  format,
}: {
  title: string;
  lifetimeTotal: number;
  current: number;
  previous: number;
  period: ReportPeriod;
  format: (value: number) => string;
}) {
  const maxValue = Math.max(current, previous, 1);

  const change =
    previous === 0
      ? current > 0
        ? null
        : 0
      : ((current - previous) / previous) * 100;

  const positive = change === null ? true : change >= 0;
  const labels = periodLabels[period];

  return (
    <View className="gap-3 rounded-md bg-ctp-mantle p-3">
      <View className="flex-row justify-between gap-3">
        <Text className="flex-1 font-inter-semibold text-ctp-text">
          {title}
        </Text>

        <Text className="font-inter-semibold text-ctp-text">
          {format(lifetimeTotal)}
        </Text>
      </View>

      <View className="gap-3">
        <View className="flex-row items-center gap-2">
          <Text className="w-[90px] text-xs font-inter-medium text-ctp-subtext0">
            {labels.current}
          </Text>

          <View className="h-3 flex-1 overflow-hidden rounded-full bg-ctp-surface0">
            <View
              className="h-3 rounded-full bg-ctp-blue"
              style={{ width: `${(current / maxValue) * 100}%` }}
            />
          </View>

          <Text className="w-[75px] text-right text-xs text-ctp-text">
            {format(current)}
          </Text>
        </View>

        <View className="flex-row items-center gap-2">
          <Text className="w-[90px] text-xs font-inter-medium text-ctp-subtext0">
            {labels.previous}
          </Text>

          <View className="h-3 flex-1 overflow-hidden rounded-full bg-ctp-surface0">
            <View
              className="h-3 rounded-full bg-ctp-overlay0"
              style={{ width: `${(previous / maxValue) * 100}%` }}
            />
          </View>

          <Text className="w-[75px] text-right text-xs text-ctp-text">
            {format(previous)}
          </Text>
        </View>
      </View>

      <View
        className={`self-start rounded-2xl border px-3 py-1 ${positive
            ? "border-ctp-green/50 bg-ctp-green/15"
            : "border-ctp-red/50 bg-ctp-red/15"
          }`}
      >
        <Text
          className={`text-sm font-inter-semibold ${positive ? "text-ctp-green" : "text-ctp-red"
            }`}
        >
          {change === null
            ? "No previous-period baseline"
            : `${change >= 0 ? "+" : ""}${change.toFixed(1)}% vs previous period`}
        </Text>
      </View>
    </View>
  );
}

export default function Reports() {
  const { canGoBack, goBack } = useBackNavigation();
  const { attach: attachTop, onScroll: onTopScroll, scrollEventThrottle: topScrollThrottle, visible: topVisible, scrollToTop: goToTop, setVisible: setTopVisible } = useScrollToTop();
  const { colorScheme } = useColorScheme();
  const isDark = colorScheme === "dark";
  const { formatCurrency } = usePOSFormatting();

  const [selected, setSelected] = useState<"sale" | "product">("sale");
  const [open, setOpen] = useState<string | null>(null);
  const [period, setPeriod] = useState<ReportPeriod>("monthly");
  const [customRange, setCustomRange] = useState<DateRange | null>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [refreshCount, setRefreshCount] = useState(0);

  const [salesReport, setSalesReport] =
    useState<SalesReportResponse | null>(null);

  const [productReport, setProductReport] =
    useState<ProductSalesReport | null>(null);

  const [salesLoading, setSalesLoading] = useState(true);
  const [productsLoading, setProductsLoading] = useState(true);

  const [salesError, setSalesError] = useState("");
  const [exportOpen, setExportOpen] = useState(false);
  const [productsError, setProductsError] = useState("");

  // What every report on this screen is asked for. A custom range sends its
  // two dates; the other periods mean "the current one".
  const query = useMemo<ReportQuery>(
    () =>
      period === "custom" && customRange
        ? { period, start: customRange.start, end: customRange.end }
        : { period: period === "custom" ? "monthly" : period },
    [period, customRange],
  );

  useFocusEffect(
    useCallback(() => {
      const controller = new AbortController();

      setSalesLoading(true);
      setProductsLoading(true);
      setSalesError("");
      setProductsError("");

      void fetchSalesReport(query, controller.signal)
        .then((report) => {
          if (!controller.signal.aborted) {
            setSalesReport(report);
          }
        })
        .catch((error: unknown) => {
          if (!controller.signal.aborted) {
            setSalesError(getErrorMessage(error));
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) {
            setSalesLoading(false);
          }
        });

      void fetchProductSalesReport(
        5,
        controller.signal,
        query,
      )
        .then((report) => {
          if (!controller.signal.aborted) {
            setProductReport(report);
          }
        })
        .catch((error: unknown) => {
          if (!controller.signal.aborted) {
            setProductsError(getErrorMessage(error));
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) {
            setProductsLoading(false);
          }
        });

      return () => controller.abort();
    }, [query, refreshCount]),
  );

  const selectedLabel =
    query.period === "custom" && query.start && query.end
      ? formatRangeLabel(query.start, query.end)
      : (options.find((option) => option.value === query.period)?.label ??
        "Monthly");

  const refreshReports = () => {
    setOpen(null);
    setRefreshCount((value) => value + 1);
  };

  const handleExport = () => {
    setOpen(null);
    setExportOpen(true);
  };

  const renderPeriodSelector = () => (
    <View className="relative z-20">
      <Pressable
        onPress={() =>
          setOpen(open === "period" ? null : "period")
        }
        accessibilityRole="button"
        accessibilityLabel={`Selected period: ${selectedLabel}`}
        className={`h-11 flex-row items-center justify-between gap-2 rounded-md border border-ctp-surface0 bg-ctp-mantle px-3 ${query.period === "custom" ? "max-w-[190px] shrink" : "w-[130px]"}`}
      >
        <Text
          numberOfLines={1}
          className={`shrink font-inter-medium text-ctp-text ${query.period === "custom" ? "text-xs" : ""}`}
        >
          {selectedLabel}
        </Text>

        <Text className="text-ctp-subtext0">▼</Text>
      </Pressable>

      {open === "period" ? (
        <View className="absolute right-0 top-12 z-50 w-[170px] rounded-xl border border-ctp-surface0 bg-ctp-mantle p-1">
          {options.map((option) => (
            <Pressable
              key={option.value}
              onPress={() => {
                setOpen(null);

                if (option.value === "custom") {
                  setPickerOpen(true);
                } else {
                  setPeriod(option.value);
                }
              }}
              accessibilityRole="button"
              className={`rounded-lg px-3 py-3 ${option.value === "custom" ? "mt-1 border-t border-ctp-surface0" : ""}`}
            >
              <Text className="font-inter-medium text-ctp-text">
                {option.label}
              </Text>
            </Pressable>
          ))}
        </View>
      ) : null}
    </View>
  );

  return (
    <SafeAreaView className="flex-1 bg-ctp-base">
      <View className="flex-1 px-5 pt-7">
        <View className="mb-5 flex-row items-center justify-between">
          {canGoBack ? (
            <Pressable
              onPress={goBack}
              accessibilityRole="button"
              accessibilityLabel="Go back"
              className="h-8 w-8 items-center justify-center"
            >
              <StyledChevronLeft
                size={22}
                className="text-ctp-text"
              />
            </Pressable>
          ) : (
            <View className="h-8 w-8" />
          )}

          <Text className="font-inter-semibold text-lg text-ctp-text">
            Reports
          </Text>

          <Pressable
            onPress={handleExport}
            accessibilityRole="button"
            accessibilityLabel="Export sales report"
            className="h-8 w-8 items-center justify-center"
          >
            <StyledDownload
              size={22}
              className="text-ctp-text"
            />
          </Pressable>
        </View>

        <View className="flex-row justify-center gap-4 rounded-md border border-ctp-surface0 bg-ctp-mantle p-2">
          {(["sale", "product"] as const).map((tab) => (
            <Pressable
              key={tab}
              onPress={() => {
                setSelected(tab);
                setOpen(null);
                setTopVisible(false);
              }}
              className={`flex-1 items-center justify-center rounded-md py-4 ${selected === tab ? "bg-ctp-blue" : "bg-ctp-mantle"
                }`}
            >
              <Text
                className={`font-inter-medium text-base ${selected === tab
                    ? "text-ctp-crust"
                    : "text-ctp-text"
                  }`}
              >
                {tab === "sale" ? "Sale" : "Product"}
              </Text>
            </Pressable>
          ))}
        </View>

        {(() => {
          const span =
            selected === "sale"
              ? salesReport && salesReport.period === query.period
                ? { start: salesReport.period_start, end: salesReport.period_end_exclusive, previousStart: salesReport.previous_period_start, previousEnd: salesReport.previous_period_end_exclusive }
                : null
              : productReport?.period === query.period && productReport.period_start && productReport.period_end_exclusive
                ? { start: productReport.period_start, end: productReport.period_end_exclusive, previousStart: null, previousEnd: null }
                : null;

          if (!span) return null;

          return (
            <View className="mt-3" accessibilityLiveRegion="polite">
              <Text className="font-inter-semibold text-xs text-ctp-text">
                {describeWindow(span.start, span.end)}
              </Text>
              {span.previousStart && span.previousEnd ? (
                <Text className="mt-0.5 font-inter-regular text-xs text-ctp-subtext0">
                  Compared with {formatRangeLabel(span.previousStart, addDays(span.previousEnd, -1))}
                </Text>
              ) : null}
            </View>
          );
        })()}

        <View className="flex-1">
          {selected === "sale" ? (
            <ScrollView
              ref={attachTop}
              onScroll={onTopScroll}
              scrollEventThrottle={topScrollThrottle}
              showsVerticalScrollIndicator={false}
              contentContainerClassName="gap-4 pt-5 pb-24"
            >
              {/* z-10 on the card and its header: on web every View is its own
                  stacking layer, so the period menu (z-50) was drawn under
                  the chart and the next card. */}
              <View className="z-10 rounded-lg bg-ctp-mantle p-3">
                <View className="z-10 flex-row items-center justify-between pb-4">
                  <Text className="font-inter-semibold text-lg text-ctp-text">
                    Sales Trend
                  </Text>

                  {renderPeriodSelector()}
                </View>

                {salesLoading ? (
                  <View className="items-center justify-center py-12">
                    <Text className="font-inter-medium text-sm text-ctp-subtext0">
                      Loading sales trend...
                    </Text>
                  </View>
                ) : salesError ? (
                  <View className="gap-3 py-6">
                    <Text className="text-center font-inter-medium text-sm text-ctp-red">
                      {salesError}
                    </Text>

                    <Pressable
                      onPress={refreshReports}
                      className="self-center rounded-md bg-ctp-surface0 px-4 py-2"
                    >
                      <Text className="font-inter-semibold text-sm text-ctp-text">
                        Retry
                      </Text>
                    </Pressable>
                  </View>
                ) : salesReport ? (
                  <SalesTrendChart
                    report={salesReport}
                    isDark={isDark}
                  />
                ) : null}
              </View>

              {salesLoading ? (
                <View className="rounded-lg bg-ctp-mantle p-4">
                  <Text className="text-sm font-inter-medium text-ctp-subtext0">
                    Loading sales summaries...
                  </Text>
                </View>
              ) : salesError ? null : salesReport ? (
                <>
                  {salesReport.lifetime.transactions === 0 ? (
                    <View className="gap-1 rounded-lg bg-ctp-mantle p-4">
                      <Text className="font-inter-semibold text-base text-ctp-text">
                        No sales recorded yet
                      </Text>

                      <Text className="text-sm leading-5 text-ctp-subtext0">
                        Complete a checkout to save a transaction and
                        populate these reports. Existing product records
                        are not counted as historical sales.
                      </Text>
                    </View>
                  ) : null}

                  <ComparisonCard
                    title="Total Sales"
                    lifetimeTotal={salesReport.lifetime.sales}
                    current={salesReport.current.sales}
                    previous={salesReport.previous.sales}
                    period={query.period}
                    format={formatCurrency}
                  />

                  <ComparisonCard
                    title="Total Transactions"
                    lifetimeTotal={salesReport.lifetime.transactions}
                    current={salesReport.current.transactions}
                    previous={salesReport.previous.transactions}
                    period={query.period}
                    format={number}
                  />

                  <ComparisonCard
                    title="Total Items Sold"
                    lifetimeTotal={salesReport.lifetime.items}
                    current={salesReport.current.items}
                    previous={salesReport.previous.items}
                    period={query.period}
                    format={number}
                  />
                </>
              ) : null}

              <BusinessAnalyticsSection
                query={query}
                refreshToken={refreshCount}
              />

              <ReversalsSection
                query={query}
                refreshToken={refreshCount}
              />
            </ScrollView>
          ) : (
            <ScrollView
              ref={attachTop}
              onScroll={onTopScroll}
              scrollEventThrottle={topScrollThrottle}
              showsVerticalScrollIndicator={false}
              contentContainerClassName="gap-4 pt-5 pb-24"
            >
              {/* z-10 on the card and its header: on web every View is its own
                  stacking layer, so the period menu (z-50) was drawn under
                  the chart and the next card. */}
              <View className="z-10 rounded-lg bg-ctp-mantle p-3">
                <View className="z-10 flex-row items-center justify-between pb-4">
                  <Text className="font-inter-semibold text-lg text-ctp-text">
                    Top Categories
                  </Text>

                  {renderPeriodSelector()}
                </View>

                {productsLoading ? (
                  <View className="items-center justify-center py-12">
                    <Text className="font-inter-medium text-sm text-ctp-subtext0">
                      Loading category sales...
                    </Text>
                  </View>
                ) : productsError ? (
                  <View className="gap-3 py-6">
                    <Text className="text-center font-inter-medium text-sm text-ctp-red">
                      {productsError}
                    </Text>

                    <Pressable
                      onPress={refreshReports}
                      className="self-center rounded-md bg-ctp-surface0 px-4 py-2"
                    >
                      <Text className="font-inter-semibold text-sm text-ctp-text">
                        Retry
                      </Text>
                    </Pressable>
                  </View>
                ) : productReport ? (
                  <TopCategoriesChart
                    report={productReport}
                    isDark={isDark}
                  />
                ) : null}
              </View>

              <View className="rounded-lg bg-ctp-mantle p-3">
                <View className="flex-row items-center justify-between pb-2">
                  <View>
                    <Text className="font-inter-semibold text-lg text-ctp-text">
                      Top Products
                    </Text>

                    <Text className="mt-1 text-xs font-inter-medium text-ctp-subtext0">
                      {selectedLabel} by units sold
                    </Text>
                  </View>

                  <View className="flex-row items-center gap-3">
                    <View className="h-7 w-7 items-center justify-center rounded-md bg-ctp-surface0">
                      <StyledFunnel
                        size={14}
                        className="text-ctp-text"
                      />
                    </View>

                    <Pressable
                      onPress={() =>
                        router.push({
                          pathname: "/product-performance",
                          params: {
                            period: query.period,
                            ...(query.start && query.end
                              ? { start: query.start, end: query.end }
                              : {}),
                          },
                        })
                      }
                      className="rounded-md bg-ctp-surface0 px-2 py-2"
                    >
                      <Text className="font-inter-bold text-xs text-ctp-text">
                        View All
                      </Text>
                    </Pressable>
                  </View>
                </View>

                {productsLoading ? (
                  <Text className="py-6 text-center text-sm text-ctp-subtext0">
                    Loading product sales...
                  </Text>
                ) : productsError ? (
                  <View className="gap-3 py-4">
                    <Text className="text-center text-sm text-ctp-red">
                      {productsError}
                    </Text>

                    <Pressable
                      onPress={refreshReports}
                      className="self-center rounded-md bg-ctp-surface0 px-4 py-2"
                    >
                      <Text className="font-inter-semibold text-sm text-ctp-text">
                        Retry
                      </Text>
                    </Pressable>
                  </View>
                ) : productReport &&
                  productReport.top_products.length > 0 ? (
                  productReport.top_products.map((product, index) => (
                    <View
                      key={
                        product.product_id ??
                        `history-${product.sku ?? product.name}`
                      }
                      className={`m-2 flex-row rounded-lg border-[1.5px] bg-ctp-base ${index === 0
                          ? "border-ctp-yellow"
                          : index === 1
                            ? "border-ctp-rosewater/60"
                            : index === 2
                              ? "border-ctp-peach/90"
                              : "border-transparent"
                        }`}
                      style={{
                        boxShadow: "0px 0px 8px 2px rgba(0, 0, 0, 0.05)",
                      }}
                    >
                      <ProductThumbnail product={product} fallback={`#${index + 1}`} />

                      <View className="mx-1 my-3 flex-1 justify-between">
                        <Text
                          numberOfLines={2}
                          className="font-inter-semibold text-base text-ctp-text"
                        >
                          {product.name}
                        </Text>

                        <Text
                          numberOfLines={1}
                          className="text-xs font-inter-medium text-ctp-subtext0"
                        >
                          {product.category}
                          {product.archived
                            ? " · Archived"
                            : product.deleted
                              ? " · Removed"
                              : ""}
                        </Text>
                      </View>

                      <View className="mr-3 my-3 items-end justify-between">
                        <Text className="font-inter-semibold text-sm text-ctp-text">
                          {number(product.units_sold)} pcs
                        </Text>

                        <Text className="text-right text-xs font-inter-medium text-ctp-subtext0">
                          {formatCurrency(product.revenue)}
                        </Text>
                      </View>
                    </View>
                  ))
                ) : productReport ? (
                  <View className="items-center py-8">
                    <Text className="text-center font-inter-medium text-sm text-ctp-subtext0">
                      No completed product sales for this period.
                    </Text>
                  </View>
                ) : null}
              </View>
            </ScrollView>
          )}
        </View>
      </View>

      <ExportReportSheet
        visible={exportOpen}
        query={query}
        rangeLabel={
          salesReport && salesReport.period === query.period
            ? describeWindow(salesReport.period_start, salesReport.period_end_exclusive)
            : null
        }
        onClose={() => setExportOpen(false)}
      />

      <DateRangeSheet
        visible={pickerOpen}
        value={customRange}
        today={todayInReportZone()}
        onClose={() => setPickerOpen(false)}
        onApply={(range) => {
          setCustomRange(range);
          setPeriod("custom");
          setPickerOpen(false);
        }}
      />
          <ScrollToTopButton visible={topVisible} onPress={goToTop} />
    </SafeAreaView>
  );
}
