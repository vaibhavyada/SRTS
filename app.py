import datetime as dt
from typing import Optional

import pandas as pd
import streamlit as st

from db import (
	get_db,
	list_assets,
	open_rentals,
	overdue_rentals,
	latest_usage,
	checkout_asset,
	checkin_asset,
	log_usage,
	asset_utilization_last_days,
	Site,
	Asset,
	Rental,
	UsageLog,
	Alert,
	sessionmaker,
)

import qrcode
from io import BytesIO
import math

st.set_page_config(page_title="SRTS - Smart Rental Tracking", layout="wide")
st.title("Smart Rental Tracking System")

# DB session per run
db = get_db()

# Config
UNDER_UTIL_THRESHOLD_HOURS_7D = 5.0
SERVICE_INTERVAL_HOURS = 250.0


def dataframe_assets():
	assets = list_assets(db)
	rows = []
	for a in assets:
		util7 = round(asset_utilization_last_days(db, a.id, 7), 2)
		rows.append({
			"ID": a.id,
			"UUID": a.uuid,
			"Name": a.name,
			"Type": a.type,
			"Status": a.status,
			"Home Site": a.home_site.name if a.home_site else "-",
			"Last Location": a.last_known_location or "-",
			"Created": a.created_at,
			"Utilization (7d hrs)": util7,
			"Under-utilized": "Yes" if util7 < UNDER_UTIL_THRESHOLD_HOURS_7D else "No",
		})
	return pd.DataFrame(rows)


def dataframe_rentals(rentals):
	rows = []
	for r in rentals:
		rows.append({
			"Rental ID": r.id,
			"Asset": f"{r.asset.name} ({r.asset.type})",
			"Site": r.site.name if r.site else "-",
			"Checked Out By": r.checked_out_by,
			"Checked Out At": r.checked_out_at,
			"Expected Return": r.expected_return_at,
			"Active": r.active,
		})
	return pd.DataFrame(rows)


def dataframe_usage(logs):
	rows = []
	for u in logs:
		rows.append({
			"Asset": u.asset.name,
			"Timestamp": u.timestamp,
			"Runtime (h)": u.runtime_hours,
			"Idle (h)": u.idle_hours,
			"Fuel (L)": u.fuel_used_liters,
			"Location": u.location or "-",
			"Note": u.note or "",
		})
	return pd.DataFrame(rows)


# Forecasting helpers

def daily_runtime_hours(db, asset_id: int, history_days: int = 30) -> pd.Series:
	cutoff = dt.datetime.utcnow() - dt.timedelta(days=history_days)
	logs = (
		db.query(UsageLog)
		.filter(UsageLog.asset_id == asset_id)
		.filter(UsageLog.timestamp >= cutoff)
		.order_by(UsageLog.timestamp.asc())
		.all()
	)
	if not logs:
		return pd.Series(dtype=float)
	data = {}
	for u in logs:
		d = u.timestamp.date()
		data[d] = data.get(d, 0.0) + float(u.runtime_hours or 0.0)
	idx = pd.date_range(start=min(data.keys()), end=max(data.keys()), freq="D")
	series = pd.Series({pd.to_datetime(k): v for k, v in data.items()}, index=idx).fillna(0.0)
	return series


def simple_exponential_smoothing(series: pd.Series, alpha: float = 0.5) -> float:
	if series.empty:
		return 0.0
	level = float(series.iloc[0])
	for x in series.iloc[1:]:
		level = alpha * float(x) + (1 - alpha) * level
	return level


# Styling helpers

def _status_style(val: str) -> str:
	v = (val or "").lower()
	if v == "available":
		return "background-color:#e6ffe6;color:#0a7a0a;font-weight:600;"
	if v == "rented":
		return "background-color:#e6f0ff;color:#0a43a7;font-weight:600;"
	if v == "maintenance":
		return "background-color:#f2f2f2;color:#555;"
	return ""


def _underutil_style(val: str) -> str:
	if (val or "").lower() == "yes":
		return "background-color:#fff6e6;color:#a15c00;font-weight:600;"
	return ""


