import { useEffect, useState } from "react";
import { Download, Printer } from "lucide-react";

import EmptyState from "../components/ui/EmptyState";
import Notice from "../components/ui/Notice";
import PageHeader from "../components/ui/PageHeader";
import ScrollTable from "../components/ui/ScrollTable";
import Section from "../components/ui/Section";
import {
  buttonPrimary,
  buttonSecondary,
  focusRing,
  inputClass,
  labelClass,
  tableHead,
} from "../components/ui/styles";
import { getErrorMessage } from "../components/stock/format";
import { useLazyRows } from "../hooks/useLazyRows";
import {
  DATE_PRESETS,
  REPORTS,
  downloadCsv,
  fetchReport,
  formatCell,
  isNumeric,
  presetRange,
  printReport,
  type ReportKind,
  type ReportResponse,
} from "../lib/reportsApi";

/** Rows drawn first, and added each time the end of the table is reached.
 *  CSV and print always contain every row. */
const ROWS_PER_CHUNK = 100;
const NO_ROWS: ReportResponse["rows"] = [];

export default function Reports() {
  const [kind, setKind] = useState<ReportKind>("sales-summary");
  const [range, setRange] = useState(() => presetRange("today"));
  const [report, setReport] = useState<ReportResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [printing, setPrinting] = useState(false);

  const rangeValid = Boolean(range.start && range.end && range.start <= range.end);

  useEffect(() => {
    if (!rangeValid) return;

    const controller = new AbortController();
    setLoading(true);
    setError("");

    fetchReport(kind, range.start, range.end, controller.signal)
      .then((result) => {
        setReport(result);
        setLoading(false);
      })
      .catch((caught) => {
        if (controller.signal.aborted) return;
        setReport(null);
        setError(getErrorMessage(caught));
        setLoading(false);
      });

    return () => controller.abort();
  }, [kind, range.start, range.end, rangeValid]);

  const print = async () => {
    if (!report) return;
    setPrinting(true);
    setError("");
    try {
      await printReport(report);
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setPrinting(false);
    }
  };

  const lazy = useLazyRows(report?.rows ?? NO_ROWS, ROWS_PER_CHUNK);

  return (
    <div>
      <PageHeader
        title="Reports"
        description="Sales, payments, cashiers, voids, activity and stock movements. Download as CSV or print to PDF."
      />

      <div className="grid gap-6 lg:grid-cols-[14rem_minmax(0,1fr)]">
        <nav aria-label="Reports" className="flex flex-wrap gap-1.5 lg:flex-col lg:gap-1">
          {REPORTS.map((item) => (
            <button
              key={item.kind}
              type="button"
              onClick={() => setKind(item.kind)}
              aria-current={item.kind === kind ? "page" : undefined}
              className={`rounded-md px-3 py-2 text-left transition ${focusRing} ${
                item.kind === kind
                  ? "bg-ctp-surface0 text-ctp-text"
                  : "text-ctp-subtext1 hover:bg-ctp-surface0/60 hover:text-ctp-text"
              }`}
            >
              <span className="block text-sm font-medium">{item.label}</span>
              <span className="hidden text-xs text-ctp-subtext0 lg:block">{item.summary}</span>
            </button>
          ))}
        </nav>

        <div className="min-w-0 space-y-4">
          <div className="flex flex-wrap items-end gap-x-4 gap-y-3">
            <div>
              <label htmlFor="report-start" className={labelClass}>
                From
              </label>
              <input
                id="report-start"
                type="date"
                value={range.start}
                max={range.end || undefined}
                onChange={(event) => setRange((r) => ({ ...r, start: event.target.value }))}
                className={`${inputClass} mt-1`}
              />
            </div>
            <div>
              <label htmlFor="report-end" className={labelClass}>
                To
              </label>
              <input
                id="report-end"
                type="date"
                value={range.end}
                min={range.start || undefined}
                onChange={(event) => setRange((r) => ({ ...r, end: event.target.value }))}
                className={`${inputClass} mt-1`}
              />
            </div>
            <div className="flex flex-wrap gap-1.5">
              {DATE_PRESETS.map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => setRange(presetRange(preset.id))}
                  className={`${buttonSecondary} !px-2.5 !py-1 !text-xs`}
                >
                  {preset.label}
                </button>
              ))}
            </div>
          </div>

          {!rangeValid && (
            <Notice tone="warning" title="Choose a start date that is not after the end date." />
          )}
          {error && <Notice tone="danger" role="alert" title={error} />}
          {report?.truncated && (
            <Notice tone="warning" title={`Only the first ${report.row_limit.toLocaleString()} rows are included.`}>
              Choose a shorter date range to get the rest.
            </Notice>
          )}

          <Section
            title={report?.title ?? REPORTS.find((item) => item.kind === kind)?.label}
            description={report?.description}
            badge={report ? `${report.rows.length.toLocaleString()} rows` : undefined}
            actions={
              <>
                <button
                  type="button"
                  onClick={() => report && downloadCsv(report)}
                  disabled={!report || loading}
                  className={buttonSecondary}
                >
                  <Download size={14} aria-hidden="true" />
                  Download CSV
                </button>
                <button
                  type="button"
                  onClick={print}
                  disabled={!report || loading || printing}
                  className={buttonPrimary}
                >
                  <Printer size={14} aria-hidden="true" />
                  Print / PDF
                </button>
              </>
            }
            bodyClassName=""
          >
            {loading ? (
              <p className="py-8 text-center text-sm text-ctp-subtext0" role="status">
                Loading report…
              </p>
            ) : report && report.rows.length === 0 ? (
              <EmptyState title="No records in this range" description="Try a wider date range." />
            ) : report ? (
              <ScrollTable
                label={report.title}
                resetToken={lazy.version}
                shown={lazy.shown}
                total={lazy.total}
                onMore={lazy.loadMore}
                note=". The CSV and the printout contain all rows."
              >
                  <table className="min-w-full border-collapse">
                    <thead className="bg-ctp-mantle">
                      <tr>
                        {report.columns.map((column) => (
                          <th
                            key={column.key}
                            scope="col"
                            className={`${tableHead} whitespace-nowrap ${isNumeric(column.type) ? "!text-right" : ""}`}
                          >
                            {column.label}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-ctp-surface0">
                      {lazy.visible.map((row, index) => (
                        <tr key={index}>
                          {report.columns.map((column) => (
                            <td
                              key={column.key}
                              className={`px-3 py-2 text-sm text-ctp-text ${
                                isNumeric(column.type) ? "whitespace-nowrap text-right tabular-nums" : ""
                              }`}
                            >
                              {formatCell(row[column.key], column.type)}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                    {report.totals && (
                      <tfoot className="border-t-2 border-ctp-surface1 bg-ctp-mantle font-semibold">
                        <tr>
                          {report.columns.map((column) => (
                            <td
                              key={column.key}
                              className={`px-3 py-2 text-sm text-ctp-text ${
                                isNumeric(column.type) ? "whitespace-nowrap text-right tabular-nums" : ""
                              }`}
                            >
                              {formatCell(report.totals![column.key], column.type)}
                            </td>
                          ))}
                        </tr>
                      </tfoot>
                    )}
                  </table>
              </ScrollTable>
            ) : null}
          </Section>
        </div>
      </div>
    </div>
  );
}
