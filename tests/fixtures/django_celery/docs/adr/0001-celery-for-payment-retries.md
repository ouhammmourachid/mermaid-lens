# 1. Use Celery for payment retries

Status: Accepted

## Context

Stripe charges can fail transiently. Retrying inside the request (apps/payments) blocks checkout.

## Decision

Charge cards in the `charge_payment` Celery task with exponential backoff (`autoretry_for`,
`retry_backoff`), and sweep failed payments every 15 minutes with `retry_failed_payments`.

## Consequences

Checkout returns immediately; payment status is eventually consistent.
