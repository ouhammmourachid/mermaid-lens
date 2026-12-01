from celery import shared_task
from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail

from apps.orders.models import Order


@shared_task(max_retries=3)
def send_receipt_email(order_id):
    order = Order.objects.select_related("customer").get(pk=order_id)
    message = Mail(to_emails=order.customer.email, subject="Your receipt", plain_text_content="Thanks!")
    SendGridAPIClient().send(message)