def _to_naive(ts) -> pd.Timestamp:
	"""Return a timezone-naive pandas Timestamp for robust comparisons."""
	t = pd.to_datetime(ts)
	try:
		return t.tz_localize(None)
	except (TypeError, AttributeError):
		return t


def _overdue_row_style(row: pd.Series) -> list[str]:
	try:
		exp = row.get("Expected Return")
		active = bool(row.get("Active", False))
		if pd.notna(exp) and active:
			exp_naive = _to_naive(exp)
			now_naive = _to_naive(pd.Timestamp.utcnow())
			if exp_naive < now_naive:
				return ["background-color:#ffe6e6;color:#b30000;font-weight:600;" for _ in row]
	except Exception:
		pass
	return ["" for _ in row]


def style_assets(df: pd.DataFrame):
	if df.empty:
		return df.style
	return df.style.applymap(_status_style, subset=["Status"]).applymap(_underutil_style, subset=["Under-utilized"])


def style_rentals(df: pd.DataFrame):
	if df.empty:
		return df.style
	return df.style.apply(_overdue_row_style, axis=1)


def make_qr_png(data: str) -> bytes:
	qr = qrcode.QRCode(version=1, box_size=4, border=1)
	qr.add_data(data)
	qr.make(fit=True)
	img = qr.make_image(fill_color="black", back_color="white")
	buf = BytesIO()
	img.save(buf, format="PNG")
	return buf.getvalue()


tab_dashboard, tab_checkout, tab_usage, tab_alerts, tab_forecast, tab_anomaly, tab_maint, tab_data = st.tabs([
	"Dashboard",
	"Check-in/Check-out",
	"Usage Logging",
	"Alerts",
	"Forecasting",
	"Anomalies",
	"Maintenance",
	"Data",
])

