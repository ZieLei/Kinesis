// Back-office reports: fetching, display formatting, CSV export and printing.
// The server returns every report in one shape (see backend/admin_report_routes.py).

import { apiRequest } from "./api";

export type ReportKind =
  | "sales-summary"
  | "transactions"
  | "payments"
  | "cashiers"
  | "reversals"
  | "activity"
  | "stock-movements";

export type ReportColumnType = "text" | "date" | "datetime" | "int" | "money" | "percent";

export type ReportColumn = { key: string; label: string; type: ReportColumnType };

export type ReportCell = string | number | null | undefined;

export type ReportRow = Record<string, ReportCell>;

export type ReportResponse = {
  kind: ReportKind;
  title: string;
  description: string;
  start: string;
  end: string;
  timezone: string;
  generated_at: string;
  columns: ReportColumn[];
  rows: ReportRow[];
  totals: ReportRow | null;
  truncated: boolean;
  row_limit: number;
};

export const REPORTS: ReadonlyArray<{ kind: ReportKind; label: string; summary: string }> = [
  { kind: "sales-summary", label: "Sales summary", summary: "Totals per day" },
  { kind: "transactions", label: "Transaction journal", summary: "Every sale" },
  { kind: "payments", label: "Payment breakdown", summary: "Cash, GCash and others" },
  { kind: "cashiers", label: "Cashier performance", summary: "Sales per cashier" },
  { kind: "reversals", label: "Voids and refunds", summary: "Who, why, authorized by" },
  { kind: "activity", label: "Activity log", summary: "Logins, edits, events" },
  { kind: "stock-movements", label: "Stock movements", summary: "Received and adjusted" },
];

export function fetchReport(
  kind: ReportKind,
  start: string,
  end: string,
  signal?: AbortSignal,
): Promise<ReportResponse> {
  const query = new URLSearchParams({ start, end });
  return apiRequest<ReportResponse>(`/api/admin/reports/${kind}?${query}`, { signal });
}

// --------------------------------------------------
// Dates (the business timezone, not the browser's)
// --------------------------------------------------

const TIME_ZONE = "Asia/Manila";

/** 'YYYY-MM-DD' for a moment, in the business timezone. */
function localDate(value: Date): string {
  return value.toLocaleDateString("en-CA", { timeZone: TIME_ZONE });
}

