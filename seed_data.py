import uuid
import random
import datetime as dt

from db import get_db, create_site, create_asset, checkout_asset, log_usage


def seed():
	db = get_db()
	# Sites
	sites = [
		create_site(db, name="Alpha Quarry", location="Rajasthan"),
		create_site(db, name="Bravo Dam", location="Maharashtra"),
		create_site(db, name="Charlie Highway", location="UP"),
	]
	# Assets
	asset_types = [
		("Excavator", "CAT-320"),
		("Bulldozer", "Komatsu-D85"),
		("Generator", "Kirloskar-125kVA"),
		("Crane", "Tata-25T"),
	]
	assets = []
	for i in range(10):
		atype, model = random.choice(asset_types)
		a = create_asset(
			db,
			uuid=str(uuid.uuid4())[:8],
			name=f"{atype} {i+1}",
			asset_type=atype,
			serial_number=f"SN{i+1000}",
			home_site_id=random.choice(sites).id,
		)
		assets.append(a)

	# Random checkouts for half the assets
	for a in random.sample(assets, k=len(assets)//2):
		site = random.choice(sites)
		expected = dt.datetime.utcnow() + dt.timedelta(days=random.randint(1, 7))
		checkout_asset(db, a.id, site.id, checked_out_by=random.choice(["Amit", "Riya", "Vikram"]).title(), expected_return_at=expected)

	# Usage logs
	for a in assets:
		for d in range(14):
			when = dt.datetime.utcnow() - dt.timedelta(days=d)
			runtime = max(0.0, random.gauss(3.0, 1.5))
			idle = max(0.0, random.gauss(1.0, 0.5))
			fuel = max(0.0, runtime * random.uniform(3.0, 6.0))
			log_usage(db, a.id, runtime_hours=runtime, idle_hours=idle, fuel_used_liters=fuel, location=random.choice(["Alpha Quarry", "Bravo Dam", "Charlie Highway"]), at=when)

	print("Seeded sample data.")


if __name__ == "__main__":
	seed()