with tab_dashboard:
	# Header controls: filters and refresh/export
	st.caption("Filters and exports")
	site_list = [s.name for s in db.query(Site).all()]
	type_list = sorted(list(set([a.type for a in list_assets(db)])))
	status_list = ["available", "rented", "maintenance"]
	colf1, colf2, colf3, colf4, colf5 = st.columns([2,2,2,2,2])
	with colf1:
		f_site = st.multiselect("Site", options=site_list, default=site_list, key="filter_site")
	with colf2:
		f_type = st.multiselect("Type", options=type_list, default=type_list, key="filter_type")
	with colf3:
		f_status = st.multiselect("Status", options=status_list, default=status_list, key="filter_status")
	with colf4:
		f_underutil = st.checkbox("Under-utilized only", value=False, key="filter_underutil")
	with colf5:
		if st.button("Refresh now", key="refresh_dashboard"):
			st.rerun()

	assets_df = dataframe_assets()
	# Apply filters
	if f_site:
		assets_df = assets_df[assets_df["Home Site"].isin(f_site)]
	if f_type:
		assets_df = assets_df[assets_df["Type"].isin(f_type)]
	if f_status:
		assets_df = assets_df[assets_df["Status"].str.lower().isin([s.lower() for s in f_status])]
	if f_underutil:
		assets_df = assets_df[assets_df["Under-utilized"] == "Yes"]

	# KPI deltas
	total_assets = len(assets_df)
	open_r = open_rentals(db)
	overdue_list = overdue_rentals(db)
	active_rentals = len(open_r)
	overdue = len(overdue_list)
	util7 = round(assets_df["Utilization (7d hrs)"].sum(), 1)
	# Compute deltas: compare last 7d vs previous 7d across all assets
	def _sum_runtime(days_back_start: int, days: int) -> float:
		start = dt.datetime.utcnow() - dt.timedelta(days=days_back_start)
		end = dt.datetime.utcnow() - dt.timedelta(days=days_back_start - days)
		total = 0.0
		for a_id in assets_df["ID"].tolist():
			# Sum UsageLog runtime within window
			rows = (
				db.query(UsageLog)
				.filter(UsageLog.asset_id == a_id)
				.filter(UsageLog.timestamp >= start)
				.filter(UsageLog.timestamp < end)
				.all()
			)
			for r in rows:
				total += float(r.runtime_hours or 0.0)
		return round(total, 1)
	last7 = _sum_runtime(7, 7)
	prev7 = _sum_runtime(14, 7)
	delta_runtime = last7 - prev7

	col1, col2, col3, col4, col5 = st.columns(5)
	with col1:
		st.metric("Total Assets", total_assets)
	with col2:
		st.metric("Active Rentals", active_rentals)
	with col3:
		st.metric("Overdue", overdue)
	with col4:
		st.metric("Total Runtime (7d hrs)", util7, delta=f"{delta_runtime:+.1f} vs prev 7d")
	with col5:
		st.caption(f"Last updated: {dt.datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC")

	st.subheader("Assets Status")
	st.dataframe(style_assets(assets_df), use_container_width=True)
	st.download_button("Export assets CSV", data=assets_df.to_csv(index=False), file_name="assets.csv")

	st.subheader("Open Rentals")
	open_df = dataframe_rentals(open_r)
	if f_site:
		open_df = open_df[open_df["Site"].isin(f_site)]
	st.dataframe(style_rentals(open_df), use_container_width=True)
	st.download_button("Export open rentals CSV", data=open_df.to_csv(index=False), file_name="open_rentals.csv")

	st.subheader("Latest Usage Logs")
	usage_df = dataframe_usage(latest_usage(db, 25))
	st.dataframe(usage_df, use_container_width=True)
	st.download_button("Export usage CSV", data=usage_df.to_csv(index=False), file_name="usage_logs.csv")

	# Quick asset detail panel
	st.subheader("Quick Asset Detail")
	asset_names = [f"{row['ID']} - {row['Name']}" for _, row in assets_df.iterrows()]
	sel_name = st.selectbox("Asset", asset_names, key="asset_detail_select") if asset_names else None
	if sel_name:
		asset_id = int(sel_name.split(" - ")[0])
		asset_obj = next((a for a in list_assets(db) if a.id == asset_id), None)
		if asset_obj:
			with st.expander("Details", expanded=True):
				st.write({
					"ID": asset_obj.id,
					"UUID": asset_obj.uuid,
					"Name": asset_obj.name,
					"Type": asset_obj.type,
					"Status": asset_obj.status,
					"Home Site": asset_obj.home_site.name if asset_obj.home_site else "-",
				})
				st.image(make_qr_png(asset_obj.uuid), caption=f"QR: {asset_obj.uuid}")
				st.caption("Last 7 days runtime hours")
				st.bar_chart(daily_runtime_hours(db, asset_obj.id, history_days=7))

