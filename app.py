import os, re, uuid, datetime as dt
from functools import wraps
from dotenv import load_dotenv
from flask import Flask, jsonify, request, session, render_template
from werkzeug.security import generate_password_hash, check_password_hash
load_dotenv()
import sheets

app = Flask(__name__)
app.config.update(SECRET_KEY=os.environ.get("SECRET_KEY", "dev"),
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.environ.get("PROD") == "1",
                  MAX_CONTENT_LENGTH=2 * 1024 * 1024)
TYPES = {"Outdoor Run", "Treadmill", "Walking"}
now = lambda: dt.datetime.utcnow().isoformat(timespec="seconds")
uid = lambda: uuid.uuid4().hex[:12]

def err(msg, code=400): return jsonify(error=msg), code

def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if "user_id" not in session: return err("Belum login", 401)
        return f(*a, **k)
    return w

def user_by(**kw):
    for u in sheets.rows("Users"):
        if all(str(u[k]).lower() == str(v).lower() for k, v in kw.items()): return u

def pub_user(u): return {"user_id": u["user_id"], "username": u["username"], "full_name": u["full_name"]}

def act_out(a, with_user=True):
    o = {k: a[k] for k in ("activity_id","title","description","activity_type","activity_date",
         "duration_seconds","distance_meters","average_pace","max_speed","elevation_gain","visibility")}
    if with_user:
        u = user_by(user_id=a["user_id"]); o["user"] = pub_user(u) if u else None
    o["owner_id"] = a["user_id"]
    return o

def can_view(a): return a["visibility"] == "public" or a["user_id"] == session.get("user_id")

def page(items):
    p = max(int(request.args.get("page", 1)), 1); n = min(int(request.args.get("size", 10)), 50)
    return items[(p-1)*n:p*n], {"page": p, "has_more": len(items) > p*n}

@app.get("/")
def index(): return render_template("index.html")

# ---------- Auth ----------
@app.post("/api/register")
def register():
    d = request.get_json(force=True)
    un, em, pw = (d.get("username") or "").strip(), (d.get("email") or "").strip(), d.get("password") or ""
    if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", un): return err("Username 3-20 karakter (huruf, angka, _)")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", em): return err("Email tidak valid")
    if len(pw) < 8: return err("Password minimal 8 karakter")
    if user_by(username=un): return err("Username sudah dipakai", 409)
    if user_by(email=em): return err("Email sudah terdaftar", 409)
    u = {"user_id": uid(), "username": un, "email": em, "password_hash": generate_password_hash(pw),
         "full_name": (d.get("full_name") or un)[:60], "profile_photo": "", "bio": "",
         "created_at": now(), "account_status": "active"}
    sheets.append("Users", [u]); session["user_id"] = u["user_id"]
    return jsonify(pub_user(u)), 201

@app.post("/api/login")
def login():
    d = request.get_json(force=True)
    ident = (d.get("username") or "").strip()
    u = user_by(username=ident) or user_by(email=ident)
    if not u or not check_password_hash(u["password_hash"], d.get("password") or ""):
        return err("Username atau password salah", 401)
    session.clear(); session["user_id"] = u["user_id"]
    return jsonify(pub_user(u))

@app.post("/api/logout")
def logout(): session.clear(); return jsonify(ok=True)

@app.get("/api/me")
def me():
    u = user_by(user_id=session.get("user_id", ""))
    return jsonify(pub_user(u) if u else None)

