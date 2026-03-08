
from flask import Flask, request, redirect, render_template, session, url_for, jsonify
import gspread
from oauth2client.service_account import ServiceAccountCredentials
from datetime import datetime, timedelta
import re
import os
import json
import io
import pandas as pd
import matplotlib.pyplot as plt
import base64
from io import BytesIO
from flask import send_file
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

app = Flask(__name__)
app.secret_key = os.urandom(24)

SPREADSHEET_ID = "1QRDGEM0os-doQnIizP2ONXElI6fqqpqM1ZhoaolcWHE"
# ====== MANUAL VIOLATIONS SYSTEM ======
DB_SYSTEM_ID = "10bTXTuyhm9RrfUsYM7biSD5EbjHfF_zkNIENFSnrYAE"
DB_SHEET_NAME = "Database"

GOOGLE_JSON = "fleetautoupdate-2c16e899b152.json"

VIOL_SHEET = "Speed Violations"
USERS_AG = "ETIT_Users"
USERS_SALAM = "ETIT_Users_SB"
DASHBOARD_USERS = "Dashboard_Users"


# ================= NORMALIZE =================
def normalize_plate(p):
    if not p:
        return ""

    p = str(p)
    p = p.replace("ى", "ي").replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه")
    p = re.sub(r"[()\-\u2010\u2011\u2012\u2013\u2014]", " ", p)
    p = re.sub(r"\s+", " ", p).strip()

    p_digits = p.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    numbers = re.findall(r"\d+", p_digits)
    letters = re.findall(r"[ء-ي]", p)

    return f"{' '.join(sorted(letters))} {''.join(numbers)}".strip()


# ================= GOOGLE =================
def gsheet():
    creds = ServiceAccountCredentials.from_json_keyfile_name(
        GOOGLE_JSON,
        ["https://spreadsheets.google.com/feeds",
         "https://www.googleapis.com/auth/drive"]
    )
    return gspread.authorize(creds)


def find_col(header, name):
    for i, h in enumerate(header):
        if h.strip().lower() == name.lower():
            return i
    return None



# ================= DASHBOARD USERS =================
def load_dashboard_users():
    gc = gsheet()
    ws = gc.open_by_key(SPREADSHEET_ID).worksheet(DASHBOARD_USERS)

    data = ws.get_all_values()
    header, rows = data[0], data[1:]

    users = {}

    for r in rows:
        if len(r) < 4:
            continue

        username = r[0].strip()
        password = r[1].strip()
        role = r[2].strip()
        area = r[3].strip()

        users[username] = {
            "password": password,
            "role": role,
            "area": area
        }

    return users


# ================= LOGIN =================
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")

        users = load_dashboard_users()

        if username in users and users[username]["password"] == password:
            session["user"] = username
            session["role"] = users[username]["role"]
            session["area"] = users[username]["area"]

            return redirect(url_for("dashboard"))


        return "<h3>Invalid username or password</h3><a href='/login'>Back</a>"

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))



def collect_dashboard_records(days=7, region_filter="ALL", contractor_filter="All"):

    allowed, contractor_map, unit_map, region_map = load_users()

    ws = gsheet().open_by_key(SPREADSHEET_ID).worksheet(VIOL_SHEET)
    data = ws.get_all_values()
    header, rows = data[0], data[1:]

    plate_i = find_col(header, "PlateNo")
    time_i = find_col(header, "Enter Time")
    speed_i = find_col(header, "MaxSpeed")

    since = datetime.now() - timedelta(days=days)

    records = []

    for r in rows:

        if len(r) <= max(plate_i, time_i, speed_i):
            continue

        plate = normalize_plate(r[plate_i])

        if not plate or plate not in allowed:
            continue

        raw_time = r[time_i]

        dt = None
        for fmt in ("%d/%m/%Y %H:%M","%d/%m/%Y %H:%M:%S","%d-%m-%Y %H:%M:%S"):
            try:
                dt = datetime.strptime(raw_time, fmt)
                break
            except:
                continue

        if not dt or dt < since:
            continue

        speed_val = float(r[speed_i]) if r[speed_i] else 0

        if speed_val < 81:
            continue

        if region_filter != "ALL" and region_map.get(plate) != region_filter:
            continue

        if contractor_filter != "All" and contractor_map.get(plate) != contractor_filter:
            continue

        records.append({
            "Unit": unit_map.get(plate,"-"),
            "Plate": plate,
            "Speed": speed_val,
            "Date": dt.strftime("%d/%m/%Y %H:%M"),
            "Contractor": contractor_map.get(plate,"Unknown")
        })

    return records


