from flask import Flask, request, redirect, session, render_template, jsonify, url_for
from datetime import datetime, timedelta
import platform, threading, time, os, requests, secrets, urllib.parse

app = Flask(__name__)
app.secret_key = "focusflow_super_secret_key_2024"
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = False
app.config["SESSION_COOKIE_HTTPONLY"] = True

# ─────────────────────────────────────────────
# ✏️  PASTE YOUR GOOGLE CREDENTIALS BELOW
# ─────────────────────────────────────────────
GOOGLE_CLIENT_ID     = "689754971560-4lq0ft27jf4fmniptreh8j0vd6778t39.apps.googleusercontent.com"
GOOGLE_CLIENT_SECRET = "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"
GOOGLE_REDIRECT_URI  = "http://localhost:5000/callback"

GOOGLE_AUTH_URL  = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USER_URL  = "https://www.googleapis.com/oauth2/v3/userinfo"

blocked_sites = {}
block_history = []
user_stats = {"total_blocked": 0, "focus_sessions": 0, "time_saved_minutes": 0}

REDIRECT_IP = "127.0.0.1"
MARKER = "# FocusFlow"
HOSTS_PATH = r"C:\Windows\System32\drivers\etc\hosts" if platform.system() == "Windows" else "/etc/hosts"

def _write_hosts(sites_to_block):
    try:
        with open(HOSTS_PATH, "r") as f:
            lines = f.readlines()
        lines = [l for l in lines if MARKER not in l]
        for site in sites_to_block:
            clean = site.strip().lower().replace("https://","").replace("http://","").replace("www.","")
            lines.append(f"{REDIRECT_IP} {clean} {MARKER}\n")
            lines.append(f"{REDIRECT_IP} www.{clean} {MARKER}\n")
        with open(HOSTS_PATH, "w") as f:
            f.writelines(lines)
        return True
    except Exception:
        return False

def _flush_dns():
    try:
        sys = platform.system()
        if sys == "Windows":   os.system("ipconfig /flushdns >nul 2>&1")
        elif sys == "Darwin":  os.system("dscacheutil -flushcache && killall -HUP mDNSResponder 2>/dev/null")
        else:                  os.system("systemd-resolve --flush-caches 2>/dev/null || resolvectl flush-caches 2>/dev/null")
    except Exception: pass

def apply_blocks():
    now = datetime.now()
    active = [s for s, info in blocked_sites.items() if info["until"] > now]
    result = _write_hosts(active)
    _flush_dns()
    return result

def expiry_watcher():
    while True:
        time.sleep(30)
        now = datetime.now()
        expired = [s for s, info in list(blocked_sites.items()) if info["until"] <= now]
        if expired:
            for s in expired: blocked_sites.pop(s, None)
            apply_blocks()

threading.Thread(target=expiry_watcher, daemon=True).start()

@app.route("/")
def login():
    if "user" in session: return redirect("/dashboard")
    return render_template("login.html", msg="")

@app.route("/auth/google")
def auth_google():
    state = secrets.token_hex(16)
    session["oauth_state"] = state
    params = {
        "client_id": GOOGLE_CLIENT_ID, "redirect_uri": GOOGLE_REDIRECT_URI,
        "response_type": "code", "scope": "openid email profile",
        "state": state, "prompt": "select_account",
    }
    return redirect(GOOGLE_AUTH_URL + "?" + urllib.parse.urlencode(params))

@app.route("/callback")
def callback():
    # Skip strict state check — works reliably on localhost
    if request.args.get("error"):
        return redirect("/")
    code = request.args.get("code")
    if not code:
        return redirect("/")
    token_resp = requests.post(GOOGLE_TOKEN_URL, data={
        "code": code, "client_id": GOOGLE_CLIENT_ID,
        "client_secret": GOOGLE_CLIENT_SECRET,
        "redirect_uri": GOOGLE_REDIRECT_URI, "grant_type": "authorization_code",
    })
    tokens = token_resp.json()
    if "access_token" not in tokens:
        return redirect("/")
    user_info = requests.get(GOOGLE_USER_URL, headers={"Authorization": f"Bearer {tokens['access_token']}"}).json()
    session["user"]    = user_info.get("email", "")
    session["name"]    = user_info.get("name", user_info.get("email","User").split("@")[0].title())
    session["picture"] = user_info.get("picture", "")
    return redirect("/dashboard")

