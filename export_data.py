import os
import pandas as pd

from db import get_db, list_assets, Rental, UsageLog

OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "data")


def export_assets(db):
	rows = []
	for a in list_assets(db):
		rows.append({
			"id": a.id,
			"uuid": a.uuid,
			"name": a.name,
			"type": a.type,
			"status": a.status,
			"home_site": a.home_site.name if a.home_site else None,
			"serial_number": a.serial_number,
			"created_at": a.created_at,
		})
	df = pd.DataFrame(rows)
	path = os.path.join(OUTPUT_DIR, "assets.csv")
	df.to_csv(path, index=False)
	return path


def export_rentals(db):
	rents = db.query(Rental).order_by(Rental.checked_out_at.desc()).all()
	rows = []
	for r in rents:
		rows.append({
			"id": r.id,
			"asset_id": r.asset_id,
			"asset": r.asset.name if r.asset else None,
			"site_id": r.site_id,
			"site": r.site.name if r.site else None,
			"checked_out_by": r.checked_out_by,
			"checked_out_at": r.checked_out_at,
			"expected_return_at": r.expected_return_at,
			"returned_at": r.returned_at,
			"active": r.active,
		})
	df = pd.DataFrame(rows)
	path = os.path.join(OUTPUT_DIR, "rentals.csv")
	df.to_csv(path, index=False)
	return path


def export_usage_logs(db, limit: int | None = None):
	q = db.query(UsageLog).order_by(UsageLog.timestamp.desc())
	if limit:
		q = q.limit(int(limit))
	logs = q.all()
	rows = []
	for u in logs:
		rows.append({
			"id": u.id,
			"asset_id": u.asset_id,
			"asset": u.asset.name if u.asset else None,
			"timestamp": u.timestamp,
			"runtime_hours": u.runtime_hours,
			"idle_hours": u.idle_hours,
			"fuel_used_liters": u.fuel_used_liters,
			"location": u.location,
			"note": u.note,
		})
	df = pd.DataFrame(rows)
	path = os.path.join(OUTPUT_DIR, "usage_logs.csv")
	df.to_csv(path, index=False)
	return path


def main():
	os.makedirs(OUTPUT_DIR, exist_ok=True)
	db = get_db()
	p1 = export_assets(db)
	p2 = export_rentals(db)
	p3 = export_usage_logs(db)
	print("Exported:")
	print(" -", p1)
	print(" -", p2)
	print(" -", p3)


if __name__ == "__main__":
	main()