# ---------- Activities ----------
@app.post("/api/activities")
@login_required
def create_activity():
    d = request.get_json(force=True)
    try:
        dist, dur = float(d["distance_meters"]), int(d["duration_seconds"])
    except (KeyError, ValueError): return err("Data jarak/durasi tidak valid")
    if dist < 0 or dur <= 0 or dist > 500000: return err("Nilai jarak/durasi di luar batas")
    typ = d.get("activity_type", "Outdoor Run")
    vis = d.get("visibility", "private")
    if typ not in TYPES or vis not in ("public", "private"): return err("Tipe/visibilitas tidak valid")
    aid = uid()
    pace = round(dur / 60 / (dist / 1000), 2) if dist >= 10 else 0
    a = {"activity_id": aid, "user_id": session["user_id"], "title": (d.get("title") or "Lari")[:80],
         "description": (d.get("description") or "")[:500], "activity_type": typ,
         "activity_date": (d.get("start_time") or now())[:10], "start_time": d.get("start_time", ""),
         "end_time": d.get("end_time", ""), "duration_seconds": dur, "distance_meters": round(dist, 1),
         "average_pace": pace, "max_speed": round(float(d.get("max_speed") or 0), 2),
         "elevation_gain": round(float(d.get("elevation_gain") or 0), 1),
         "visibility": vis, "created_at": now()}
    pts = (d.get("points") or [])[:5000]
    tracks = [{"track_id": f"{aid}-{i}", "activity_id": aid, "latitude": p[0], "longitude": p[1],
               "altitude": p[2] if len(p) > 2 and p[2] is not None else "", "recorded_at": p[3] if len(p) > 3 else ""}
              for i, p in enumerate(pts)]
    sheets.append("Activities", [a])
    if tracks: sheets.append("GPS_Tracks", tracks)   # satu request batch
    return jsonify(act_out(a)), 201

@app.get("/api/activities")
@login_required
def my_activities():
    q = request.args.get("q", "").lower(); typ = request.args.get("type"); vis = request.args.get("visibility")
    f, t = request.args.get("from", ""), request.args.get("to", "9999")
    items = [a for a in sheets.rows("Activities") if a["user_id"] == session["user_id"]
             and (not q or q in a["title"].lower()) and (not typ or a["activity_type"] == typ)
             and (not vis or a["visibility"] == vis) and f <= str(a["activity_date"]) <= t]
    items.sort(key=lambda a: a["created_at"], reverse=request.args.get("sort", "new") == "new")
    chunk, meta = page(items)
    return jsonify(items=[act_out(a, False) for a in chunk], **meta)

@app.get("/api/activities/<aid>")
@login_required
def get_activity(aid):
    a = next((x for x in sheets.rows("Activities") if x["activity_id"] == aid), None)
    if not a or not can_view(a): return err("Aktivitas tidak ditemukan", 404)  # 404 agar ID private tidak bocor
    pts = [[t["latitude"], t["longitude"], t["altitude"]] for t in sheets.rows("GPS_Tracks") if t["activity_id"] == aid]
    return jsonify({**act_out(a), "points": pts})

def own_activity(aid):
    return next((x for x in sheets.rows("Activities")
                 if x["activity_id"] == aid and x["user_id"] == session["user_id"]), None)

@app.patch("/api/activities/<aid>")
@login_required
def edit_activity(aid):
    if not own_activity(aid): return err("Aktivitas tidak ditemukan", 404)
    d = request.get_json(force=True)
    ok = {"title": lambda v: str(v)[:80], "description": lambda v: str(v)[:500],
          "visibility": lambda v: v if v in ("public", "private") else None,
          "activity_type": lambda v: v if v in TYPES else None}
    for k, fn in ok.items():
        if k in d:
            v = fn(d[k])
            if v is None: return err(f"{k} tidak valid")
            sheets.update_cell("Activities", "activity_id", aid, k, v)
    return jsonify(ok=True)

@app.delete("/api/activities/<aid>")
@login_required
def delete_activity(aid):
    if not own_activity(aid): return err("Aktivitas tidak ditemukan", 404)
    sheets.delete_rows("GPS_Tracks", "activity_id", aid)
    sheets.delete_rows("Activities", "activity_id", aid)
    return jsonify(ok=True)

@app.get("/api/feed")
@login_required
def feed():
    items = [a for a in sheets.rows("Activities") if a["visibility"] == "public"]
    items.sort(key=lambda a: a["created_at"], reverse=True)
    chunk, meta = page(items)
    return jsonify(items=[act_out(a) for a in chunk], **meta)

if __name__ == "__main__":
    if "--init" in os.sys.argv: sheets.init(); print("Sheet siap.")
    else: app.run(debug=True, host="0.0.0.0", port=5000)
