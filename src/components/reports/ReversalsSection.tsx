import { useEffect, useState } from "react";
import { ActivityIndicator, Pressable, Text, View } from "react-native";

import { fetchReversalReport } from "@/lib/analyticsApi";
import { getStatusPresentation } from "@/lib/saleStatus";
import { usePOSFormatting } from "@/hooks/usePOSFormatting";

import type { ReversalRecord, ReversalReport } from "@/types/analytics";
import type { ReportQuery } from "@/types/sale";

type Props = {
  query: ReportQuery;
  refreshToken: number;
};

const count = (value: number) => value.toLocaleString("en-PH");

function Stat({
  label,
  value,
  tone = "text-ctp-text",
  hint,
}: {
  label: string;
  value: string;
  tone?: string;
  hint?: string;
}) {
  return (
    <View className="min-w-[45%] flex-1 gap-1 rounded-md bg-ctp-base p-3">
      <Text className="text-xs font-inter-medium text-ctp-subtext0">{label}</Text>
      <Text className={`font-inter-semibold text-base ${tone}`}>{value}</Text>
      {hint ? <Text className="text-xs text-ctp-subtext0">{hint}</Text> : null}
    </View>
  );
}

function RecordRow({ record }: { record: ReversalRecord }) {
  const { formatCurrency } = usePOSFormatting();
  const status = getStatusPresentation(record.kind === "void" ? "voided" : "refunded");
  const when = new Date(record.created_at).toLocaleString("en-PH", {
    timeZone: "Asia/Manila",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });

  return (
    <View className="gap-1 rounded-md bg-ctp-base p-3">
      <View className="flex-row items-center justify-between gap-2">
        <Text className="flex-1 font-inter-semibold text-sm text-ctp-text" numberOfLines={1}>
          {record.transaction_code}
        </Text>
        <View className={`rounded-full px-2 py-0.5 ${status.style.split(" ")[0]}`}>
          <Text className={`text-xs font-inter-semibold ${status.style.split(" ")[1]}`}>
            {status.label}
          </Text>
        </View>
      </View>

      <Text className="text-xs text-ctp-subtext0">
        {when} · {record.reason}
        {record.restocked ? "" : " · not restocked"}
      </Text>

      <View className="flex-row justify-between pt-1">
        <Text className="text-xs text-ctp-subtext0">
          Amount {formatCurrency(record.amount)}
        </Text>
        <Text
          className={`text-xs font-inter-semibold ${
            record.total_loss === null ? "text-ctp-subtext0" : "text-ctp-red"
          }`}
        >
          {record.total_loss === null
            ? "Cost unknown"
            : `Loss ${formatCurrency(record.total_loss)}`}
        </Text>
      </View>
    </View>
  );
}

export default function ReversalsSection({ query, refreshToken }: Props) {
  const { formatCurrency } = usePOSFormatting();
  const [report, setReport] = useState<ReversalReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [showAll, setShowAll] = useState(false);

  useEffect(() => {
    const controller = new AbortController();

    setLoading(true);
    setError("");

    fetchReversalReport(query, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setReport(result);
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) {
          setError(cause instanceof Error ? cause.message : "The report could not be loaded.");
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [query, refreshToken]);

  const summary = report?.summary;
  const rate =
    report && report.completed_count + (summary?.count ?? 0) > 0
      ? ((summary?.count ?? 0) / (report.completed_count + (summary?.count ?? 0))) * 100
      : 0;
  const change = summary && report ? summary.count - report.previous.count : 0;
  const records = report ? (showAll ? report.recent : report.recent.slice(0, 5)) : [];

  return (
    <View className="gap-3 rounded-lg bg-ctp-mantle p-4">
      <View>
        <Text className="font-inter-semibold text-base text-ctp-text">
          Voids and Returns
        </Text>
        <Text className="mt-1 text-xs leading-5 text-ctp-subtext0">
          Reversed sales and what they cost the shop
        </Text>
      </View>

      {loading ? (
        <View className="items-center py-8">
          <ActivityIndicator />
        </View>
      ) : error ? (
        <Text className="py-4 text-center text-sm text-ctp-red">{error}</Text>
      ) : report && summary ? (
        summary.count === 0 ? (
          <Text className="py-6 text-center text-sm text-ctp-subtext0">
            No voided or refunded sales for this period.
          </Text>
        ) : (
          <>
            <View className="flex-row flex-wrap gap-2">
              <Stat
                label="Reversed sales"
                value={count(summary.count)}
                hint={`${count(summary.void_count)} void · ${count(summary.refund_count)} refund`}
              />
              <Stat
                label="Amount reversed"
                value={formatCurrency(summary.amount)}
                tone="text-ctp-red"
                hint={`${rate.toFixed(1)}% of sales`}
              />
              <Stat
                label="Profit lost"
                value={formatCurrency(summary.profit_lost)}
                tone="text-ctp-red"
                hint="Profit those sales would have earned"
              />
              <Stat
                label="Stock written off"
                value={formatCurrency(summary.stock_written_off)}
                tone={summary.stock_written_off > 0 ? "text-ctp-peach" : "text-ctp-text"}
                hint={`${count(summary.not_restocked_count)} not restocked`}
              />
            </View>

            <View className="flex-row items-center justify-between rounded-md bg-ctp-red/15 p-3">
              <Text className="font-inter-semibold text-sm text-ctp-text">Total loss</Text>
              <Text className="font-inter-bold text-base text-ctp-red">
                {formatCurrency(summary.total_loss)}
              </Text>
            </View>

            <Text className="text-xs text-ctp-subtext0">
              {change === 0
                ? "Same number of reversals as the previous period."
                : `${count(Math.abs(change))} ${change > 0 ? "more" : "fewer"} than the previous period (${count(report.previous.count)}).`}
              {summary.uncosted_count > 0
                ? ` ${count(summary.uncosted_count)} sale${summary.uncosted_count === 1 ? "" : "s"} had no saved cost and ${summary.uncosted_count === 1 ? "is" : "are"} left out of the profit figures.`
                : ""}
            </Text>

            <View className="gap-2">
              <Text className="font-inter-semibold text-sm text-ctp-text">By reason</Text>
              {report.by_reason.map((row) => (
                <View key={row.reason} className="flex-row items-center justify-between gap-2">
                  <Text className="flex-1 text-sm text-ctp-subtext0" numberOfLines={1}>
                    {row.label} · {count(row.count)}
                  </Text>
                  <Text className="text-sm font-inter-medium text-ctp-text">
                    {formatCurrency(row.amount)}
                  </Text>
                </View>
              ))}
            </View>

            <View className="gap-2">
              <Text className="font-inter-semibold text-sm text-ctp-text">Recent</Text>
              {records.map((record) => (
                <RecordRow key={record.transaction_code} record={record} />
              ))}

              {report.recent.length > 5 ? (
                <Pressable
                  onPress={() => setShowAll((value) => !value)}
                  className="self-center rounded-md bg-ctp-surface0 px-4 py-2"
                >
                  <Text className="font-inter-semibold text-xs text-ctp-text">
                    {showAll ? "Show less" : `Show all ${count(report.recent.length)}`}
                  </Text>
                </Pressable>
              ) : null}
            </View>
          </>
        )
      ) : null}
    </View>
  );
}
