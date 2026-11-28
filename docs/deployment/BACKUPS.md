# Kinesis backups: what exists today

This page describes the backup and restore features as they are
implemented now (`backend/database_routes.py`,
`admin/src/lib/databaseApi.ts`). It is not a design for future features.

## Manual vs. scheduled backups

- **Manual backups exist.** A backup is created only when an administrator
  clicks **Create and download** (or **Download SQL**) on the admin
  console's **Database** page.
- **Automatic backups are set in Settings → Database backups.** Choose
  every 6 hours, every 12 hours, daily (23:30), weekly (Sunday 23:30) or
  manual only, and save. The backend asks the control helper to run
  `kinesisctl backup-schedule SCHEDULE`, which installs
  `kinesis-backup.service` and `kinesis-backup.timer` if they are missing,
  writes the schedule into `kinesis-backup.timer.d/schedule.conf`, and
  enables the timer (or disables it for manual only). The settings page
  shows the schedule in effect, the next run and the last backup, and
  offers **Apply now** when the saved and applied schedules differ.
- On the server, `kinesisctl backup-schedule daily` does the same, and
  `kinesisctl backup-schedule` with no schedule shows the current state.
- On macOS (launchd) automatic backups are not available yet; create them
  from the Database page.

## What "Create and download" does

1. The admin console sends `POST /api/admin/database/backups?format=custom`
   (or `format=sql` for **Download SQL**). It needs an administrator
   session. Only one backup or restore runs at a time; a second request
   gets "Another database backup or restore is already running."
2. The backend runs `pg_dump` against the configured database:
   - `custom` → PostgreSQL custom-format archive (`.dump`). This is the
     only format the restore feature accepts.
   - `sql` → plain SQL text (`.sql`), for inspection or manual use.
   The PostgreSQL password is passed through a temporary password file
   that is deleted afterwards. `pg_dump` must be installed; on Windows and
   macOS set `KINESIS_PG_BIN_DIR` to PostgreSQL's `bin` folder.
3. The file is written **on the server** as
   `kinesis_backup_<UTC timestamp>_<random>.dump|.sql`, readable only by
   the backend's account (file `0600`, folder `0700` on Linux/macOS).
4. The same file is **sent to the browser as a download**. It is saved
   wherever that browser saves downloads, on **whichever computer is
   running the browser**.

So every manual backup leaves two copies: one in the server's backup
folder, and one in the downloading browser's Downloads folder.

## Where the server-side copy goes

The backup folder is chosen in this order:

1. `KINESIS_DATABASE_BACKUP_DIRECTORY`, if set. Relative paths are
   resolved against `KINESIS_DATA_DIR`.
2. `<KINESIS_DATA_DIR>/backups`, if `KINESIS_DATA_DIR` is set (production
   layout: `/var/lib/kinesis/backups`, `C:\ProgramData\Kinesis\backups`, …).
3. Otherwise (development): `~/.local/share/kinesis/backups` on
   Linux/macOS, `%LOCALAPPDATA%\Kinesis\backups` on Windows.

The Database page lists the files in this folder but does not show its
path.

## Scheduled backups (`backend/backup_cli.py`)

`python backup_cli.py backup` (run from `backend/` with the backend's
environment) does one complete backup:

1. writes a custom-format dump to the backup folder (`0600`);
2. reads it back with `pg_restore --list` and checks that `products`,
   `sales`, `sale_items` and `alembic_version` are in it, so a truncated or
   corrupt dump fails the run instead of sitting unnoticed;
3. archives the product-image and GCash-QR folders into
   `kinesis_files_<time>.tar.gz` (the dump does not contain them);
4. with `--copy-to DIR`, copies both files to a second location (a USB
   drive, another computer's share) and checks the copied sizes;
5. writes `last-backup.json` (success or the error) in the backup folder.

It exits non-zero on any failure. `python backup_cli.py verify FILE` checks
an existing dump the same way.

Units: `deploy/services/systemd/kinesis-backup.{service,timer}` (system) and
`deploy/services/systemd-user/kinesis-backup.{service,timer}.in` (user,
placeholders as in the other `.in` files). `kinesisctl backup-schedule`
installs them and sets the timer (the packaged default is nightly at 23:30;
the schedule drop-in overrides it). Not covered by a backup:
configuration and the TLS keys in `pki/`; copy those by hand when they
change.

The restore path is exercised by `backend/tests/test_backup_restore.py`
(dump, wipe, restore through the real endpoint, compare). It found that the
restore request kept its own administrator-session transaction open, which
made `pg_restore --clean` wait indefinitely; that is fixed.

## Retention: old backups are deleted automatically

Every time the backup list is loaded or a backup is created, the backend
deletes managed backup files older than the retention period:

- default **30 days**, set with `KINESIS_DATABASE_BACKUP_RETENTION_DAYS`;
- based on the file's modification time;
- applies to normal backups **and** pre-restore snapshots;
- only touches files named like Kinesis backups in that folder.

The newest `KINESIS_DATABASE_BACKUP_KEEP_MINIMUM` (default 7) backup files
are never deleted by age, so a long gap between backups no longer removes
every server-side copy. The browser-downloaded
copies are not affected.

## What a backup does not contain

The database dump does **not** include:

- product images (`<DATA_DIR>/uploads/products`, or
  `backend/uploads/products` without `KINESIS_DATA_DIR`);
- the GCash QR image (`<DATA_DIR>/uploads/gcash`);
- configuration files (`kinesis.env`, `caddy.env`);
- certificates and keys (`<DATA_DIR>/pki`).

Copy these separately (see the Backups section of
[ARCHITECTURE.md](ARCHITECTURE.md)).

## Keeping an off-host copy (owner's responsibility)

The server-side copy sits on the same disk as the database. A disk
failure, theft or fire loses both. To keep a usable off-host copy:

1. Create the backup from a browser on **another device** (for example
   the owner's laptop or office PC), so the download lands off the server.
   If you create it from a browser on the server itself, the "download"
   is still on the server and you must copy it off yourself.
2. Move the downloaded `.dump` file to removable or separate storage
   (USB drive, NAS) and keep several recent copies.
3. Copy the uploads folder (images, GCash QR) at the same time.
4. Treat the files as confidential. They contain all sales, cashier and
   administrator account data (password and PIN hashes).
5. Occasionally test a restore on a spare computer or a test database.
   A backup that has never been restored is unverified.

## Restore (summary)

**Database → Restore** accepts only a custom-format `.dump`, up to 1 GiB by
default (`KINESIS_DATABASE_MAX_RESTORE_UPLOAD_BYTES`). The administrator
must type the database name to confirm. The backend then:

1. checks the file signature and has `pg_restore --list` parse it;
2. **creates a mandatory pre-restore backup** of the current database, and
   aborts without changing anything if that fails;
3. runs `pg_restore --clean --if-exists --single-transaction --exit-on-error`,
   so a failed restore rolls back completely.

Restore replaces the whole database: sales recorded after the backup was
taken are lost (they remain in the pre-restore snapshot). It does not
pause the POS. Before restoring, put the terminals in maintenance mode or
stop selling, so no sale is recorded during the restore. Restore does not
bring back product images or the GCash QR image.