# ================= LOAD USERS =================
def load_users():
    gc = gsheet()
    allowed = set()
    contractor = {}
    unit_map = {}
    region_map = {}

    for sheet_name, region in [(USERS_AG, "AG"), (USERS_SALAM, "SALAM")]:
        ws = gc.open_by_key(SPREADSHEET_ID).worksheet(sheet_name)
        data = ws.get_all_values()
        header, rows = data[0], data[1:]

        plate_i = find_col(header, "Plate No.")
        cont_i = find_col(header, "Contractors")
        unit_i = find_col(header, "Unit Name")

        for r in rows:
            if len(r) <= plate_i:
                continue

            plate = normalize_plate(r[plate_i])
            
            if plate:
                allowed.add(plate)
                contractor[plate] = r[cont_i] if cont_i is not None else "Unknown"
                unit_map[plate] = r[unit_i] if unit_i is not None else "-"
                region_map[plate] = region

    return allowed, contractor, unit_map, region_map

def load_areas():
    gc = gsheet()
    ws = gc.open_by_key(DB_SYSTEM_ID).worksheet("Areas")
    data = ws.get_all_values()
    header, rows = data[0], data[1:]

    areas = []
    for r in rows:
        if len(r) >= 3 and r[0].strip() and r[1].strip() and r[2].strip():
            areas.append({
                "en": r[0].strip(),
                "code": r[1].strip(),
                "ar": r[2].strip()
            })

    return areas



def load_contractors():
    gc = gsheet()
    ws = gc.open_by_key(DB_SYSTEM_ID).worksheet("Contractors")
    data = ws.get_all_values()
    header, rows = data[0], data[1:]

    contractors = {}

    for r in rows:
        if len(r) >= 2:
            name = r[0].strip()
            code = r[1].strip()
            if name:
                contractors[name] = code

    return contractors

# ================= MANUAL DB =================
def get_db_sheet():
    gc = gsheet()
    return gc.open_by_key(DB_SYSTEM_ID).worksheet(DB_SHEET_NAME)


def get_fine_not_embedded(violation, occurrence):
    sh = get_db_sheet()
    data = sh.get_all_values()

    for row in data[1:]:
        if len(row) > 15 and row[12].strip() == violation:
            if occurrence == 1:
                return row[13]
            elif occurrence == 2:
                return row[14]
            else:
                return row[15]
    return ""


def get_fine_embedded(occurrence):
    if occurrence == 1:
        return "One day"
    elif occurrence == 2:
        return "Two days"
    else:
        return "Three days"


def compute_occurrence(data):

    sh = get_db_sheet()
    rows = sh.get_all_values()[1:]

    contractor_type = data["contractorType"]
    violation = data["violation"]

    if contractor_type == "Embedded":
        key = data["payroll"]
    else:
        key = data["licenseNumber"]

    if not key:
        return {"error": "License Number is required"}

    previous = 0

    for r in rows:
        if len(r) < 12:
            continue

        if r[2].strip() == violation and r[9].strip() == contractor_type:

            if contractor_type == "Embedded" and r[11].strip() == key:
                previous += 1

            if contractor_type != "Embedded" and r[10].strip() == key:
                previous += 1

    expected = previous + 1

    if contractor_type == "Embedded":
        fine = get_fine_embedded(expected)
    else:
        fine = get_fine_not_embedded(violation, expected)

    expected_label = (
        "First Time" if expected == 1 else
        "Second Time" if expected == 2 else
        "Third Time"
    )

    return {
        "previous": previous,
        "expected": expected,
        "fine": fine,
        "expectedLabel": expected_label
    }


def generate_trend_chart(records):

    trend = {}

    for r in records:
        date = r["Date"].split(" ")[0]
        trend[date] = trend.get(date,0)+1

    labels = list(trend.keys())
    values = list(trend.values())

    plt.figure(figsize=(6,3))
    plt.plot(labels,values,marker="o")
    plt.title("Violations Trend")

    img = BytesIO()
    plt.savefig(img,format="png")
    plt.close()

    img.seek(0)

    graph_url = base64.b64encode(img.getvalue()).decode()

    return graph_url
