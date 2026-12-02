---
feature: Cash on delivery fee
slug: cod-fee
status: proposed
created: 2026-12-01
updated: 2026-12-01
impacts: [flows/checkout-validation.mmd, sequences/place-order.mmd, data/erd.mmd]
deleted: []
---

# Feature: Cash on delivery fee

## Problem / goal
Charge a 15 MAD fee on cash-on-delivery orders. Shoppers must see it before placing the order, and the saved
order total must include it.

## Current design
- `flows/checkout-validation.mmd`: display total = subtotal + shipping.
- `sequences/place-order.mmd`: the hook computes `total_price` = items subtotal (shipping not stored).
- `data/erd.mmd`: ORDER has `total_price`, `payment_method`.

## Proposed design
| Diagram | Change |
|---|---|
| flows/checkout-validation.mmd | add "COD fee = 15 if payment is COD" step; total = subtotal + shipping + fee |
| sequences/place-order.mmd | hook computes `cod_fee` server-side, once per order (not again on merge) |
| data/erd.mmd | ORDER gets `cod_fee` |

## Decisions
- The fee is computed in the order hook, never trusted from the client (R1).
- On a merged order the fee is charged once, on the first order (R3); rejected: one fee per merged request.
- Stored as its own `cod_fee` field instead of folding it into `total_price`, so reports can separate it.

## Impact
- Containers: web app (summary UI), order hooks (totals). Data: new `cod_fee` field (migration).
- Risk: merged orders must not be charged twice; client value must never be trusted.

## Implementation plan
1. Hooks: compute `cod_fee` in create-full; set once; return in my/orders.
2. Web: show fee row in checkout summary; include in analytics value.
3. Translations: `checkout_cod_fee` in ar/fr/en.
(Locate files with `graphify query "checkout total cod"` before editing.)

## Open questions
- Do free-shipping promotions also waive the COD fee?
