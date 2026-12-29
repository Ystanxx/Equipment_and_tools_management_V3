import uuid
from collections import defaultdict
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.asset import Asset
from app.models.borrow_order import BorrowOrder
from app.models.borrow_order_item import BorrowOrderItem
from app.models.borrow_approval_task import BorrowApprovalTask
from app.models.user import User
from app.utils.enums import AssetStatus, BorrowOrderStatus, ApprovalTaskStatus, UserRole
from app.services import audit_service, equipment_order_service, notification_service, system_config_service


def _generate_order_no(db: Session) -> str:
    """生成借用单号: BO-YYYYMMDD-XXXX"""
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    prefix = f"BO-{today}-"
    db.execute(text("SELECT pg_advisory_xact_lock(81476001)"))
    last = (
        db.query(BorrowOrder)
        .filter(BorrowOrder.order_no.like(f"{prefix}%"))
        .order_by(BorrowOrder.order_no.desc())
        .first()
    )
    if last:
        seq = int(last.order_no.split("-")[-1]) + 1
    else:
        seq = 1
    return f"{prefix}{seq:04d}"


def _format_borrow_items_for_notification(items: list[BorrowOrderItem]) -> str:
    return "、".join(
        f"{item.asset_name_snapshot}（{item.asset_code_snapshot}）"
        for item in items
    )


def create_borrow_order(
    db: Session,
    applicant: User,
    asset_ids: list[uuid.UUID],
    purpose: str | None = None,
    expected_return_date: str | None = None,
    remark: str | None = None,
) -> BorrowOrder:
    max_items = int(system_config_service.get_config_value(db, "borrow_order_max_items"))
    require_purpose = bool(system_config_service.get_config_value(db, "require_borrow_purpose"))
    require_expected_return_time = bool(system_config_service.get_config_value(db, "require_expected_return_time"))

    if len(asset_ids) > max_items:
        raise HTTPException(status_code=400, detail=f"一次最多借出 {max_items} 件")
    if len(set(asset_ids)) != len(asset_ids):
        raise HTTPException(status_code=400, detail="存在重复设备")
    if require_purpose and not (purpose or "").strip():
        raise HTTPException(status_code=400, detail="当前系统要求必须填写借用用途")
    if require_expected_return_time and not expected_return_date:
        raise HTTPException(status_code=400, detail="当前系统要求必须填写预计归还时间")

    # 查询并锁定设备
    assets = db.query(Asset).filter(Asset.id.in_(asset_ids)).order_by(Asset.id).with_for_update(of=Asset).populate_existing().all()
    if len(assets) != len(asset_ids):
        raise HTTPException(status_code=404, detail="部分设备不存在")

    for a in assets:
        if a.status != AssetStatus.IN_STOCK:
            raise HTTPException(status_code=400, detail=f"设备 {a.asset_code} 当前状态不是在库，无法借出")
        if not a.is_active:
            raise HTTPException(status_code=400, detail=f"设备 {a.asset_code} 已停用")

    order_no = _generate_order_no(db)
    equipment_order = equipment_order_service.create_equipment_order(
        db=db,
        order_no=order_no,
        applicant_id=applicant.id,
        purpose=purpose,
        expected_return_date=expected_return_date,
        item_count=len(assets),
        remark=remark,
    )
    order = BorrowOrder(
        equipment_order_id=equipment_order.id,
        order_no=order_no,
        applicant_id=applicant.id,
        status=BorrowOrderStatus.PENDING_APPROVAL,
        purpose=purpose,
        expected_return_date=expected_return_date,
        item_count=len(assets),
        remark=remark,
    )
    db.add(order)
    db.flush()  # 获取 order.id

    # 创建明细 + 按管理员分组
    admin_items: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    order_items_by_id: dict[uuid.UUID, BorrowOrderItem] = {}
    for a in assets:
        loc_name = a.location.name if a.location else None
        admin_name = a.admin.full_name if a.admin else ""
        item = BorrowOrderItem(
            order_id=order.id,
            asset_id=a.id,
            asset_code_snapshot=a.asset_code,
            asset_name_snapshot=a.name,
            admin_id_snapshot=a.admin_id,
            admin_name_snapshot=admin_name,
            location_name_snapshot=loc_name,
        )
        db.add(item)
        db.flush()
        order_items_by_id[item.id] = item
        admin_items[a.admin_id].append(item.id)

        # 设备状态 → 待借出审核
        a.status = AssetStatus.PENDING_BORROW_APPROVAL

    # 按管理员拆分审批任务
    for approver_id, item_id_list in admin_items.items():
        task = BorrowApprovalTask(
            order_id=order.id,
            approver_id=approver_id,
            item_ids=item_id_list,
            status=ApprovalTaskStatus.PENDING,
        )
        db.add(task)

    audit_service.log(
        db,
        applicant.id,
        "BORROW_ORDER_CREATE",
        "BorrowOrder",
        order.id,
        equipment_order_id=equipment_order.id,
        order_id=order.id,
        description=f"提交借用单 {order_no}，共 {len(assets)} 件",
    )

    # 通知各管理员有新借用审批
    for approver_id, item_ids in admin_items.items():
        item_text = _format_borrow_items_for_notification(
            [order_items_by_id[item_id] for item_id in item_ids if item_id in order_items_by_id]
        )
        notification_service.create(
            db,
            recipient_id=approver_id,
            title="借出待审核",
            content=f"{applicant.full_name} 申请借用 {item_text}。单号：{order_no}，请及时审批。",
            notification_type="BORROW",
            related_type="BorrowOrder",
            related_id=order.id,
        )

    db.commit()
    db.refresh(order)
    return order