with tab_checkout:
	st.subheader("Check-out Asset")
	assets = list_assets(db)
	asset_options = {f"{a.name} (#{a.id}, {a.status})": a for a in assets}
	selected_checkout = st.selectbox("Select Asset", list(asset_options.keys()), key="checkout_asset_select") if asset_options else None
	if selected_checkout:
		asset = asset_options[selected_checkout]
		if asset.status == "rented":
			st.warning("Asset already rented.")
		else:
			# QR code view for the asset (simulate sticker)
			with st.expander("Asset QR (UUID)"):
				st.image(make_qr_png(asset.uuid), caption=f"Scan code: {asset.uuid}")
			# Choose site and operator
			sites = db.query(Site).all()
			site_options = {f"{s.id} - {s.name}": s for s in sites}
			colA, colB = st.columns(2)
			with colA:
				selected_site_key = st.selectbox("Site", list(site_options.keys()), key="checkout_site_select") if site_options else None
			with colB:
				user = st.text_input("Checked out by", value="Operator-1")
			return_days = st.slider("Days until expected return", 1, 30, 7)
			if st.button("Confirm Check-out", key="confirm_checkout") and selected_site_key:
				try:
					ret_at = dt.datetime.utcnow() + dt.timedelta(days=int(return_days))
					site_id = site_options[selected_site_key].id
					checkout_asset(db, asset.id, int(site_id), user, expected_return_at=ret_at)
					st.success("Checked out successfully")
					st.rerun()
				except Exception as e:
					st.error(str(e))

	st.caption("Scan simulation: paste a code to auto-select asset or check-in by UUID")
	colS1, colS2 = st.columns(2)
	with colS1:
		scan_code = st.text_input("Scan code (asset UUID)", value="", key="scan_select_code")
		if st.button("Select by Scan", key="btn_select_by_scan") and scan_code:
			match = next((a for a in assets if a.uuid == scan_code.strip()), None)
			if match:
				st.session_state["selected_asset_uuid"] = match.uuid
				st.success(f"Selected asset: {match.name}")
				st.rerun()
			else:
				st.error("No asset found for this code")
	with colS2:
		scan_checkin = st.text_input("Scan to Check-in (asset UUID)", value="", key="scan_checkin_code")
		if st.button("Check-in by Scan", key="btn_checkin_by_scan") and scan_checkin:
			match = next((r for r in open_rentals(db) if r.asset.uuid == scan_checkin.strip()), None)
			if match:
				checkin_asset(db, match.id)
				st.success(f"Checked in rental {match.id} for asset {match.asset.name}")
				st.rerun()
			else:
				st.error("No open rental for this asset code")

	# If session selected asset exists, show it as preselected info
	if st.session_state.get("selected_asset_uuid"):
		sel = next((a for a in assets if a.uuid == st.session_state["selected_asset_uuid"]), None)
		if sel:
			st.info(f"Scanned selection: {sel.name} (#{sel.id})")

	st.divider()
	st.subheader("Check-in Asset")
	rents = open_rentals(db)
	rent_options = {f"{r.id} - {r.asset.name} at {r.site.name if r.site else '-'}": r for r in rents}
	selected_rental = st.selectbox("Open Rental", list(rent_options.keys()), key="open_rental_select") if rent_options else None
	if selected_rental and st.button("Confirm Check-in", key="confirm_checkin"):
		try:
			checkin_asset(db, rent_options[selected_rental].id)
			st.success("Checked in successfully")
			st.rerun()
		except Exception as e:
			st.error(str(e))

with tab_usage:
	st.subheader("Log Usage")
	assets = list_assets(db)
	asset_map = {f"{a.id} - {a.name}": a for a in assets}
	asset_key = st.selectbox("Asset", list(asset_map.keys()), key="usage_asset_select") if asset_map else None
	if asset_key:
		col1, col2, col3 = st.columns(3)
		with col1:
			runtime = st.number_input("Runtime (hours)", min_value=0.0, value=1.0, step=0.25)
		with col2:
			idle = st.number_input("Idle (hours)", min_value=0.0, value=0.2, step=0.1)
		with col3:
			fuel = st.number_input("Fuel used (L)", min_value=0.0, value=4.0, step=0.5)
		loc = st.text_input("Location", value=asset_map[asset_key].home_site.name if asset_map[asset_key].home_site else "Site")
		note = st.text_input("Note", value="")
		if st.button("Add Usage Log", key="add_usage_log"):
			log_usage(db, asset_map[asset_key].id, runtime_hours=float(runtime), idle_hours=float(idle), fuel_used_liters=float(fuel), location=loc, note=note)
			st.success("Usage logged.")
			st.rerun()

	st.divider()
	st.subheader("Recent Usage")
	st.dataframe(dataframe_usage(latest_usage(db, 50)), use_container_width=True)

with tab_alerts:
	st.subheader("Overdue Rentals")
	ods = overdue_rentals(db)
	if not ods:
		st.info("No overdue rentals.")
	else:
		st.dataframe(style_rentals(dataframe_rentals(ods)), use_container_width=True)

	st.subheader("Reminder Runner (stub)")
	st.caption("Creates Alert records for overdue rentals (demo; replace with email/SMS webhook)")
	if st.button("Run reminders now", key="btn_run_reminders"):
		created = 0
		for r in overdue_rentals(db):
			try:
				a = Alert(type="overdue", message=f"Asset {r.asset.name} is overdue", asset_id=r.asset_id)
				db.add(a)
				created += 1
			except Exception:
				pass
		db.commit()
		st.success(f"Created {created} reminder alert(s)")

