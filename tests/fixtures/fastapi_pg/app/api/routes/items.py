from fastapi import APIRouter, BackgroundTasks, Depends

from app.api.deps import get_current_user
from app.db.session import get_session
from app.models.item import Item
from app.schemas.item import ItemCreate
from app.services.items import create_item, notify_low_stock

router = APIRouter(prefix="/items", tags=["items"])


@router.get("/")
async def list_items(session=Depends(get_session)):
    return await session.scalars(Item.__table__.select())


@router.post("/", status_code=201)
async def add_item(payload: ItemCreate, background_tasks: BackgroundTasks, user=Depends(get_current_user),
                   session=Depends(get_session)):
    item = await create_item(session, payload, owner=user)
    background_tasks.add_task(notify_low_stock, item.id)
    return item


@router.delete("/{item_id}")
async def delete_item(item_id: int, user=Depends(get_current_user), session=Depends(get_session)):
    item = await session.get(Item, item_id)
    await session.delete(item)
