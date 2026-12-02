# Acme Wear: design overview

## Purpose
Mobile-first online store for an affordable women's clothing brand. Visitors arrive from social ads, pick a
size and colour and place an order with as little friction as possible. Most orders are paid cash on delivery.

## Users and actors
- **Shopper**: browses, adds to cart, checks out (guest or signed in); mostly on a phone, in an in-app browser.
- **Store operator**: confirms, ships and cancels orders in the backend admin UI.
- **PocketBase**: hosted backend (auth, catalog, orders, cart, wishlist) behind a small REST + hooks layer.
- **Courier**: delivers and collects cash; status is updated manually by the operator.
- **PostHog / Meta Pixel**: product analytics and ad attribution.

## Key concepts (glossary)
- **Order** (aka: purchase, checkout, commande): a placed purchase; has a status lifecycle (`states/order.mmd`).
- **COD** (aka: cash on delivery, cash, payment, fee): cash on delivery, the default payment method.
- **Shipping price** (aka: delivery, shipping, fee, zone): flat fee by city zone (`flows/checkout-validation.mmd`).
- **Collection** (aka: catalog, category): a curated product list (season, sale, new arrivals).
- **Product** (aka: item, article, catalog): something on sale, with sizes and colours.
- **User** (aka: shopper, customer, account): a shopper with an account (guests have none).

## Architecture in one paragraph
A Next.js web app (App Router, i18n ar/fr/en with RTL) talks directly to PocketBase via its JS SDK and a few
custom hook endpoints (`/api/orders/create-full`). There is no separate API server. Analytics go to PostHog
and the Meta Pixel. See `c4/context.mmd`, `c4/containers.mmd`, `c4/components-web.mmd`.

## Key flows
- `journeys/checkout.mmd`: the shopper's path from product to placed order (read for any checkout work).
- `sequences/place-order.mmd`: what happens technically when the order is submitted.
- `flows/checkout-validation.mmd`: form validation, shipping price and order merge rules.
- `states/order.mmd`: order statuses and who changes them.
- `data/erd.mmd`: collections in PocketBase.

## Constraints and decisions
- Arabic is the default language; every screen must work RTL.
- Order totals are computed server-side in the PocketBase hook; the client total is display-only.
- Orders placed within 5 minutes by the same phone are merged into one order.

## Code map (for graphify / editing)
- `src/app/(main)/`: pages (product, cart, checkout, account).
- `src/contexts/`: cart, auth, wishlist state.
- `src/lib/`: shipping, orders, PocketBase client.
- `src/translations/`: ar/fr/en strings.