def generate_contractor_chart(records):

    contractor_counts = {}

    for r in records:
        c = r["Contractor"]
        contractor_counts[c] = contractor_counts.get(c,0)+1

    labels = list(contractor_counts.keys())
    values = list(contractor_counts.values())

    plt.figure(figsize=(6,3))

    plt.bar(labels,values)

    plt.title("Violations by Contractor")

    plt.xticks(rotation=45)

    img = BytesIO()

    plt.tight_layout()

    plt.savefig(img,format="png")

    plt.close()

    img.seek(0)

    graph_url = base64.b64encode(img.getvalue()).decode()

    return graph_url

@app.route("/preview-fine", methods=["POST"])
def preview_fine_api():

    if "user" not in session:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.json
    result = compute_occurrence(data)

    if "error" in result:
        return jsonify(result)

    if data["frequency"] != result["expectedLabel"]:
        return jsonify({
            "ok": False,
            "wrongFrequency": True,
            "expectedFrequency": result["expectedLabel"],
            "previousCount": result["previous"],
            "correctFine": result["fine"]
        })

    return jsonify({
        "ok": True,
        "fine": result["fine"]
    })




@app.route("/save-violation", methods=["POST"])
def save_violation_api():

    if "user" not in session:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.json
    result = compute_occurrence(data)

    if "error" in result:
        return jsonify(result)

    if data["frequency"] != result["expectedLabel"]:
        return jsonify({
            "ok": False,
            "wrongFrequency": True,
            "expectedFrequency": result["expectedLabel"],
            "previousCount": result["previous"],
            "correctFine": result["fine"]
        })

    sh = get_db_sheet()
    all_values = sh.get_all_values()
    header = all_values[0]

    # نبني صف كامل بنفس عدد الأعمدة
    row = [""] * len(header)

    def set_value(col_name, value):
        if col_name in header:
            row[header.index(col_name)] = value

    set_value("Unit No.", data["unitNo"])
    set_value("Plate No.", data["plateNo"])
    set_value("Violation", data["violation"])
    set_value("Date", datetime.now().strftime("%Y-%m-%d %H:%M"))
    set_value("Operator", session["user"])
    set_value("Frequency", data["frequency"])
    set_value("Fine", result["fine"])
    set_value("Comments", data["comments"])
    set_value("Driver Name", data["driverName"])
    set_value("Contractor Type", data["contractorType"])
    set_value("License Number", data["licenseNumber"])
    set_value("Payroll", data["payroll"])
    set_value("Contractor Company", data["company"])
    set_value("Financial Code", data["financialCode"])

    # 👇 نحسب آخر صف فيه أي بيانات فعلية
    last_row = len(all_values) + 1

    # 👇 نضيف صف جديد تحت آخر صف
    sh.insert_row(row, last_row, value_input_option="USER_ENTERED")

    return jsonify({
        "ok": True,
        "fine": result["fine"]
    })






