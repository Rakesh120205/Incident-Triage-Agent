# Disk full / no space left on device
Category: disk_full

Symptoms: write failures, "No space left on device", ENOSPC, failed receipts or uploads, filesystem at 100% usage, database or log writes failing.

Investigate:
- Run df -h to find the full filesystem and du to find the largest directories.
- Check for runaway log files, unrotated logs, core dumps and old backups.
- Check inode usage if space looks free but writes still fail.

Mitigate:
- Rotate and compress logs, delete confirmed-safe temporary files.
- Expand the volume if growth is legitimate; add log rotation and a disk usage alert at 80%.
