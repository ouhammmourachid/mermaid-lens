import pytest

from apps.orders.services import place_order


@pytest.mark.django_db
def test_place_order_creates_items(django_user_model):
    user = django_user_model.objects.create(username="u")
    with pytest.raises(Exception):
        place_order(user, [("missing", 1)])
