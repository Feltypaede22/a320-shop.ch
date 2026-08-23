from app import get_db, get_order
from label_queue import enqueue_label_for_packed, list_recent_label_jobs

with get_db() as conn:
    row = conn.execute(
        "SELECT id, status FROM orders WHERE status IN ('Verpackt','In Bearbeitung','Bestätigt') ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row:
        print("no order")
    else:
        oid = int(row["id"])
        print("order", oid, row["status"])
        # don't change status - just enqueue for Verpackt-like test if already packed
        if row["status"] == "Verpackt":
            r = enqueue_label_for_packed(conn, oid, reason="deploy_test")
            conn.commit()
            print("enqueue", r)
        else:
            print("skip enqueue (not Verpackt) — flow ready")
    jobs = list_recent_label_jobs(conn, 5)
    print("jobs", len(jobs))
    for j in jobs:
        print(dict(j)["id"], dict(j)["order_id"], dict(j)["status"], (dict(j).get("tracking_number") or "")[:20])
