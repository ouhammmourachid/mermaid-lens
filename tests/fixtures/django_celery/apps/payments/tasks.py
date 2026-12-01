import stripe
from celery import shared_task

from apps.notifications.tasks import send_receipt_email

from .models import Payment
from .services import charge


@shared_task(bind=True, autoretry_for=(stripe.error.APIConnectionError,), retry_backoff=True, max_retries=5)
def charge_payment(self, payment_id):
    payment = Payment.objects.select_related("order").get(pk=payment_id)
    payment.attempts += 1
    try:
        charge(payment)
    except stripe.error.CardError as exc:
        payment.status = "failed"
        payment.last_error = str(exc)
        payment.save()
        return
    send_receipt_email.delay(payment.order_id)


@shared_task
def retry_failed_payments():
    for payment in Payment.objects.filter(status="failed", attempts__lt=3):
        charge_payment.delay(payment.id)