# ================= DASHBOARD =================
@app.route("/")
def dashboard():

    if "user" not in session:
        return redirect(url_for("login"))

    days = int(request.args.get("days", 7))
    region_filter = request.args.get("region", "ALL")
    # تطبيق صلاحيات المستخدم
    if session.get("role") != "Admin":
        region_filter = session.get("area")

    contractor_filter = request.args.get("contractor", "All")
    search_plate = request.args.get("plate", "").strip()

    allowed, contractor_map, unit_map, region_map = load_users()
    contractors_list = sorted(set(contractor_map.values()))

    ws = gsheet().open_by_key(SPREADSHEET_ID).worksheet(VIOL_SHEET)
    data = ws.get_all_values()
    header, rows = data[0], data[1:]

    plate_i = find_col(header, "PlateNo")
    time_i = find_col(header, "Enter Time")
    speed_i = find_col(header, "MaxSpeed")
    start_lat_i = find_col(header, "Start_Lat")
    start_lng_i = find_col(header, "Start_Lng")
    end_lat_i = find_col(header, "End_Lat")
    end_lng_i = find_col(header, "End_Lng")

    since = datetime.now() - timedelta(days=days)

    records = []

    for r in rows:
        if len(r) <= max(plate_i, time_i, speed_i):
            continue

        plate = normalize_plate(r[plate_i])
        if search_plate:
                if search_plate not in plate:
                    continue

        if not plate or plate not in allowed:
            continue

        raw_time = r[time_i]
        dt = None
        for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S",
                    "%d-%m-%Y %H:%M:%S", "%d/%m/%Y %I:%M:%S %p"):
            try:
                dt = datetime.strptime(raw_time, fmt)
                break
            except:
                continue

        if not dt or dt < since:
            continue

        speed_val = float(r[speed_i]) if r[speed_i] else 0
        if speed_val < 81:
            continue

        if region_filter != "ALL" and region_map.get(plate) != region_filter:
            continue

        if contractor_filter != "All" and contractor_map.get(plate) != contractor_filter:
            continue

        location = "-"
        if start_lat_i is not None and end_lat_i is not None:
            start_lat = r[start_lat_i]
            start_lng = r[start_lng_i]
            end_lat = r[end_lat_i]
            end_lng = r[end_lng_i]

            if start_lat and end_lat:
                location = f"https://www.google.com/maps/dir/{start_lat},{start_lng}/{end_lat},{end_lng}"

        records.append({
            "Unit": unit_map.get(plate, "-"),
            "Plate": plate,
            "Speed": speed_val,
            "Date": dt.strftime("%d/%m/%Y %H:%M"),
            "Contractor": contractor_map.get(plate, "Unknown"),
            "Location": location
        })


    total = len(records)
    critical = len([r for r in records if r["Speed"] >= 100])
    critical_percent = int((critical / total) * 100) if total else 0

    region_filter_html = ""

    if session.get("role") == "Admin":
        region_filter_html = f"""
        Region:
        <select name="region">
            <option value="ALL" {"selected" if region_filter=="ALL" else ""}>ALL</option>
            <option value="AG" {"selected" if region_filter=="AG" else ""}>AG</option>
            <option value="SALAM" {"selected" if region_filter=="SALAM" else ""}>SALAM</option>
        </select>
        """

    return render_template(
    "dashboard.html",
    records=records,
    total=total,
    critical=critical,
    contractors_list=contractors_list,
    region_filter=region_filter,
    contractor_filter=contractor_filter,
    days=days
    )



@app.route("/add-violation")
def add_violation():

    if "user" not in session:
        return redirect(url_for("login"))

    contractors = load_contractors()
    areas = load_areas()

    db_ws = gsheet().open_by_key(DB_SYSTEM_ID).worksheet(DB_SHEET_NAME)
    db_data = db_ws.get_all_values()

    violations = list(set(
        [r[12] for r in db_data[1:] if len(r) > 12 and r[12].strip()]
    ))

    plate = request.args.get("plate", "")
    unit = request.args.get("unit", "")
    speed = request.args.get("speed", "")
    date = request.args.get("date", "")

    comment = ""
    if speed:
        comment = f"Speed violation {speed} km/h detected on {date}"

    return render_template(
        "add_violation.html",
        contractors=contractors,
        violations=violations,
        areas=areas,
        auto_plate=plate,
        auto_unit=unit,
        auto_comment=comment
    )


@app.route("/print-violation")
def print_violation():

    area_code = request.args.get("areaCode", "")
    area_en = request.args.get("areaEn", "")
    area_ar = request.args.get("areaAr", "")

    sig1 = f"{area_code} Area Mgr."
    sig2 = f"{area_code} Fields General Mgr."

    return render_template(
        "print.html",
        areaCode=area_code,
        areaEn=area_en,
        areaAr=area_ar,
        sig1=sig1,
        sig2=sig2,
        data=request.args
    )



@app.route("/save-vehicle", methods=["POST"])
def save_vehicle():

    try:

        data = request.json

        unit_name = data.get("unitName")
        username = data.get("username")
        password = data.get("password")
        plate = data.get("plate")
        contractor = data.get("contractor")
        area = data.get("area")

        gc = gsheet()

        if area == "AG":
            ws = gc.open_by_key(SPREADSHEET_ID).worksheet(USERS_AG)
        else:
            ws = gc.open_by_key(SPREADSHEET_ID).worksheet(USERS_SALAM)

        # تحديد آخر صف حقيقي
        plates = ws.col_values(7)

        if plate in plates:
            return jsonify({"error": "Plate already exists"})

        next_row = len(ws.get_all_values()) + 1

        row_data = [""] * 13
        row_data[0] = unit_name
        row_data[1] = username
        row_data[2] = password
        row_data[6] = plate
        row_data[12] = contractor

        ws.update(f"A{next_row}:M{next_row}", [row_data])

        return jsonify({"ok": True})

    except Exception as e:

        print("SAVE VEHICLE ERROR:", e)
        return jsonify({"error": str(e)})



