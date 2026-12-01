from django.db import transaction

from apps.payments.services import start_payment

from .models import Order, OrderItem, Product


@transaction.atomic
def place_order(user, items):
    order = Order.objects.create(customer=user)
    total = 0
    for sku, quantity in items:
        product = Product.objects.get(sku=sku)
        OrderItem.objects.create(order=order, product=product, quantity=quantity)
        total += product.price_cents * quantity
    order.total_cents = total
    order.save(update_fields=["total_cents"])
    start_payment(order)
    return order