with tab_forecast:
	st.subheader("Demand Forecast (Simple Exponential Smoothing)")
	colA, colB, colC = st.columns(3)
	with colA:
		alpha = st.slider("Alpha (smoothing)", min_value=0.05, max_value=0.95, value=0.4, step=0.05, key="alpha_slider")
	with colB:
		history_days = st.slider("History window (days)", min_value=7, max_value=90, value=30, step=1, key="hist_window_slider")
	with colC:
		horizon_days = st.slider("Forecast horizon (days)", min_value=1, max_value=30, value=7, step=1, key="horizon_slider")

	assets = list_assets(db)
	rows = []
	for a in assets:
		series = daily_runtime_hours(db, a.id, history_days=history_days)
		if series.empty:
			level = 0.0
			last7 = asset_utilization_last_days(db, a.id, 7)
			pred_next = float(last7) * (horizon_days / 7.0)
		else:
			level = simple_exponential_smoothing(series, alpha=float(alpha))
			pred_next = float(level) * float(horizon_days)
		rows.append({
			"Asset": a.name,
			"Type": a.type,
			"SES Level (hrs/day)": round(level, 2),
			"Predicted Next (hrs)": round(pred_next, 2),
			"History Days": history_days,
			"Alpha": alpha,
		})
	st.dataframe(pd.DataFrame(rows), use_container_width=True)

with tab_anomaly:
	st.subheader("Anomaly Detection (Demo Rules)")
	st.caption("Flags: idle>runtime, long idle>5h, rented but no usage in 3d")
	logs = latest_usage(db, 500)
	assets = list_assets(db)
	asset_last_log = {}
	for u in logs:
		asset_last_log[u.asset_id] = max(asset_last_log.get(u.asset_id, u.timestamp), u.timestamp)
	rows = []
	now = dt.datetime.utcnow()
	open_r = {r.asset_id: r for r in open_rentals(db)}
	for a in assets:
		# last usage
		last = asset_last_log.get(a.id)
		no_usage_3d = a.id in open_r and (last is None or (now - last).days >= 3)
		# aggregate last 1 day
		total_runtime_1d = asset_utilization_last_days(db, a.id, 1)
		# approximate idle by last 1 day logs from latest_usage df
		idle_est = 0.0
		for u in logs:
			if u.asset_id == a.id and (now - u.timestamp).days < 1:
				idle_est += u.idle_hours
				
		flag_idle_gt_runtime = idle_est > total_runtime_1d and (idle_est + total_runtime_1d) > 0.5
		flag_long_idle = idle_est > 5.0
		if no_usage_3d or flag_idle_gt_runtime or flag_long_idle:
			rows.append({
				"Asset": a.name,
				"Type": a.type,
				"Open Rental": "Yes" if a.id in open_r else "No",
				"Last Usage": last,
				"Idle 24h (est)": round(idle_est, 2),
				"Runtime 24h": round(total_runtime_1d, 2),
				"Flags": ", ".join([
					"No usage 3d" if no_usage_3d else "",
					"Idle>Runtime" if flag_idle_gt_runtime else "",
					"Idle>5h" if flag_long_idle else "",
				]).strip(", ").replace(", ,", ", "),
			})
	if rows:
		st.dataframe(pd.DataFrame(rows), use_container_width=True)
	else:
		st.info("No anomalies detected by demo rules.")

