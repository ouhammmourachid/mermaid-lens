import Stripe from "stripe";

const stripe = new Stripe(process.env.STRIPE_SECRET_KEY ?? "");

export async function createCheckoutSession(priceId: string) {
  return stripe.checkout.sessions.create({ mode: "payment", line_items: [{ price: priceId, quantity: 1 }] });
}
