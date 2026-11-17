import os, time, gspread
from google.oauth2.service_account import Credentials

SCHEMA = {
 "Users": ["user_id","username","email","password_hash","full_name","profile_photo","bio","created_at","account_status"],
 "Activities": ["activity_id","user_id","title","description","activity_type","activity_date","start_time","end_time","duration_seconds","distance_meters","average_pace","max_speed","elevation_gain","visibility","created_at"],
 "GPS_Tracks": ["track_id","activity_id","latitude","longitude","altitude","recorded_at"],
 "Likes": ["like_id","activity_id","user_id","created_at"],
 "Comments": ["comment_id","activity_id","user_id","comment_text","created_at"],
 "Followers": ["follower_id","follower_user_id","following_user_id","created_at"],
}
_sh = None
_cache = {}

def sh():
    global _sh
    if _sh is None:
        creds = Credentials.from_service_account_file(
            os.environ["GOOGLE_CREDENTIALS_FILE"],
            scopes=["https://www.googleapis.com/auth/spreadsheets"])
        _sh = gspread.authorize(creds).open_by_key(os.environ["SPREADSHEET_ID"])
    return _sh

def init():
    """Buat sheet + header jika belum ada."""
    existing = {w.title for w in sh().worksheets()}
    for name, cols in SCHEMA.items():
        if name not in existing:
            sh().add_worksheet(name, rows=1000, cols=len(cols))
        sh().worksheet(name).update("A1", [cols])

def rows(name, ttl=5):
    """Baca semua baris (cache singkat agar hemat kuota API)."""
    hit = _cache.get(name)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    data = sh().worksheet(name).get_all_records()
    _cache[name] = (time.time(), data)
    return data

def append(name, items):
    cols = SCHEMA[name]
    sh().worksheet(name).append_rows([[i.get(c, "") for c in cols] for i in items],
                                     value_input_option="RAW")
    _cache.pop(name, None)

def update_cell(name, key_col, key, col, value):
    ws = sh().worksheet(name)
    r = ws.find(str(key), in_column=SCHEMA[name].index(key_col) + 1)
    if r:
        ws.update_cell(r.row, SCHEMA[name].index(col) + 1, value)
    _cache.pop(name, None)
    return bool(r)

def delete_rows(name, key_col, key):
    ws = sh().worksheet(name)
    cells = ws.findall(str(key), in_column=SCHEMA[name].index(key_col) + 1)
    for c in sorted(cells, key=lambda c: -c.row):
        ws.delete_rows(c.row)
    _cache.pop(name, None)
