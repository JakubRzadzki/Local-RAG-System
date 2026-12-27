# Backup and incident policy (sample document)

## Backups

The production database is backed up in full every night at 02:00 UTC, and write-ahead logs are archived every five minutes. This gives a recovery point objective of five minutes. Nightly backups are kept for 35 days and monthly backups for 13 months. Copies are encrypted with AES-256 and stored in a second region.

## Restore tests

A restore is rehearsed on the first Tuesday of each month in an isolated environment. The rehearsal passes when the restored database is online within four hours, which is our recovery time objective, and when row counts match the source. A failed rehearsal is treated as a severity 2 incident.

## Incident severity

Severity 1 means that customers cannot use the product or that data has been exposed. Severity 2 means that an important feature is degraded without a workaround. Severity 3 covers everything else. The on-call engineer must acknowledge a severity 1 page within 10 minutes and post a status update every 30 minutes until it is resolved.

## After an incident

A blameless review takes place within five working days of every severity 1 or 2 incident. The document lists the timeline, the contributing causes and at most five action items, each with an owner and a due date. Reviews are shared with the whole engineering department.

## Access and secrets

Production access is granted for a maximum of eight hours and requires approval from a second engineer. API keys are rotated every 90 days. A leaked key must be revoked first and investigated afterwards. Shared accounts are not allowed.
