# Spending cap

Project `nature-watch-387210` has two monthly budgets, an alarm on bucket reads, and lowered quotas. Google Cloud has no hard spending limit. This is the closest to one. Fly and Supabase are billed separately and are not covered.

## What is set

| Piece | Setting |
| --- | --- |
| Budget "Nature Watch monthly alert" (`d718c198-5d17-489d-9b7a-9bd4eca1dd4a`) | $50 a month for this project only. Emails the billing account's admins at 50%, 90% and 100% of actual spend, and at 100%, 150%, 200%, 300% and 400% of the forecast. |
| Budget "Nature Watch kill switch" (`7cfb86c5-3efb-49f0-98f8-01a339c8abdd`) | $200 a month. Emails at 75% and 100%, and publishes to Pub/Sub topic `spending-cap` several times a day. |
| Function `spending-cap` (Cloud Run functions, `europe-west1`) | This folder. Runs as `spending-cap@nature-watch-387210.iam.gserviceaccount.com`, which has Project Billing Manager on the project. When the month's cost reaches the kill-switch amount, it removes the project's billing account. |
| Alert policy "nature-watch-bucket read over 200 GiB a day" | Emails `Spending alerts` when `nature-watch-bucket` sends more than 200 GiB in 24 hours, about $4 at $0.02 a GiB. Cloud Monitoring data arrives within minutes, while billing data can be a day late. |
| Quotas | `CPUS_ALL_REGIONS` 16 (was 32), set 22 December 2026 as quota preference `cpus-all-regions-cap`. That is 8 `e2-standard-2` machines. `GPUS_ALL_REGIONS` was already 0. |

A budget sends each threshold's email once a month. That is why the forecast has several thresholds: a growing forecast keeps sending email.

## When the kill switch fires

Removing billing stops every paid service in the project. Batch jobs stop, and `nature-watch-tiles` stops serving, so the map loses its tiles. Google may delete resources if billing stays off for long, so link it again soon:

```bash
gcloud billing projects link nature-watch-387210 --billing-account=01C5B8-7F3E02-1C5A2E
```

The cost the budget sees can be hours late. A fast runaway job can pass $200 before the function runs.

## Change it

- Amounts: `gcloud billing budgets update <budget id> --billing-account=01C5B8-7F3E02-1C5A2E --budget-amount=<n>USD`.
- Function: from this folder, `gcloud functions deploy spending-cap --gen2 --region=europe-west1 --runtime=python312 --source=. --entry-point=on_budget --trigger-topic=spending-cap --service-account=spending-cap@nature-watch-387210.iam.gserviceaccount.com --trigger-service-account=spending-cap@nature-watch-387210.iam.gserviceaccount.com --set-env-vars=PROJECT_ID=nature-watch-387210 --memory=256Mi --max-instances=1`.
- Tests: `../../.venv/bin/python -m pytest -q .` from this folder. They need no Google libraries.
- A test message under the amount only logs: `gcloud pubsub topics publish spending-cap --message='{"costAmount":1,"budgetAmount":200}'`. Never publish one at or over the amount: it removes billing.

## Cost

Pub/Sub, the function and its builds stay within the free tiers. The alert policy is about $0.10–0.15 a month. Build images in Artifact Registry are a few cents a month.

## Checked

On 22 December 2026, the function logged `1.23 of 200 USD: billing stays on` for a test message, and billing stayed on. The over-budget path is covered by the unit tests only, because running it for real removes billing.
