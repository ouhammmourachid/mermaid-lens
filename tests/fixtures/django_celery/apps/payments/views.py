import stripe
from django.http import HttpResponse
from django.views.decorators.http import require_POST

from .models import Payment


@require_POST
def stripe_webhook(request):
    event = stripe.Event.construct_from(request.json(), stripe.api_key)
    Payment.objects.filter(stripe_payment_intent=event.data.object.id).update(status=event.type)
    return HttpResponse(status=200)
