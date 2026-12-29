from app.core.security import hash_password
from app.models.user import User
from app.utils.enums import UserRole, UserStatus


def _create_admin(db, username: str, full_name: str) -> User:
    user = User(
        username=username,
        email=f"{username}@test.com",
        hashed_password=hash_password("testpass"),
        full_name=full_name,
        role=UserRole.ASSET_ADMIN,
        status=UserStatus.ACTIVE,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _create_asset(client, auth_headers, *, category_id: str, location_id: str, admin_id: str, name: str, asset_type_id: str) -> str:
    response = client.post(
        "/api/v1/assets",
        headers=auth_headers,
        json={
            "name": name,
            "asset_type_id": asset_type_id,
            "category_id": category_id,
            "location_id": location_id,
            "admin_id": admin_id,
        },
    )
    assert response.status_code == 200
    return response.json()["data"]["id"]


def test_rejecting_split_borrow_order_restores_all_assets(client, db, auth_headers, asset_type_ids):
    admin_one = _create_admin(db, "asset_admin_one", "管理员一")
    admin_two = _create_admin(db, "asset_admin_two", "管理员二")

    category_id = client.post(
        "/api/v1/asset-categories",
        headers=auth_headers,
        json={"name": "借用流程分类"},
    ).json()["data"]["id"]
    location_id = client.post(
        "/api/v1/storage-locations",
        headers=auth_headers,
        json={"name": "借用流程位置", "code": "FLOW01", "building": "B", "room": "201"},
    ).json()["data"]["id"]

    first_asset_id = _create_asset(
        client,
        auth_headers,
        category_id=category_id,
        location_id=location_id,
        admin_id=str(admin_one.id),
        name="多管理员借用设备一",
        asset_type_id=asset_type_ids["固定资产"],
    )
    second_asset_id = _create_asset(
        client,
        auth_headers,
        category_id=category_id,
        location_id=location_id,
        admin_id=str(admin_two.id),
        name="多管理员借用设备二",
        asset_type_id=asset_type_ids["固定资产"],
    )

    order = client.post(
        "/api/v1/borrow-orders",
        headers=auth_headers,
        json={
            "asset_ids": [first_asset_id, second_asset_id],
            "purpose": "多管理员驳回回滚测试",
        },
    )
    assert order.status_code == 200

    tasks = order.json()["data"]["approval_tasks"]
    assert len(tasks) == 2

    approve_response = client.post(
        f"/api/v1/borrow-approval-tasks/{tasks[0]['id']}/approve",
        headers=auth_headers,
        json={"comment": "先通过一条"},
    )
    assert approve_response.status_code == 200

    reject_response = client.post(
        f"/api/v1/borrow-approval-tasks/{tasks[1]['id']}/reject",
        headers=auth_headers,
        json={"comment": "再驳回另一条"},
    )
    assert reject_response.status_code == 200

    order_detail = client.get(f"/api/v1/borrow-orders/{order.json()['data']['id']}", headers=auth_headers)
    assert order_detail.status_code == 200
    assert order_detail.json()["data"]["status"] == "REJECTED"

    first_asset = client.get(f"/api/v1/assets/{first_asset_id}", headers=auth_headers).json()["data"]
    second_asset = client.get(f"/api/v1/assets/{second_asset_id}", headers=auth_headers).json()["data"]
    assert first_asset["status"] == "IN_STOCK"
    assert second_asset["status"] == "IN_STOCK"


def test_handover_and_approved_cancel(client, db, auth_headers, asset_type_ids):
    import uuid
    import pytest
    from datetime import datetime
    from fastapi import HTTPException
    from app.services import asset_service, user_service, borrow_service
    from app.utils.enums import EquipmentOrderStatus

    manager = _create_admin(db, "keeper", "管理员")
    operator = db.query(User).filter_by(username="admin_test").one()
    manager.status = UserStatus.DISABLED
    db.commit()
    with pytest.raises(HTTPException, match="已启用"):
        asset_service._get_valid_asset_admin(db, manager.id)
    manager.status = UserStatus.ACTIVE
    db.commit()
    cat = client.post("/api/v1/asset-categories", headers=auth_headers, json={"name": "相机"}).json()["data"]["id"]
    loc = client.post("/api/v1/storage-locations", headers=auth_headers, json={
        "name": "实验室", "code": "LAB01", "building": "A", "room": "301"
    }).json()["data"]["id"]
    ids = [_create_asset(client, auth_headers, category_id=cat, location_id=loc, admin_id=str(manager.id),
                         name=name, asset_type_id=asset_type_ids["固定资产"]) for name in ("相机", "镜头")]
    with pytest.raises(HTTPException, match="移交"):
        user_service.update_user_status(db, manager.id, UserStatus.DISABLED, operator)
    applicant = _create_admin(db, "applicant", "申请人")
    order = borrow_service.create_borrow_order(db, applicant=applicant, asset_ids=[uuid.UUID(i) for i in ids], purpose="实习")
    task = order.approval_tasks[0]
    assert client.post(f"/api/v1/borrow-approval-tasks/{task.id}/approve", headers=auth_headers, json={}).status_code == 200
    db.expire_all()
    assert {a["display_status"] for a in asset_service.list_asset_search_index(db) if str(a["id"]) in ids} == {"READY_FOR_PICKUP"}
    with pytest.raises(HTTPException) as denied:
        borrow_service.cancel_borrow_order(db, order.id, manager)
    assert denied.value.status_code == 403
    order.items[0].delivered_at = datetime.now()
    db.flush()
    with pytest.raises(HTTPException, match="交付"):
        borrow_service.cancel_borrow_order(db, order.id, applicant)
    db.rollback()
    cancelled = borrow_service.cancel_borrow_order(db, order.id, operator)
    assert cancelled.equipment_order.status == EquipmentOrderStatus.CANCELLED
    assert cancelled.approval_tasks[0].status.value == "APPROVED"
    assert all(i.asset.status.value == "IN_STOCK" for i in cancelled.items)
    with pytest.raises(HTTPException):
        borrow_service.cancel_borrow_order(db, order.id, operator)
