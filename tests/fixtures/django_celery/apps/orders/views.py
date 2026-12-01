from rest_framework import viewsets
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Order
from .serializers import OrderSerializer
from .services import place_order


class OrderViewSet(viewsets.ModelViewSet):
    serializer_class = OrderSerializer

    def get_queryset(self):
        return Order.objects.filter(customer=self.request.user)


@api_view(["POST"])
def checkout(request):
    order = place_order(request.user, request.data["items"])
    return Response(OrderSerializer(order).data, status=201)
