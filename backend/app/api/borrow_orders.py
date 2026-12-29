from uuid import UUID

from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.deps import get_db, get_active_user, require_role
from app.models.user import User
from app.schemas.borrow_order import (
    BorrowOrderCreate,
    BorrowOrderOut,
    BorrowOrderBrief,
    BorrowOrderItemOut,
    BorrowApprovalTaskOut,
)
from app.schemas.common import ResponseSchema, PaginatedData
from app.services import borrow_service
from app.utils.enums import UserRole, BorrowOrderStatus

router = APIRouter(prefix="/borrow-orders", tags=["借用单"])


def _order_to_out(order, user=None) -> BorrowOrderOut:
    return BorrowOrderOut(
        id=order.id,
        equipment_order_id=order.equipment_order_id,
        order_no=order.order_no,
        applicant_id=order.applicant_id,
        applicant_name=order.applicant.full_name if order.applicant else None,
        status=order.status.value if hasattr(order.status, "value") else order.status,
        purpose=order.purpose,
        expected_return_date=order.expected_return_date,
        item_count=order.item_count,
        can_cancel=borrow_service.can_cancel(order, user) if user else False,
        can_deliver=bool(borrow_service.pending_delivery_items(order, user)) if user else False,
        pending_deliver_count=len(borrow_service.pending_delivery_items(order, user)) if user else 0,
        handoff_completed_count=sum(bool(i.delivered_at) for i in order.items),
        remark=order.remark,
        delivered_at=order.delivered_at,
        delivered_by=order.delivered_by,
        created_at=order.created_at,
        updated_at=order.updated_at,
        items=[
            BorrowOrderItemOut(
                id=i.id,
                asset_id=i.asset_id,
                asset_code_snapshot=i.asset_code_snapshot,
                asset_name_snapshot=i.asset_name_snapshot,
                admin_name_snapshot=i.admin_name_snapshot,
                delivered_at=i.delivered_at,
                location_name_snapshot=i.location_name_snapshot,
                created_at=i.created_at,
            )
            for i in order.items
        ],
        approval_tasks=[
            BorrowApprovalTaskOut(
                id=t.id,
                order_id=t.order_id,
                approver_id=t.approver_id,
                approver_name=t.approver.full_name if t.approver else None,
                item_ids=t.item_ids or [],
                status=t.status.value if hasattr(t.status, "value") else t.status,
                comment=t.comment,
                decided_at=t.decided_at,
                created_at=t.created_at,
            )
            for t in (order.approval_tasks or [])
        ],
    )


@router.post("", summary="提交借用单")
def create_order(
    body: BorrowOrderCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_active_user),
):
    order = borrow_service.create_borrow_order(
        db=db,
        applicant=user,
        asset_ids=body.asset_ids,
        purpose=body.purpose,
        expected_return_date=body.expected_return_date,
        remark=body.remark,
    )
    return ResponseSchema(data=_order_to_out(order, user))


@router.get("", summary="借用单列表")
def list_orders(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: BorrowOrderStatus | None = None,
    mine: bool = False,
    managed: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_active_user),
):
    applicant_id = user.id if (mine or user.role == UserRole.USER) else None
    managed_admin_id = user.id if (managed and user.role == UserRole.ASSET_ADMIN) else None
    items, total = borrow_service.list_borrow_orders(
        db=db,
        applicant_id=applicant_id,
        managed_admin_id=managed_admin_id,
        viewer=user,
        status_filter=status,
        page=page,
        page_size=page_size,
    )
    briefs = [
        BorrowOrderBrief(
            id=o.id,
            equipment_order_id=o.equipment_order_id,
            order_no=o.order_no,
            applicant_id=o.applicant_id,
            applicant_name=o.applicant.full_name if o.applicant else None,
            status=o.status.value if hasattr(o.status, "value") else o.status,
            item_count=o.item_count,
            expected_return_date=o.expected_return_date,
            can_deliver=bool(borrow_service.pending_delivery_items(o, user)),
            pending_deliver_count=len(borrow_service.pending_delivery_items(o, user)),
            handoff_completed_count=sum(bool(i.delivered_at) for i in o.items),
            items=[BorrowOrderItemOut.model_validate(i) for i in o.items] if managed else [],
            created_at=o.created_at,
        )
        for o in items
    ]
    return ResponseSchema(data=PaginatedData(items=briefs, total=total, page=page, page_size=page_size))


@router.get("/{order_id}", summary="借用单详情")
def get_order(
    order_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_active_user),
):
    order = borrow_service.get_borrow_order(db, order_id)
    from app.services.access_service import require_order_access
    require_order_access(db, order.equipment_order_id, user)
    return ResponseSchema(data=_order_to_out(order, user))


@router.post("/{order_id}/deliver", summary="确认交付")
def deliver_order(
    order_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(UserRole.ASSET_ADMIN, UserRole.SUPER_ADMIN)),
):
    order = borrow_service.deliver_borrow_order(db, order_id, user)
    return ResponseSchema(data=_order_to_out(order, user))


@router.post("/{order_id}/cancel", summary="取消借用单")
def cancel_order(
    order_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_active_user),
):
    order = borrow_service.cancel_borrow_order(db, order_id, user)
    return ResponseSchema(data=_order_to_out(order, user))