with tab_maint:
	st.subheader("Predictive Maintenance")
	st.caption("Estimates hours to next service and flags high-risk assets using runtime, idle ratio, and fuel/hour trends.")
	colm1, colm2, colm3 = st.columns(3)
	with colm1:
		service_interval = st.number_input("Service interval (hours)", min_value=50.0, value=SERVICE_INTERVAL_HOURS, step=50.0, key="svc_interval")
	with colm2:
		history_days = st.slider("History window (days)", min_value=14, max_value=120, value=60, step=1, key="svc_hist")
	with colm3:
		risk_idle_weight = st.slider("Idle weight", min_value=0.0, max_value=2.0, value=0.7, step=0.1, key="idle_wt")
	
	st.markdown("---")
	st.caption("Optional ML scoring (demo without external libs)")
	colml1, colml2, colml3, colml4, colml5 = st.columns(5)
	with colml1:
		use_ml = st.checkbox("Use ML risk (30d)", value=True, key="use_ml")
	with colml2:
		w_idle = st.number_input("w_idle", value=1.2, step=0.1, key="w_idle")
	with colml3:
		w_fuel = st.number_input("w_fuel", value=0.8, step=0.1, key="w_fuel")
	with colml4:
		w_service = st.number_input("w_service", value=1.5, step=0.1, key="w_service")
	with colml5:
		w_runtime = st.number_input("w_runtime", value=0.4, step=0.1, key="w_runtime")
	b0 = st.number_input("bias (b0)", value=-1.0, step=0.1, key="b0")

	assets = list_assets(db)
	rows = []
	for a in assets:
		# Gather history
		cutoff = dt.datetime.utcnow() - dt.timedelta(days=int(history_days))
		logs = (
			db.query(UsageLog)
			.filter(UsageLog.asset_id == a.id)
			.filter(UsageLog.timestamp >= cutoff)
			.order_by(UsageLog.timestamp.asc())
			.all()
		)
		if not logs:
			avg_daily_runtime = 0.0
			avg_idle_ratio = 0.0
			fuel_per_hour = 0.0
		else:
			# Daily runtime
			series = daily_runtime_hours(db, a.id, history_days=int(history_days))
			avg_daily_runtime = float(series.mean()) if not series.empty else 0.0
			# Ratios
			total_runtime = sum(float(l.runtime_hours or 0.0) for l in logs)
			total_idle = sum(float(l.idle_hours or 0.0) for l in logs)
			total_fuel = sum(float(l.fuel_used_liters or 0.0) for l in logs)
			avg_idle_ratio = float(total_idle / (total_runtime + 1e-6)) if total_runtime > 0 else 0.0
			fuel_per_hour = float(total_fuel / (total_runtime + 1e-6)) if total_runtime > 0 else 0.0
		# Cumulative runtime overall (approx)
		cum_runtime = sum(float(l.runtime_hours or 0.0) for l in db.query(UsageLog).filter(UsageLog.asset_id == a.id).all())
		used_since_last_service = cum_runtime % float(service_interval)
		hours_to_service = max(0.0, float(service_interval) - used_since_last_service)
		# Estimate days to service by daily runtime pace
		days_to_service = (hours_to_service / (avg_daily_runtime + 1e-6)) if avg_daily_runtime > 0 else float("inf")
		rec_service_date = (dt.datetime.utcnow() + dt.timedelta(days=days_to_service)) if days_to_service != float("inf") else None
		# Risk score (0-100): higher if idle ratio high and fuel/hour high, and if service is near
		idle_score = min(1.0, avg_idle_ratio) * risk_idle_weight
		fuel_norm = min(1.0, fuel_per_hour / 10.0)  # assume 10 L/h baseline upper bound
		service_urgency = 0.0 if hours_to_service > (0.3 * float(service_interval)) else (1.0 - (hours_to_service / (0.3 * float(service_interval) + 1e-6)))
		risk_score = int(min(100.0, (idle_score * 40.0) + (fuel_norm * 30.0) + (service_urgency * 30.0)))
		# ML probability (demo logistic)
		if use_ml:
			# Normalize avg_daily_runtime roughly to [0,1] by dividing by 8h/day typical
			runtime_norm = min(1.0, avg_daily_runtime / 8.0)
			z = (
				b0
				+ w_idle * idle_score  # already 0..~2 due to weight; acceptable for demo
				+ w_fuel * fuel_norm
				+ w_service * service_urgency
				+ w_runtime * runtime_norm
			)
			prob_30d = 1.0 / (1.0 + math.exp(-z))
		else:
			prob_30d = None
		# Parts and recommendation
		parts_by_type = {
			"Excavator": "Hydraulic filter, engine oil, air filter",
			"Bulldozer": "Track tension check, engine oil, coolant",
			"Generator": "Oil filter, fuel filter, spark plugs",
			"Crane": "Wire rope inspection, hydraulic oil, brake pads",
		}
		rec_parts = parts_by_type.get(a.type, "General service kit")
		rec_site = a.home_site.name if a.home_site else "Nearest service site"
		row = {
			"Asset": a.name,
			"Type": a.type,
			"Avg daily runtime (h)": round(avg_daily_runtime, 2),
			"Idle/runtime ratio": round(avg_idle_ratio, 2),
			"Fuel per hour (L/h)": round(fuel_per_hour, 2),
			"Hours to service": round(hours_to_service, 1),
			"Service by": rec_service_date.strftime("%Y-%m-%d") if rec_service_date else "N/A",
			"Risk": risk_score,
			"Recommended parts": rec_parts,
			"Service at": rec_site,
		}
		if prob_30d is not None:
			row["ML Risk 30d"] = round(prob_30d * 100.0, 1)
		rows.append(row)
	maint_df = pd.DataFrame(rows)
	if not maint_df.empty:
		# Sort: prefer ML risk if present, else Risk
		sort_cols = [c for c in ["ML Risk 30d", "Risk", "Hours to service"] if c in maint_df.columns]
		ascending = [False, False, True][:len(sort_cols)]
		maint_df = maint_df.sort_values(sort_cols, ascending=ascending)
		st.dataframe(maint_df, use_container_width=True)
		st.download_button("Export maintenance queue CSV", data=maint_df.to_csv(index=False), file_name="maintenance_queue.csv")
	else:
		st.info("No data to compute maintenance recommendations.")