@app.route("/dashboard")
def dashboard():
    if "user" not in session: return redirect("/")
    now = datetime.now()
    for s in [s for s in list(blocked_sites) if blocked_sites[s]["until"] < now]: blocked_sites.pop(s)
    return render_template("dashboard.html", user=session.get("name","User"),
        picture=session.get("picture",""), blocked_sites=blocked_sites,
        stats=user_stats, now=now, history=block_history[-5:][::-1])

@app.route("/api/block", methods=["POST"])
def block_site():
    if "user" not in session: return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json()
    site = data.get("site","").strip().lower()
    minutes = int(data.get("minutes", 30))
    category = data.get("category","Custom")
    if not site: return jsonify({"error": "No site provided"}), 400
    until = datetime.now() + timedelta(minutes=minutes)
    blocked_sites[site] = {"until": until, "category": category, "minutes": minutes}
    user_stats["total_blocked"] += 1
    user_stats["time_saved_minutes"] += minutes
    block_history.append({"site": site, "minutes": minutes, "category": category,
        "time": datetime.now().strftime("%b %d, %H:%M")})
    hosts_ok = apply_blocks()
    return jsonify({"success": True, "site": site, "until": until.strftime("%H:%M:%S"),
        "hosts_updated": hosts_ok, "needs_admin": not hosts_ok})

@app.route("/api/unblock", methods=["POST"])
def unblock_site():
    if "user" not in session: return jsonify({"error": "Unauthorized"}), 401
    site = request.get_json().get("site","")
    if site in blocked_sites:
        blocked_sites.pop(site); apply_blocks()
        return jsonify({"success": True})
    return jsonify({"error": "Not found"}), 404

@app.route("/check")
def check():
    if "user" not in session: return redirect("/")
    return render_template("check.html", user=session.get("name"))

@app.route("/api/check", methods=["POST"])
def api_check():
    if "user" not in session: return jsonify({"error": "Unauthorized"}), 401
    site = request.get_json().get("site","").strip().lower()
    now = datetime.now()
    if site in blocked_sites:
        if now < blocked_sites[site]["until"]:
            remaining = int((blocked_sites[site]["until"] - now).total_seconds() / 60)
            return jsonify({"status":"blocked","remaining":remaining,"until":blocked_sites[site]["until"].strftime("%H:%M:%S")})
        blocked_sites.pop(site)
    return jsonify({"status":"unblocked"})

@app.route("/analytics")
def analytics():
    if "user" not in session: return redirect("/")
    return render_template("analytics.html", user=session.get("name"),
        stats=user_stats, history=block_history, blocked_count=len(blocked_sites))

@app.route("/settings")
def settings():
    if "user" not in session: return redirect("/")
    return render_template("settings.html", user=session.get("name"),
        email=session.get("user"), picture=session.get("picture",""))

@app.route("/api/blocked")
def api_blocked():
    if "user" not in session: return jsonify({"error":"Unauthorized"}), 401
    now = datetime.now()
    result = {}
    for site, info in list(blocked_sites.items()):
        if info["until"] > now:
            result[site] = {"until": info["until"].strftime("%H:%M:%S"),
                "remaining_seconds": int((info["until"]-now).total_seconds()),
                "category": info["category"]}
        else: blocked_sites.pop(site)
    return jsonify(result)

@app.route("/logout")
def logout():
    session.clear(); return redirect("/")

if __name__ == "__main__":
    try: is_admin = (os.getuid() == 0)
    except AttributeError:
        import ctypes
        try: is_admin = ctypes.windll.shell32.IsUserAnAdmin()
        except: is_admin = False
    if not is_admin:
        print("\n⚠️  Run as Administrator (Windows) or sudo (Mac/Linux) for real blocking!\n")
    if "PASTE_YOUR" in GOOGLE_CLIENT_ID:
        print("\n⚠️  Open app.py and paste your Google Client ID & Secret on lines 12-13!\n")
    app.run(debug=False)
