"""Scheduled photo cleanup service.

Deletes expired attachment records and their physical files based on
system configuration values:
  - INVENTORY: keep only `inventory_photo_keep_count` most recent per asset
  - BORROW_ORDER: delete after `borrow_photo_keep_days` days
  - RETURN_ITEM: delete after `return_photo_keep_days` days
  - INCIDENT: delete after `incident_photo_keep_days` days
  - Controlled by `photo_cleanup_enabled` config toggle
"""
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.attachment import Attachment, PendingFileDeletion
from app.services import system_config_service
from app.utils.enums import PhotoType

logger = logging.getLogger(__name__)


def _target(root: Path, relative: str) -> Path:
    # Only canonical upload names are eligible. Reject aliases and symlinks
    # even when they happen to point to another file inside the upload tree.
    root = root.resolve()
    path = Path(relative)
    candidate = root / path
    if (path.is_absolute() or path.as_posix() != relative or "\\" in relative
            or ".." in path.parts or len(path.parts) < 2 or path.parts[0].startswith(".")
            or candidate.resolve() != candidate or not candidate.is_relative_to(root)):
        raise ValueError("Invalid attachment path")
    return candidate


def _queue_deletion(db: Session, upload_dir: Path, attachment: Attachment):
    for relative in (attachment.file_path, attachment.thumb_path):
        if relative:
            _target(upload_dir, relative)
            db.execute(insert(PendingFileDeletion).values(relative_path=relative).on_conflict_do_nothing())
    db.delete(attachment)


def _drain_committed(db: Session, upload_dir: Path):
    jobs = db.query(PendingFileDeletion).order_by(
        PendingFileDeletion.queued_at, PendingFileDeletion.relative_path
    ).with_for_update(skip_locked=True).all()
    for job in jobs:
        relative = job.relative_path
        referenced = db.query(Attachment.id).filter(or_(
            Attachment.file_path == relative, Attachment.thumb_path == relative
        )).first()
        if not referenced:
            try:
                _target(upload_dir, relative).unlink(missing_ok=True)
            except (OSError, ValueError, RuntimeError):
                logger.exception("File cleanup deferred until next cycle")
                continue
        db.delete(job)
    db.commit()


def run_cleanup():
    """Execute one cleanup cycle — called by APScheduler."""
    db: Session = SessionLocal()
    upload_dir = Path(settings.UPLOAD_DIR).resolve()
    try:
        enabled = system_config_service.get_config_value(db, "photo_cleanup_enabled")
        if not enabled:
            logger.info("Photo cleanup is disabled, skipping.")
            return

        total_deleted = 0
        total_deleted += _cleanup_inventory(db, upload_dir)
        total_deleted += _cleanup_by_age(db, upload_dir, PhotoType.BORROW_ORDER, "borrow_photo_keep_days")
        total_deleted += _cleanup_by_age(db, upload_dir, PhotoType.RETURN_ITEM, "return_photo_keep_days")
        total_deleted += _cleanup_by_age(db, upload_dir, PhotoType.INCIDENT, "incident_photo_keep_days")

        # Never unlink on a failed/ambiguous commit. Re-read committed jobs on
        # the next transaction, including retries left by a crashed worker.
        db.commit()
        _drain_committed(db, upload_dir)
        logger.info("Photo cleanup completed: %d attachments removed.", total_deleted)
    except Exception:
        db.rollback()
        logger.exception("Photo cleanup failed.")
    finally:
        db.close()


def _cleanup_inventory(db: Session, upload_dir: Path) -> int:
    """Keep only the N most recent inventory photos per asset."""
    keep_count = system_config_service.get_config_value(db, "inventory_photo_keep_count")
    deleted = 0

    # Find assets that have more inventory photos than the keep count
    asset_counts = (
        db.query(Attachment.related_id, func.count(Attachment.id).label("cnt"))
        .filter(Attachment.photo_type == PhotoType.INVENTORY)
        .group_by(Attachment.related_id)
        .having(func.count(Attachment.id) > keep_count)
        .all()
    )

    for asset_id, cnt in asset_counts:
        # Get the IDs to keep (most recent N)
        keep_ids = [
            row[0] for row in
            db.query(Attachment.id)
            .filter(Attachment.photo_type == PhotoType.INVENTORY, Attachment.related_id == asset_id)
            .order_by(Attachment.created_at.desc(), Attachment.id.desc())
            .limit(keep_count)
            .all()
        ]

        # Delete the rest
        to_delete = (
            db.query(Attachment)
            .filter(
                Attachment.photo_type == PhotoType.INVENTORY,
                Attachment.related_id == asset_id,
                ~Attachment.id.in_(keep_ids),
            )
            .all()
        )

        for att in to_delete:
            _queue_deletion(db, upload_dir, att)
            deleted += 1

    return deleted


def _cleanup_by_age(db: Session, upload_dir: Path, photo_type: PhotoType, config_key: str) -> int:
    """Delete attachments older than the configured retention days."""
    keep_days = system_config_service.get_config_value(db, config_key)
    cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)
    deleted = 0

    to_delete = (
        db.query(Attachment)
        .filter(Attachment.photo_type == photo_type, Attachment.created_at < cutoff)
        .all()
    )

    for att in to_delete:
        _queue_deletion(db, upload_dir, att)
        deleted += 1

    return deleted