with tab_data:
	st.subheader("Synthetic Dataset (Current DB Snapshot)")
	# Assets
	st.markdown("#### Assets")
	assets = list_assets(db)
	rows_a = []
	for a in assets:
		rows_a.append({
			"id": a.id,
			"uuid": a.uuid,
			"name": a.name,
			"type": a.type,
			"status": a.status,
			"home_site": a.home_site.name if a.home_site else None,
			"serial_number": a.serial_number,
			"created_at": a.created_at,
		})
	df_a = pd.DataFrame(rows_a)
	st.dataframe(df_a, use_container_width=True)
	st.download_button("Download assets.csv", data=df_a.to_csv(index=False), file_name="assets.csv")

	# Rentals (all)
	st.markdown("#### Rentals (all)")
	rents = db.query(Rental).order_by(Rental.checked_out_at.desc()).all()
	rows_r = []
	for r in rents:
		rows_r.append({
			"id": r.id,
			"asset": r.asset.name if r.asset else None,
			"asset_id": r.asset_id,
			"site": r.site.name if r.site else None,
			"site_id": r.site_id,
			"checked_out_by": r.checked_out_by,
			"checked_out_at": r.checked_out_at,
			"expected_return_at": r.expected_return_at,
			"returned_at": r.returned_at,
			"active": r.active,
		})
	df_r = pd.DataFrame(rows_r)
	st.dataframe(df_r, use_container_width=True)
	st.download_button("Download rentals.csv", data=df_r.to_csv(index=False), file_name="rentals.csv")

	# Usage logs (latest 1000)
	st.markdown("#### Usage Logs (latest 1000)")
	logs = db.query(UsageLog).order_by(UsageLog.timestamp.desc()).limit(1000).all()
	rows_u = []
	for u in logs:
		rows_u.append({
			"id": u.id,
			"asset": u.asset.name if u.asset else None,
			"asset_id": u.asset_id,
			"timestamp": u.timestamp,
			"runtime_hours": u.runtime_hours,
			"idle_hours": u.idle_hours,
			"fuel_used_liters": u.fuel_used_liters,
			"location": u.location,
			"note": u.note,
		})
	df_u = pd.DataFrame(rows_u)
	st.dataframe(df_u, use_container_width=True)
	st.download_button("Download usage_logs.csv", data=df_u.to_csv(index=False), file_name="usage_logs.csv")