@app.route("/add-vehicle")
def add_vehicle():

    if "user" not in session:
        return redirect(url_for("login"))

    return render_template("add_vehicle.html")
@app.route("/area-fleet-management")
def area_fleet_management():

    if "user" not in session:
        return redirect(url_for("login"))

    user_role = session.get("role")
    user_area = session.get("area")

    return render_template(
        "fleet_management.html",
        role=user_role,
        area=user_area
    )


@app.route("/get-fleet", methods=["POST"])
def get_fleet():

    data = request.json
    area = data.get("area")

    gc = gsheet()

    if area == "AG":
        ws = gc.open_by_key(SPREADSHEET_ID).worksheet(USERS_AG)
    else:
        ws = gc.open_by_key(SPREADSHEET_ID).worksheet(USERS_SALAM)

    rows = ws.get("A2:M2000")

    vehicles = []

    for i, r in enumerate(rows, start=2):

        if not r:
            continue

        unit = r[0] if len(r) > 0 else ""
        username = r[1] if len(r) > 1 else ""
        password = r[2] if len(r) > 2 else ""
        plate = normalize_plate(r[6]) if len(r) > 6 else ""
        contractor = r[12] if len(r) > 12 else ""

        if not unit:
            continue

        vehicles.append({
            "row": i,
            "unit": unit,
            "username": username,
            "password": password,
            "plate": plate,
            "contractor": contractor
        })

    return jsonify({"data": vehicles})


@app.route("/update-vehicle", methods=["POST"]) 
def update_vehicle():

    data = request.json

    row = data["row"]
    area = data["area"]

    unit = data["unit"]
    username = data["username"]
    password = data["password"]
    plate = data["plate"]
    contractor = data["contractor"]

    gc = gsheet()

    if area == "AG":
        ws = gc.open_by_key(SPREADSHEET_ID).worksheet(USERS_AG)
    else:
        ws = gc.open_by_key(SPREADSHEET_ID).worksheet(USERS_SALAM)

    # منع تكرار اللوحة
    plates = ws.col_values(7)

    for i,p in enumerate(plates, start=1):
        if p == plate and i != row:
            return jsonify({"error":"Plate already exists"})

    ws.update(f"A{row}", [[unit]])
    ws.update(f"B{row}", [[username]])
    ws.update(f"C{row}", [[password]])
    ws.update(f"G{row}", [[plate]])
    ws.update(f"M{row}", [[contractor]])

    return jsonify({"ok":True})

@app.route("/delete-vehicle", methods=["POST"]) 
def delete_vehicle():

    data = request.json

    row = data["row"]
    area = data["area"]

    gc = gsheet()

    if area == "AG":
        ws = gc.open_by_key(SPREADSHEET_ID).worksheet(USERS_AG)
    else:
        ws = gc.open_by_key(SPREADSHEET_ID).worksheet(USERS_SALAM)

    ws.delete_rows(row)

    return jsonify({"ok":True})

@app.route("/get-violations-by-plate", methods=["POST"])
def get_violations_by_plate():

    if "user" not in session:
        return jsonify({"error":"Unauthorized"}),401

    data = request.json
    plate = normalize_plate(data.get("plate",""))

    gc = gsheet()
    ws = gc.open_by_key(SPREADSHEET_ID).worksheet(VIOL_SHEET)

    data = ws.get_all_values()
    header, rows = data[0], data[1:]

    plate_i = find_col(header, "PlateNo")
    time_i = find_col(header, "Enter Time")
    speed_i = find_col(header, "MaxSpeed")
    start_lat_i = find_col(header, "Start_Lat")
    start_lng_i = find_col(header, "Start_Lng")
    end_lat_i = find_col(header, "End_Lat")
    end_lng_i = find_col(header, "End_Lng")

    allowed, contractor_map, unit_map, region_map = load_users()

    records = []

    for r in rows:

        if len(r) <= max(plate_i, time_i, speed_i):
            continue

        plate_val = normalize_plate(r[plate_i])

        if plate_val != plate:
            continue

        raw_time = r[time_i]

        speed_val = float(r[speed_i]) if r[speed_i] else 0

        location = "-"

        if start_lat_i is not None and end_lat_i is not None:

            start_lat = r[start_lat_i]
            start_lng = r[start_lng_i]
            end_lat = r[end_lat_i]
            end_lng = r[end_lng_i]

            if start_lat and end_lat:
                location = f"https://www.google.com/maps/dir/{start_lat},{start_lng}/{end_lat},{end_lng}"

        records.append({

            "date": raw_time,
            "speed": speed_val,
            "location": location,
            "contractor": contractor_map.get(plate_val,"Unknown")

        })

    return jsonify({"data":records})


