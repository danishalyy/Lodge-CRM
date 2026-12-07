"""Exercise populated feedback, including event summaries, through the restricted role."""

import pytest
from sqlalchemy import select
from app.models import AuditLog, GuestFeedback, OperationalEvent


@pytest.mark.parametrize("kind", ["feedback", "complaint", "compliment"])
def test_feedback_create_read_resolve_preserves_guest_name_and_audit(account, kind):
    client = account["client"]
    base = f"/api/v1/lodges/{account['lodge'].id}"
    guest = client.post(
        base + "/guests",
        headers=account["csrf"],
        json={
            "first_name": "Thandi",
            "last_name": "Nkosi",
        },
    )
    assert guest.status_code == 200
    created = client.post(
        base + "/feedback",
        headers=account["csrf"],
        json={
            "guest_id": guest.json()["id"],
            "feedback_type": kind,
            "category": "general",
            "comments": "Synthetic feedback acceptance",
            "rating": 4,
        },
    )
    assert created.status_code == 200, created.text
    feedback_id = created.json()["id"]
    listing = client.get(base + "/feedback")
    assert listing.status_code == 200
    row = next(row for row in listing.json() if row["id"] == feedback_id)
    assert row["guest_name"] == "Thandi Nkosi"
    assert row["feedback_type"] == kind
    resolved = client.patch(
        base + f"/feedback/{feedback_id}",
        headers=account["csrf"],
        json={
            "status": "resolved",
            "resolution": "Follow-up completed with the guest",
        },
    )
    assert resolved.status_code == 200, resolved.text
    with account["owner"]() as db:
        assert db.get(GuestFeedback, feedback_id).status == "resolved"
        assert db.scalar(
            select(AuditLog.id).where(
                AuditLog.resource_id == feedback_id,
                AuditLog.action == "guest_feedback.created",
            )
        )
        event = db.scalar(
            select(OperationalEvent).where(
                OperationalEvent.lodge_id == account["lodge"].id,
                OperationalEvent.event_type == "guest.feedback_created",
            )
        )
        assert event and "Thandi Nkosi" in event.summary
