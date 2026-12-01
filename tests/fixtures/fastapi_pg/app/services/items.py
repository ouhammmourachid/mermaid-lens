import boto3
import httpx

from app.core.config import settings
from app.models.item import Item, StockMovement


async def create_item(session, payload, owner):
    item = Item(name=payload.name, quantity=payload.quantity, owner_id=owner.id)
    session.add(item)
    session.add(StockMovement(item=item, delta=payload.quantity))
    await session.commit()
    s3 = boto3.client("s3")
    s3.put_object(Bucket="inventory-audit", Key=f"items/{item.id}.json", Body=b"{}")
    return item


def notify_low_stock(item_id: int) -> None:
    httpx.post("https://hooks.example.com/stock", json={"item_id": item_id})
