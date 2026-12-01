import stripe
from django.conf import settings

from .models import Payment


def start_payment(order):
    from .tasks import charge_payment

    payment = Payment.objects.create(order=order)
    charge_payment.delay(payment.id)
    return payment


def charge(payment: Payment) -> None:
    stripe.api_key = settings.STRIPE_API_KEY
    intent = stripe.PaymentIntent.create(amount=payment.order.total_cents, currency="eur")
    payment.stripe_payment_intent = intent["id"]
    payment.status = "succeeded"
    payment.save()
