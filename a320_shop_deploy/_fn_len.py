import sqlite3

conn = sqlite3.connect("/var/www/a320-pedestal-shop/shop.db")
conn.row_factory = sqlite3.Row
r = conn.execute(
    "SELECT length(filename) AS n, filename, job_id, status FROM printer_jobs WHERE id=9"
).fetchone()
print("LEN", r["n"])
print("FILE", r["filename"])
print("JOB", r["job_id"])
print("STATUS", r["status"])
fn = r["filename"] or ""
print("PLUS_COUNT", fn.count(" + "))
print("ONES", fn.count("1+.stl"))
for x in conn.execute(
    "SELECT id,name,qty,print_key FROM warehouse_parts "
    "WHERE lower(print_key) LIKE '%encord%' OR lower(name) LIKE '%encord%'"
):
    print(dict(x))
conn.close()
