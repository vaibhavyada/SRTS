from __future__ import annotations

import datetime as dt
from typing import Optional, List

from sqlalchemy import Column, Integer, String, DateTime, Float, ForeignKey, create_engine, func, Boolean
from sqlalchemy.orm import declarative_base, relationship, sessionmaker, Session

DATABASE_URL = "sqlite:///srtS.db"

engine = create_engine(
	DATABASE_URL,
	connect_args={"check_same_thread": False},
	echo=False,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


class Site(Base):
	__tablename__ = "sites"

	id = Column(Integer, primary_key=True)
	name = Column(String, unique=True, nullable=False)
	location = Column(String, nullable=True)

	assets = relationship("Asset", back_populates="home_site")
	rentals = relationship("Rental", back_populates="site")


class Asset(Base):
	__tablename__ = "assets"

	id = Column(Integer, primary_key=True)
	uuid = Column(String, unique=True, nullable=False)
	name = Column(String, nullable=False)
	type = Column(String, nullable=False)
	serial_number = Column(String, unique=True, nullable=True)
	home_site_id = Column(Integer, ForeignKey("sites.id"))
	status = Column(String, default="available")  # available, rented, maintenance
	last_known_location = Column(String, nullable=True)
	created_at = Column(DateTime, default=func.now())

	home_site = relationship("Site", back_populates="assets")
	rentals = relationship("Rental", back_populates="asset")
	usage_logs = relationship("UsageLog", back_populates="asset")


class Rental(Base):
	__tablename__ = "rentals"

	id = Column(Integer, primary_key=True)
	asset_id = Column(Integer, ForeignKey("assets.id"), nullable=False)
	site_id = Column(Integer, ForeignKey("sites.id"), nullable=False)
	checked_out_by = Column(String, nullable=False)
	checked_out_at = Column(DateTime, default=func.now())
	expected_return_at = Column(DateTime, nullable=True)
	returned_at = Column(DateTime, nullable=True)
	active = Column(Boolean, default=True)

	asset = relationship("Asset", back_populates="rentals")
	site = relationship("Site", back_populates="rentals")


class UsageLog(Base):
	__tablename__ = "usage_logs"

	id = Column(Integer, primary_key=True)
	asset_id = Column(Integer, ForeignKey("assets.id"), nullable=False)
	timestamp = Column(DateTime, default=func.now())
	runtime_hours = Column(Float, default=0.0)
	fuel_used_liters = Column(Float, default=0.0)
	idle_hours = Column(Float, default=0.0)
	location = Column(String, nullable=True)
	note = Column(String, nullable=True)

	asset = relationship("Asset", back_populates="usage_logs")


class Alert(Base):
	__tablename__ = "alerts"

	id = Column(Integer, primary_key=True)
	type = Column(String, nullable=False)  # overdue, anomaly, maintenance
	message = Column(String, nullable=False)
	asset_id = Column(Integer, ForeignKey("assets.id"), nullable=True)
	created_at = Column(DateTime, default=func.now())
	resolved = Column(Boolean, default=False)


# Create tables
Base.metadata.create_all(bind=engine)


def get_db() -> Session:
	return SessionLocal()


# Data access helpers

def create_site(db: Session, name: str, location: Optional[str] = None) -> Site:
	site = Site(name=name, location=location)
	db.add(site)
	db.commit()
	db.refresh(site)
	return site


def create_asset(
	db: Session,
	uuid: str,
	name: str,
	asset_type: str,
	serial_number: Optional[str] = None,
	home_site_id: Optional[int] = None,
) -> Asset:
	asset = Asset(
		uuid=uuid,
		name=name,
		type=asset_type,
		serial_number=serial_number,
		home_site_id=home_site_id,
		status="available",
	)
	db.add(asset)
	db.commit()
	db.refresh(asset)
	return asset


def checkout_asset(
	db: Session,
	asset_id: int,
	site_id: int,
	checked_out_by: str,
	expected_return_at: Optional[dt.datetime] = None,
) -> Rental:
	asset = db.get(Asset, asset_id)
	if asset is None:
		raise ValueError("Asset not found")
	if asset.status == "rented":
		raise ValueError("Asset already rented")
	rental = Rental(
		asset_id=asset_id,
		site_id=site_id,
		checked_out_by=checked_out_by,
		expected_return_at=expected_return_at,
		active=True,
	)
	asset.status = "rented"
	db.add(rental)
	db.commit()
	db.refresh(rental)
	return rental


def checkin_asset(db: Session, rental_id: int) -> Rental:
	rental = db.get(Rental, rental_id)
	if rental is None:
		raise ValueError("Rental not found")
	if rental.returned_at is not None:
		return rental
	rental.returned_at = dt.datetime.utcnow()
	rental.active = False
	asset = db.get(Asset, rental.asset_id)
	asset.status = "available"
	db.commit()
	db.refresh(rental)
	return rental


def log_usage(
	db: Session,
	asset_id: int,
	runtime_hours: float = 0.0,
	fuel_used_liters: float = 0.0,
	idle_hours: float = 0.0,
	location: Optional[str] = None,
	note: Optional[str] = None,
	at: Optional[dt.datetime] = None,
) -> UsageLog:
	entry = UsageLog(
		asset_id=asset_id,
		runtime_hours=runtime_hours,
		fuel_used_liters=fuel_used_liters,
		idle_hours=idle_hours,
		location=location,
		note=note,
		timestamp=at or dt.datetime.utcnow(),
	)
	db.add(entry)
	db.commit()
	db.refresh(entry)
	return entry


def open_rentals(db: Session) -> List[Rental]:
	return db.query(Rental).filter(Rental.active == True).order_by(Rental.checked_out_at.desc()).all()


def overdue_rentals(db: Session) -> List[Rental]:
	now = dt.datetime.utcnow()
	return (
		db.query(Rental)
		.filter(Rental.active == True)
		.filter(Rental.expected_return_at != None)
		.filter(Rental.expected_return_at < now)
		.order_by(Rental.expected_return_at.asc())
		.all()
	)


def list_assets(db: Session) -> List[Asset]:
	return db.query(Asset).order_by(Asset.name.asc()).all()


def asset_utilization_last_days(db: Session, asset_id: int, days: int = 7) -> float:
	cutoff = dt.datetime.utcnow() - dt.timedelta(days=days)
	rows = (
		db.query(func.sum(UsageLog.runtime_hours))
		.filter(UsageLog.asset_id == asset_id)
		.filter(UsageLog.timestamp >= cutoff)
		.scalar()
	)
	return float(rows or 0.0)


def latest_usage(db: Session, limit: int = 20) -> List[UsageLog]:
	return db.query(UsageLog).order_by(UsageLog.timestamp.desc()).limit(limit).all()