@app.route("/get-plates-with-violations")
def get_plates_with_violations():

    if "user" not in session:
        return jsonify({"error":"Unauthorized"}),401

    gc = gsheet()
    ws = gc.open_by_key(SPREADSHEET_ID).worksheet(VIOL_SHEET)

    data = ws.get_all_values()
    header, rows = data[0], data[1:]

    plate_i = find_col(header,"PlateNo")

    plates = set()

    for r in rows:

        if len(r) <= plate_i:
            continue

        p = normalize_plate(r[plate_i])

        if p:
            plates.add(p)

    return jsonify({"plates":list(plates)})
@app.route("/export-dashboard-excel")
def export_dashboard_excel():

    if "user" not in session:
        return redirect(url_for("login"))

    days = request.args.get("days")

    try:
        days = int(days)
    except:
        days = 7

    region = request.args.get("region","ALL")
    contractor = request.args.get("contractor","All")

    if session.get("role") != "Admin":
        region = session.get("area")

    records = collect_dashboard_records(days,region,contractor)

    df = pd.DataFrame(records)

    output = io.BytesIO()

    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer,index=False)

    output.seek(0)

    return send_file(
        output,
        download_name="fleet_violations.xlsx",
        as_attachment=True
    )

@app.route("/export-dashboard-pdf")
def export_dashboard_pdf():

    if "user" not in session:
        return redirect(url_for("login"))

    days = request.args.get("days")

    try:
        days = int(days)
    except:
        days = 7

    region = request.args.get("region","ALL")
    contractor = request.args.get("contractor","All")

    if session.get("role") != "Admin":
        region = session.get("area")

    records = collect_dashboard_records(days,region,contractor)

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer,pagesize=letter)

    y = 750

    c.setFont("Helvetica",10)

    for r in records:

        line = f"{r['Date']} | {r['Plate']} | {r['Speed']} km/h | {r['Contractor']}"

        c.drawString(40,y,line)

        y -= 20

        if y < 50:
            c.showPage()
            y = 750

    c.save()

    buffer.seek(0)

    return send_file(
        buffer,
        download_name="fleet_violations.pdf",
        as_attachment=True
    )


