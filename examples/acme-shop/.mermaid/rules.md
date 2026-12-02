# Rules: Acme Wear

> Invariants every change must respect. `mermaid-py context` returns the rules that apply to a task;
> diagrams point at them with `%% @rules: R1, R3`.

## R1: Order totals are computed server-side in the order hooks
- tags: order, total, price, fee, checkout, payment
- code: pb_hooks/orders.pb.js:createFull
- why: the client total is display-only, so a tampered request cannot change what the shopper pays
- scope: global

## R2: Every screen works in Arabic (RTL), French and English
- tags: i18n, translation, language, rtl, ui, checkout
- code: src/i18n
- why: Arabic is the default language; most shoppers use it on a phone

## R3: Orders by the same phone within 5 minutes are merged, and per-order charges apply once
- tags: order, merge, phone, fee, shipping
- code: pb_hooks/orders.pb.js:mergeOrder
- why: shoppers often add a second item right after ordering; double fees caused refunds