function shift(isoDate: string, days: number): string {
  const date = new Date(`${isoDate}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

export type DatePreset = "today" | "yesterday" | "7days" | "month" | "lastMonth";

export const DATE_PRESETS: ReadonlyArray<{ id: DatePreset; label: string }> = [
  { id: "today", label: "Today" },
  { id: "yesterday", label: "Yesterday" },
  { id: "7days", label: "Last 7 days" },
  { id: "month", label: "This month" },
  { id: "lastMonth", label: "Last month" },
];

export function presetRange(preset: DatePreset, now = new Date()): { start: string; end: string } {
  const today = localDate(now);

  switch (preset) {
    case "today":
      return { start: today, end: today };
    case "yesterday":
      return { start: shift(today, -1), end: shift(today, -1) };
    case "7days":
      return { start: shift(today, -6), end: today };
    case "month":
      return { start: `${today.slice(0, 8)}01`, end: today };
    case "lastMonth": {
      const firstOfMonth = `${today.slice(0, 8)}01`;
      const lastDay = shift(firstOfMonth, -1);
      return { start: `${lastDay.slice(0, 8)}01`, end: lastDay };
    }
  }
}

// --------------------------------------------------
// Display
// --------------------------------------------------

const money = new Intl.NumberFormat("en-PH", { style: "currency", currency: "PHP" });
const integer = new Intl.NumberFormat("en-PH");

export function formatCell(value: ReportCell, type: ReportColumnType): string {
  if (value === null || value === undefined || value === "") return "";
  if (typeof value === "string") return value;

  switch (type) {
    case "money":
      return money.format(value);
    case "percent":
      return `${value.toFixed(1)}%`;
    case "int":
      return integer.format(value);
    default:
      return String(value);
  }
}

export function isNumeric(type: ReportColumnType): boolean {
  return type === "int" || type === "money" || type === "percent";
}

// --------------------------------------------------
// CSV
// --------------------------------------------------

/**
 * Text that starts with = + - @ (or a tab / carriage return) is run as a
 * formula by Excel and Sheets. Product names, notes and activity summaries
 * are typed by people, so such cells get a leading apostrophe.
 */
function csvText(value: string): string {
  const safe = /^[=+\-@\t\r]/.test(value) ? `'${value}` : value;
  return /[",\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

function csvCell(value: ReportCell, type: ReportColumnType): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "number") return type === "money" ? value.toFixed(2) : String(value);
  return csvText(value);
}

export function reportToCsv(report: ReportResponse): string {
  const header = report.columns.map((column) => csvText(column.label)).join(",");

  const body = report.rows.map((row) =>
    report.columns.map((column) => csvCell(row[column.key], column.type)).join(","),
  );

  if (report.totals) {
    const totals = report.totals;
    body.push(report.columns.map((column) => csvCell(totals[column.key], column.type)).join(","));
  }

  // CRLF line ends and a BOM so Excel reads the file as UTF-8.
  return `﻿${[header, ...body].join("\r\n")}\r\n`;
}

export function reportFileName(report: ReportResponse, extension: "csv" | "pdf"): string {
  const range = report.start === report.end ? report.start : `${report.start}_to_${report.end}`;
  return `kinesis-${report.kind}-${range}.${extension}`;
}

export function downloadCsv(report: ReportResponse): void {
  const blob = new Blob([reportToCsv(report)], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = reportFileName(report, "csv");
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

// --------------------------------------------------
// Print / save as PDF
// --------------------------------------------------

const escapeHtml = (value: string) =>
  value.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

function reportHtml(report: ReportResponse): string {
  const cell = (column: ReportColumn, value: ReportCell, tag: "td" | "th" = "td") =>
    `<${tag}${isNumeric(column.type) ? ' class="n"' : ""}>${escapeHtml(formatCell(value, column.type))}</${tag}>`;

  const head = report.columns.map((column) => cell(column, column.label, "th")).join("");

  const rows = report.rows
    .map((row) => `<tr>${report.columns.map((column) => cell(column, row[column.key])).join("")}</tr>`)
    .join("");

  const totals = report.totals
    ? `<tr class="total">${report.columns.map((column) => cell(column, report.totals![column.key])).join("")}</tr>`
    : "";

  const range = report.start === report.end ? report.start : `${report.start} to ${report.end}`;
  const wide = report.columns.length > 8;

  return `<!doctype html><html><head><meta charset="utf-8"><title>${escapeHtml(report.title)}</title><style>
@page{margin:12mm;size:A4 ${wide ? "landscape" : "portrait"}}
body{font:${wide ? 9 : 11}px/1.4 system-ui,sans-serif;color:#111;margin:0}
h1{font-size:20px;margin:0}
.meta{color:#555;margin:2px 0 4px}
table{width:100%;border-collapse:collapse;margin-top:10px}
th,td{border-bottom:1px solid #ddd;padding:3px 5px;text-align:left;vertical-align:top}
th{background:#f2f2f2;font-size:${wide ? 8 : 10}px;text-transform:uppercase}
thead{display:table-header-group}tr{break-inside:avoid}
.n{text-align:right;white-space:nowrap}
.total td{font-weight:700;border-top:2px solid #111}
</style></head><body>
<h1>${escapeHtml(report.title)}</h1>
<p class="meta">${escapeHtml(range)} · ${escapeHtml(report.timezone)} · generated ${escapeHtml(report.generated_at)}</p>
<p class="meta">${escapeHtml(report.description)}</p>
${report.truncated ? `<p class="meta"><b>Only the first ${report.row_limit.toLocaleString()} rows are shown. Choose a shorter date range for the rest.</b></p>` : ""}
<table><thead><tr>${head}</tr></thead><tbody>${rows || `<tr><td colspan="${report.columns.length}">No records in this range.</td></tr>`}${totals}</tbody></table>
</body></html>`;
}

export async function printReport(report: ReportResponse): Promise<void> {
  const frame = document.createElement("iframe");
  frame.setAttribute("sandbox", "allow-same-origin allow-modals");
  frame.setAttribute("aria-hidden", "true");
  frame.title = report.title;
  Object.assign(frame.style, { position: "fixed", width: "0", height: "0", border: "0", right: "0", bottom: "0" });

  await new Promise<void>((resolve, reject) => {
    const timeout = window.setTimeout(() => reject(new Error("The report could not be prepared for printing.")), 10_000);
    frame.onload = () => {
      window.clearTimeout(timeout);
      resolve();
    };
    frame.srcdoc = reportHtml(report);
    document.body.appendChild(frame);
  }).catch((error) => {
    frame.remove();
    throw error;
  });

  const win = frame.contentWindow;
  if (!win) {
    frame.remove();
    throw new Error("The report could not be prepared for printing.");
  }

  try {
    // Browsers suggest the document title as the PDF file name.
    win.document.title = reportFileName(report, "pdf").replace(/\.pdf$/, "");
    win.focus();
    win.print();
  } finally {
    window.setTimeout(() => frame.remove(), 60_000);
  }
}
