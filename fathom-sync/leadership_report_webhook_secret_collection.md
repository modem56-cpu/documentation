# Leadership Report: Fathom Webhook Secret Collection

**Date:** 2026-03-24
**Status:** Requirements Defined — Implementation On Hold

---

## Summary

We need to collect webhook secrets from 83 Fathom accounts and store them in our secrets manager for ingestion by the Fathom-Sync pipeline. Fathom provides no admin or team-level API for this — secrets must be retrieved via per-user authenticated sessions.

---

## Problem

The Fathom-Sync pipeline requires a valid `webhook_secret` per account to verify incoming webhook payloads. These secrets currently live only inside each user's Fathom settings UI. There is no bulk export path.

---

## Approach

A browser automation tool will:

1. Authenticate to each Fathom account using credentials sourced from the secrets manager
2. Navigate to each account's Settings → Manage page
3. Extract the `webhook_id` and `webhook_secret`
4. Write both values to the secrets manager under a deterministic key per account

Sessions will be cached to minimize repeat logins. Accounts that fail authentication are skipped and logged — no security settings are modified at any point.

---

## Scope

| Item | Detail |
|---|---|
| Accounts | 83 |
| Fathom API available | No — UI automation required |
| Destination | Secrets manager |
| Consumer | Fathom-Sync ingestion pipeline |
| Refresh cadence | On-demand + TTL-based (proposed: 30 days) |

---

## Risks

| Risk | Mitigation |
|---|---|
| Fathom UI changes break extraction | DOM fallback logic + alerting on failures |
| Accounts with missing or expired credentials | Skipped and reported — no silent failures |
| Google SSO 2FA blocking login | TOTP support in scope; accounts without resolvable 2FA are skipped |
| Credential exposure | All credentials sourced from and written to secrets manager only |

---

## Current Status

Requirements are defined and reviewed. Implementation is on hold pending prioritization.