def get_borrow_order(db: Session, order_id: uuid.UUID) -> BorrowOrder:
    order = db.query(BorrowOrder).filter(BorrowOrder.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="借用单不存在")
    return order


def user_can_access_borrow_order(order: BorrowOrder, user: User) -> bool:
    """判断当前用户是否有权查看该借用单。"""
    if user.role == UserRole.SUPER_ADMIN:
        return True
    if order.applicant_id == user.id:
        return True
    if user.role != UserRole.ASSET_ADMIN:
        return False
    return any(item.admin_id_snapshot == user.id for item in (order.items or []))


def user_can_manage_borrow_order(order: BorrowOrder, user: User) -> bool:
    """判断当前用户是否有权执行借用单管理动作。"""
    if user.role == UserRole.SUPER_ADMIN:
        return True
    if user.role != UserRole.ASSET_ADMIN:
        return False
    items = order.items or []
    return any(item.admin_id_snapshot == user.id for item in items)


def pending_delivery_items(order: BorrowOrder, user: User) -> list[BorrowOrderItem]:
    if user.role not in (UserRole.SUPER_ADMIN, UserRole.ASSET_ADMIN):
        return []
    if order.status not in (BorrowOrderStatus.APPROVED, BorrowOrderStatus.READY_FOR_PICKUP):
        return []
    return [item for item in order.items if not item.delivered_at and
            (user.role == UserRole.SUPER_ADMIN or item.admin_id_snapshot == user.id)]