@app.route("/statistics")
def statistics():

    if "user" not in session:
        return redirect(url_for("login"))

    days = int(request.args.get("days", 7))
    region_filter = request.args.get("region", "ALL")
    contractor_filter = request.args.get("contractor", "All")

    if session.get("role") != "Admin":
        region_filter = session.get("area")

    allowed, contractor_map, unit_map, region_map = load_users()

    contractors_list = sorted(set(contractor_map.values()))

    records = collect_dashboard_records(days, region_filter, contractor_filter)
    
    # ===== YEAR TO DATE =====
    start_of_year = datetime(datetime.now().year,1,1)

    ytd_records = []

    for r in records:
        dt = datetime.strptime(r["Date"], "%d/%m/%Y %H:%M")

        if dt >= start_of_year:
            ytd_records.append(r)

    # ===== CARDS =====
    total = len(ytd_records)

    critical = len([r for r in ytd_records if r["Speed"] >= 100])

    vehicles = len(set([r["Plate"] for r in ytd_records]))

    contractor_counts = {}
    vehicle_counts = {}

    for r in ytd_records:

        contractor = r["Contractor"]
        contractor_counts[contractor] = contractor_counts.get(contractor,0)+1

        plate = r["Plate"]
        vehicle_counts[plate] = vehicle_counts.get(plate,0)+1

    top_contractor = max(contractor_counts, key=contractor_counts.get) if contractor_counts else "-"

    top_vehicle = max(vehicle_counts, key=vehicle_counts.get) if vehicle_counts else "-"
    highest_speed = 0

    for r in ytd_records:
        if r["Speed"] > highest_speed:
            highest_speed = r["Speed"]


    # ===== TREND =====
    trend = {}

    for r in records:

        date = r["Date"].split(" ")[0]

        trend[date] = trend.get(date,0)+1

    trend_labels = list(trend.keys())
    trend_values = list(trend.values())


    # ===== CONTRACTOR CHART =====
    contractor_chart = {}

    for r in records:

        c = r["Contractor"]

        contractor_chart[c] = contractor_chart.get(c,0)+1

    contractor_labels = list(contractor_chart.keys())
    contractor_values = list(contractor_chart.values())


    # ===== TOP VEHICLES =====
    top_vehicles = sorted(vehicle_counts.items(), key=lambda x: x[1], reverse=True)[:10]


    return render_template(
        "statistics.html",

        total=total,
        critical=critical,
        vehicles=vehicles,
        top_contractor=top_contractor,
        top_vehicle=top_vehicle,
        highest_speed=highest_speed,

        trend_labels=json.dumps(trend_labels),
        trend_values=json.dumps(trend_values),

        contractor_labels=json.dumps(contractor_labels),
        contractor_values=json.dumps(contractor_values),

        contractors_list=contractors_list,
        contractor_filter=contractor_filter,
        region_filter=region_filter,
        days=days,

        role=session.get("role"),

        top_vehicles=top_vehicles
    )

@app.route("/reports")
def reports():

    if "user" not in session:
        return redirect(url_for("login"))

    allowed, contractor_map, unit_map, region_map = load_users()
    contractors_list = sorted(set(contractor_map.values()))

    return render_template(
        "reports.html",
        contractors_list=contractors_list,
        role=session.get("role"),
        area=session.get("area")
    )


@app.route("/generate-report", methods=["POST"])
def generate_report():

    data = request.json

    period = data.get("period")
    mode = data.get("mode")
    contractor = data.get("contractor")
    
    period_days = {
        "daily":1,
        "weekly":7,
        "monthly":30,
        "quarter":90,
        "half":180,
        "year":365
    }

    days = period_days.get(period,7)

    region_filter = "ALL"

    if session.get("role") != "Admin":
        region_filter = session.get("area")

    contractor_filter = contractor

    records = collect_dashboard_records(days,region_filter,contractor_filter)
    trend_graph = generate_trend_chart(records)
    contractor_graph = generate_contractor_chart(records)

    
    total = len(records)
    critical = len([r for r in records if r["Speed"] >= 100])
    highest_speed = max([r["Speed"] for r in records]) if records else 0

    contractor_counts = {}

    for r in records:
        c = r["Contractor"]
        contractor_counts[c] = contractor_counts.get(c,0)+1

    html = f"""
    <h2>Fleet Safety Report</h2>

    <p>Period: {period.title()}</p>
    
    <table border="1" cellpadding="6">

    <tr><td>Total Violations</td><td>{total}</td></tr>
    <tr><td>Critical ≥100</td><td>{critical}</td></tr>
    <tr><td>Highest Speed</td><td>{highest_speed} km/h</td></tr>

    </table>

    <h3>Violations Trend</h3>

    <img src="data:image/png;base64,{trend_graph}">

    <h3>Violations by Contractor</h3>

    <img src="data:image/png;base64,{contractor_graph}">
    """ 



    if mode == "detailed":

        html += """
        <h3>Detailed Violations</h3>
        <table border="1" cellpadding="6">
        <tr>
        <th>Unit</th>
        <th>Plate</th>
        <th>Date</th>
        <th>Speed</th>
        <th>Contractor</th>
        <th>Route</th>
        </tr>
        """

        for r in records:

            route = ""

            html += f"""
            <tr>
            <td>{r["Unit"]}</td>
            <td>{r["Plate"]}</td>
            <td>{r["Date"]}</td>
            <td>{r["Speed"]}</td>
            <td>{r["Contractor"]}</td>
            <td><a href="{route}">Route</a></td>
            </tr>
            """

        html += "</table>"

    return jsonify({"html":html})



if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
