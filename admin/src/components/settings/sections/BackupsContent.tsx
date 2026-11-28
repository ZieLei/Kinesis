import { useCallback, useEffect, useState } from "react";

import type {
  SectionDefinition,
  SettingsState,
  UpdateSetting,
} from "../../../types/settings";
import type { BackupScheduleStatus } from "../../../types/server";
import { applyBackupSchedule, fetchBackupSchedule } from "../../../lib/serverApi";
import FieldList from "../FieldList";
import Notice from "../Notice";
import StatusDot, { type StatusTone } from "../../ui/StatusDot";
import { buttonSecondary, buttonSmall } from "../../ui/styles";

const SCHEDULE_NAMES: Record<string, string> = {
  "every-6-hours": "every 6 hours",
  "every-12-hours": "every 12 hours",
  daily: "daily at 11:30 PM",
  weekly: "weekly, Sunday 11:30 PM",
  manual: "off (manual only)",
};

const HEALTH_TONE: Record<string, StatusTone> = {
  ok: "success",
  warning: "warning",
  critical: "danger",
};

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}

export default function BackupsContent({
  section,
  settings,
  onUpdate,
  version,
}: {
  section: SectionDefinition;
  settings: SettingsState;
  onUpdate: UpdateSetting;
  /** Settings version: changes after a save, so the status is re-read. */
  version: number | null;
}) {
  const [status, setStatus] = useState<BackupScheduleStatus | null>(null);
  const [error, setError] = useState("");
  const [applying, setApplying] = useState(false);

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      setStatus(await fetchBackupSchedule(signal));
      setError("");
    } catch (cause) {
      if (!signal?.aborted) setError(errorMessage(cause));
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    fetchBackupSchedule(controller.signal)
      .then((result) => {
        setStatus(result);
        setError("");
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) setError(errorMessage(cause));
      });
    return () => controller.abort();
  }, [version]);

  // While the server is applying a schedule, check again every few seconds.
  useEffect(() => {
    if (!status?.pending && status?.last?.state !== "running") return;
    const timer = window.setTimeout(() => void load(), 3000);
    return () => window.clearTimeout(timer);
  }, [status, load]);

  const apply = async () => {
    setApplying(true);
    try {
      await applyBackupSchedule();
      await load();
    } catch (cause) {
      setError(errorMessage(cause));
    } finally {
      setApplying(false);
    }
  };

  const applied = status?.applied ?? null;
  const inEffect = Boolean(status && applied && applied.schedule === status.saved);
  const busy = Boolean(status?.pending || status?.last?.state === "running");
  const failed = status?.last?.state === "failed" ? status.last.message : "";

  return (
    <>
      {status && (
        <div className="space-y-2 rounded-md border border-ctp-surface1 px-4 py-3 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-3">
            {busy ? (
              <StatusDot tone="info" pulse>Applying the schedule on the server…</StatusDot>
            ) : inEffect && applied ? (
              <StatusDot tone={applied.schedule === "manual" ? "neutral" : "success"}>
                Automatic backups: {SCHEDULE_NAMES[applied.schedule] ?? applied.schedule}
                {applied.schedule !== "manual" && applied.next_run ? ` · next run ${applied.next_run}` : ""}
              </StatusDot>
            ) : (
              <StatusDot tone="warning">
                {applied
                  ? `The server is still set to ${SCHEDULE_NAMES[applied.schedule] ?? applied.schedule}.`
                  : "Automatic backups are not set up on this server yet."}
              </StatusDot>
            )}
            {status.available && !busy && !inEffect && (
              <button type="button" className={`${buttonSecondary} ${buttonSmall}`} onClick={() => void apply()} disabled={applying}>
                {applying ? "Applying…" : "Apply now"}
              </button>
            )}
          </div>
          <StatusDot tone={HEALTH_TONE[status.last_backup.status] ?? "neutral"} muted>
            {status.last_backup.detail}
          </StatusDot>
        </div>
      )}

      {status && !status.available && (
        <Notice tone="warning" role="note" title="Set the schedule on the server">
          This server cannot change its backup timer from the admin console. On
          the server, run <code>kinesisctl backup-schedule {status.saved}</code>.
        </Notice>
      )}

      {failed && (
        <Notice tone="danger" role="alert" title="The schedule could not be applied">
          {failed}
        </Notice>
      )}

      {error && (
        <Notice tone="danger" role="alert" title="Backup status unavailable">
          {error}
        </Notice>
      )}

      <FieldList
        fields={section.fields}
        settings={settings}
        onUpdate={onUpdate}
      />

      <p className="text-xs text-ctp-subtext0">
        Each backup saves the database and uploaded images in the server's
        backup folder. Keep a copy on another device too, such as a USB drive.
        You can also create a backup at any time on the Database page.
      </p>
    </>
  );
}