def list_borrow_orders(
    db: Session,
    applicant_id: uuid.UUID | None = None,
    managed_admin_id: uuid.UUID | None = None,
    status_filter: str | None = None,
    page: int = 1,
    page_size: int = 20,
    viewer=None,
) -> tuple[list[BorrowOrder], int]:
    q = db.query(BorrowOrder)
    if viewer is not None:
        from sqlalchemy import select
        from app.models.equipment_order import EquipmentOrder
        from app.services.access_service import equipment_order_scope
        q = q.filter(BorrowOrder.equipment_order_id.in_(select(EquipmentOrder.id).where(equipment_order_scope(viewer))))
    if applicant_id:
        q = q.filter(BorrowOrder.applicant_id == applicant_id)
    if managed_admin_id:
        q = q.join(BorrowOrderItem, BorrowOrderItem.order_id == BorrowOrder.id).filter(
            BorrowOrderItem.admin_id_snapshot == managed_admin_id
        ).distinct()
    if status_filter:
        q = q.filter(BorrowOrder.status == status_filter)
    total = q.count()
    items = q.order_by(BorrowOrder.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return items, total


def deliver_borrow_order(db: Session, order_id: uuid.UUID, deliverer: User) -> BorrowOrder:
    db.query(BorrowOrder).filter(BorrowOrder.id == order_id).with_for_update(of=BorrowOrder).populate_existing().first()
    order = get_borrow_order(db, order_id)

    if not user_can_manage_borrow_order(order, deliverer):
        raise HTTPException(status_code=403, detail="只能确认自己负责设备的交付")

    if order.status not in (BorrowOrderStatus.APPROVED, BorrowOrderStatus.READY_FOR_PICKUP):
        raise HTTPException(status_code=400, detail=f"当前状态 {order.status.value} 不可确认交付")

    pending_items = pending_delivery_items(order, deliverer)
    if not pending_items:
        raise HTTPException(status_code=400, detail="您负责的设备已确认交付，请等待其他管理员")
    now = datetime.now(timezone.utc)

    # 设备状态 → 已借出
    for item in pending_items:
        item.delivered_at = now
        item.delivered_by = deliverer.id
        asset = db.query(Asset).filter(Asset.id == item.asset_id).first()
        if asset:
            asset.status = AssetStatus.BORROWED

    if all(item.delivered_at for item in order.items):
        order.status = BorrowOrderStatus.DELIVERED
        order.delivered_at = now
        order.delivered_by = deliverer.id
    order.updated_at = now
    db.flush()

    equipment_order_service.sync_from_borrow_order(db, order.id)
    audit_service.log(
        db,
        deliverer.id,
        "BORROW_ORDER_DELIVER",
        "BorrowOrder",
        order.id,
        equipment_order_id=order.equipment_order_id,
        order_id=order.id,
        description=f"确认交付借用单 {order.order_no}，本次 {len(pending_items)} 件",
    )
    notification_service.create(
        db,
        recipient_id=order.applicant_id,
        title="借用设备已确认交付",
        content=f"管理员 {deliverer.full_name} 已确认交付借用单 {order.order_no} 的 {len(pending_items)} 件设备；累计 {sum(bool(i.delivered_at) for i in order.items)}/{order.item_count} 件。",
        notification_type="BORROW",
        related_type="BorrowOrder",
        related_id=order.id,
    )
    db.commit()
    db.refresh(order)
    return order


def can_cancel(order: BorrowOrder, user: User) -> bool:
    return bool(
        (order.applicant_id == user.id or user.role == UserRole.SUPER_ADMIN)
        and order.status in (BorrowOrderStatus.PENDING_APPROVAL, BorrowOrderStatus.PARTIALLY_APPROVED,
                             BorrowOrderStatus.APPROVED, BorrowOrderStatus.READY_FOR_PICKUP)
        and not order.delivered_at and not order.delivered_by
        and not any(item.delivered_at or item.delivered_by for item in order.items)
    )


def cancel_borrow_order(db: Session, order_id: uuid.UUID, user: User) -> BorrowOrder:
    from app.services.borrow_lock import lock_borrow_order
    order = lock_borrow_order(db, order_id)

    if order.applicant_id != user.id and user.role != UserRole.SUPER_ADMIN:
        raise HTTPException(status_code=403, detail="只能取消自己的借用单")
    if order.status in (BorrowOrderStatus.CANCELLED, BorrowOrderStatus.REJECTED):
        raise HTTPException(status_code=409, detail="该借用单已结束")
    if not can_cancel(order, user):
        raise HTTPException(status_code=409, detail="订单已发生交付，请按归还流程办理")
    ids = [item.asset_id for item in order.items]
    assets = db.query(Asset).filter(Asset.id.in_(ids)).order_by(Asset.id).with_for_update(
        of=Asset
    ).populate_existing().all()
    if (not assets or len(assets) != len(ids) or len(ids) != order.item_count
            or any(asset.status != AssetStatus.PENDING_BORROW_APPROVAL for asset in assets)):
        raise HTTPException(status_code=409, detail="器材占用状态异常，请先核对记录")
    order.status = BorrowOrderStatus.CANCELLED
    for asset in assets:
        asset.status = AssetStatus.IN_STOCK

    # 取消审批任务
    for task in order.approval_tasks:
        if task.status == ApprovalTaskStatus.PENDING:
            task.status = ApprovalTaskStatus.SKIPPED

    for recipient in ({order.applicant_id} | {t.approver_id for t in order.approval_tasks}) - {user.id}:
        notification_service.create(
            db, recipient_id=recipient, title="借用单已取消",
            content=f"借用单 {order.order_no} 已取消，{len(assets)} 件器材已解除占用。",
            notification_type="BORROW_CANCELLED", related_type="BorrowOrder", related_id=order.id,
        )
    equipment_order_service.sync_from_borrow_order(db, order.id)
    audit_service.log(
        db,
        user.id,
        "BORROW_ORDER_CANCEL",
        "BorrowOrder",
        order.id,
        equipment_order_id=order.equipment_order_id,
        order_id=order.id,
        description=f"取消借用单 {order.order_no}",
    )
    db.commit()
    db.refresh(order)
    return order
