import os
import re
import json
import sqlite3
import random
import time
import threading
from datetime import date, datetime, timedelta
from flask import Flask, request, jsonify, render_template_string
import telebot
from telebot import types

# ==================================================
# إعدادات البوت والقنوات
# ==================================================
TOKEN = os.getenv(
    "BOT_TOKEN",
    "9277859080:AAGpikyclHz3RklmNh3GkcdWwI19oux2b8c"
)
OWNER_ID = 7110803688
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://YOUR-DOMAIN/wheel")

WITHDRAW_CHANNEL = "@dhhdhdhshhshc"
BALANCE_CHANNEL = "@dhbsbsbsjsjj"
SUPPORT_CHANNEL = "@dbshhshshzj"

if not TOKEN or TOKEN == "YOUR_BOT_TOKEN_HERE":
    raise RuntimeError("ضع توكن البوت الصحيح في TOKEN أولاً.")

bot = telebot.TeleBot(TOKEN, threaded=False)
BOT_USERNAME = bot.get_me().username or ""

db = sqlite3.connect("bot_data.db", check_same_thread=False)
cursor = db.cursor()
db_lock = threading.Lock()

# ==================================================
# قاعدة البيانات
# ==================================================
with db_lock:
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        balance INTEGER DEFAULT 0,
        referrals INTEGER DEFAULT 0,
        spins INTEGER DEFAULT 0,
        banned INTEGER DEFAULT 0,
        invited_by INTEGER
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS admins (
        user_id INTEGER PRIMARY KEY,
        role TEXT DEFAULT 'moderator'
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS gifts (
        code TEXT PRIMARY KEY,
        amount INTEGER NOT NULL,
        max_uses INTEGER DEFAULT 1,
        used_count INTEGER DEFAULT 0
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS gift_usages (
        user_id INTEGER,
        code TEXT,
        PRIMARY KEY (user_id, code)
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS withdraw_methods (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        method_name TEXT UNIQUE,
        question TEXT DEFAULT 'أرسل رقم الحساب أو عنوان المحفظة:'
    )
    """)

    # ترقية الجدول بأمان إذا كان موجوداً مسبقاً بدون عمود question
    cursor.execute("PRAGMA table_info(withdraw_methods)")
    cols = [c[1] for c in cursor.fetchall()]
    if "question" not in cols:
        cursor.execute("ALTER TABLE withdraw_methods ADD COLUMN question TEXT DEFAULT 'أرسل رقم الحساب أو عنوان المحفظة:'")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS wheel_prizes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        prize_name TEXT,
        probability REAL
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS wheel_cooldowns (
        user_id INTEGER PRIMARY KEY,
        last_spin TEXT
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS daily_withdraw_counts (
        user_id INTEGER,
        withdraw_date TEXT,
        count INTEGER DEFAULT 0,
        PRIMARY KEY (user_id, withdraw_date)
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS settings (
        name TEXT PRIMARY KEY,
        value TEXT
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS daily_claims (
        user_id INTEGER PRIMARY KEY,
        claim_date TEXT
    )
    """)

    cursor.execute("INSERT OR IGNORE INTO admins (user_id, role) VALUES (?, ?)", (OWNER_ID, "owner"))
    cursor.execute("INSERT OR IGNORE INTO settings (name, value) VALUES (?, ?)", ("ref_reward", "10"))
    cursor.execute("INSERT OR IGNORE INTO settings (name, value) VALUES (?, ?)", ("min_withdraw", "100"))
    cursor.execute("INSERT OR IGNORE INTO settings (name, value) VALUES (?, ?)", ("daily_withdraw_limit", "17"))
    cursor.execute("INSERT OR IGNORE INTO settings (name, value) VALUES (?, ?)", ("wheel_enabled", "1"))
    cursor.execute("INSERT OR IGNORE INTO settings (name, value) VALUES (?, ?)", ("temp_ref_reward", "0"))
    cursor.execute("INSERT OR IGNORE INTO settings (name, value) VALUES (?, ?)", ("temp_ref_until", ""))
    db.commit()

states = {}
temp_withdraw_data = {}
temp_gift_data = {}
temp_ref_data = {}
temp_method_data = {}

# ==================================================
# تسجيل اختصارات الأوامر في تيليجرام (Menu Commands)
# ==================================================
try:
    bot.set_my_commands([
        types.BotCommand("start", "تشغيل البوت والقائمة الرئيسية 🏠"),
        types.BotCommand("admin", "لوحة التحكم والإدارة 👨‍💻")
    ])
except Exception as e:
    print(f"Could not set commands: {e}")

# ==================================================
# نظام إرسال التقرير اليومي الساعة 12 تلقائياً
# ==================================================
def daily_balance_reporter():
    last_sent_date = ""
    while True:
        now = datetime.now()
        if now.hour == 0 and now.minute == 0:
            today_str = now.date().isoformat()
            if last_sent_date != today_str:
                try:
                    with db_lock:
                        cursor.execute("SELECT COUNT(*), COALESCE(SUM(balance), 0) FROM users")
                        res = cursor.fetchone()
                    total_users = res[0]
                    total_balances = res[1]

                    report_text = (
                        f"📊 التقرير اليومي لأرصدة المستخدمين (الساعة 12 ليلاً):\n\n"
                        f"📅 التاريخ: {today_str}\n"
                        f"👥 إجمالي عدد المستخدمين: {total_users}\n"
                        f"💰 إجمالي الأرصدة في البوت: {total_balances} نقطة"
                    )
                    bot.send_message(BALANCE_CHANNEL, report_text)
                    last_sent_date = today_str
                except Exception as e:
                    print(f"Error sending daily report: {e}")
        time.sleep(30)

threading.Thread(target=daily_balance_reporter, daemon=True).start()

# ==================================================
# وظائف مساعدة
# ==================================================
def is_admin(user_id):
    with db_lock:
        cursor.execute("SELECT 1 FROM admins WHERE user_id=?", (user_id,))
        return cursor.fetchone() is not None

def is_owner(user_id):
    return user_id == OWNER_ID

def get_setting(name):
    with db_lock:
        cursor.execute("SELECT value FROM settings WHERE name=?", (name,))
        row = cursor.fetchone()
    return row[0] if row else "0"

def save_setting(name, value):
    with db_lock:
        cursor.execute("INSERT OR REPLACE INTO settings (name, value) VALUES (?, ?)", (name, str(value)))
        db.commit()

def get_active_ref_reward():
    until_str = get_setting("temp_ref_until")
    temp_val_str = get_setting("temp_ref_reward")
    if until_str and temp_val_str:
        try:
            until_dt = datetime.fromisoformat(until_str)
            if datetime.now() < until_dt:
                return int(temp_val_str)
        except ValueError:
            pass
    return int(get_setting("ref_reward") or 10)

def is_wheel_enabled():
    return get_setting("wheel_enabled") != "0"

def get_user(user_id):
    with db_lock:
        cursor.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
        return cursor.fetchone()

def get_withdraw_methods():
    with db_lock:
        cursor.execute("SELECT id, method_name, question FROM withdraw_methods ORDER BY id ASC")
        return cursor.fetchall()

def get_method_question(method_name):
    with db_lock:
        cursor.execute("SELECT question FROM withdraw_methods WHERE method_name=?", (method_name,))
        row = cursor.fetchone()
    if row and row[0]:
        return row[0]
    return "أرسل رقم الحساب أو عنوان المحفظة:"

def check_ban_message(message):
    user = get_user(message.from_user.id)
    if user and user[5] == 1:
        bot.reply_to(message, "🚫 حسابك محظور حالياً.")
        return True
    return False

def check_ban_callback(call):
    user = get_user(call.from_user.id)
    if user and user[5] == 1:
        bot.answer_callback_query(call.id, "🚫 حسابك محظور حالياً.", show_alert=True)
        return True
    return False

# ==================================================
# تطبيق الويب لعجلة الحظ (Flask Web App)
# ==================================================
app = Flask(__name__)

WHEEL_HTML = """
<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>🎡 عجلة الحظ</title>
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <style>
    body {
      margin: 0;
      font-family: Tahoma, Arial, sans-serif;
      background: #0f172a;
      color: #fff;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
      gap: 20px;
    }
    .wheel-box {
      position: relative;
      width: 290px;
      height: 290px;
    }
    .pointer {
      position: absolute;
      top: -14px;
      left: 50%;
      transform: translateX(-50%);
      width: 0;
      height: 0;
      border-left: 14px solid transparent;
      border-right: 14px solid transparent;
      border-top: 26px solid #facc15;
      z-index: 10;
    }
    canvas {
      width: 100%;
      height: 100%;
      border-radius: 50%;
      box-shadow: 0 0 25px rgba(56, 189, 248, 0.35);
      transition: transform 4s cubic-bezier(0.17, 0.67, 0.12, 0.99);
    }
    button {
      background: linear-gradient(135deg, #2563eb, #06b6d4);
      color: #fff;
      border: none;
      padding: 14px 32px;
      font-size: 17px;
      font-weight: bold;
      border-radius: 12px;
      cursor: pointer;
    }
    button:disabled {
      opacity: 0.5;
      cursor: not-allowed;
    }
    #result {
      font-size: 18px;
      min-height: 28px;
      color: #38bdf8;
      text-align: center;
      padding: 0 12px;
    }
  </style>
</head>
<body>
  <h2>🎡 عجلة الحظ</h2>
  <div class="wheel-box">
    <div class="pointer"></div>
    <canvas id="wheel" width="500" height="500"></canvas>
  </div>
  <button id="spinBtn" onclick="spinWheel()">تدوير العجلة 🎯</button>
  <div id="result"></div>

  <script>
    const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
    if (tg) tg.expand();

    const prizes = {{ prizes_json | safe }};
    const colors = ["#1d4ed8", "#0284c7", "#0d9488", "#7c3aed", "#db2777", "#d97706"];
    const canvas = document.getElementById("wheel");
    const ctx = canvas.getContext("2d");
    let currentAngle = 0;

    function drawWheel() {
      const list = prizes.length ? prizes : ["10 نقاط", "20 نقطة", "50 نقطة", "حظ أوفر"];
      const sliceAngle = (2 * Math.PI) / list.length;
      const cx = canvas.width / 2;
      const cy = canvas.height / 2;
      const r = canvas.width / 2 - 6;

      list.forEach((label, i) => {
        const start = i * sliceAngle;
        const end = start + sliceAngle;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.arc(cx, cy, r, start, end);
        ctx.fillStyle = colors[i % colors.length];
        ctx.fill();
        ctx.strokeStyle = "#0f172a";
        ctx.lineWidth = 3;
        ctx.stroke();

        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(start + sliceAngle / 2);
        ctx.textAlign = "right";
        ctx.fillStyle = "#ffffff";
        ctx.font = "bold 20px Tahoma";
        ctx.fillText(String(label), r - 18, 7);
        ctx.restore();
      });
    }

    drawWheel();

    async function spinWheel() {
      const btn = document.getElementById("spinBtn");
      const resBox = document.getElementById("result");
      btn.disabled = true;
      resBox.textContent = "⏳ جاري التدوير...";

      const urlParams = new URLSearchParams(window.location.search);
      const userId = (tg && tg.initDataUnsafe && tg.initDataUnsafe.user && tg.initDataUnsafe.user.id)
        || urlParams.get("user_id");

      try {
        const resp = await fetch("/api/wheel/spin", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ user_id: userId })
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
          resBox.textContent = data.error || "تعذر التدوير حالياً";
          btn.disabled = false;
          return;
        }

        const extraDeg = 360 * 5 + Math.floor(Math.random() * 360);
        currentAngle += extraDeg;
        canvas.style.transform = `rotate(${currentAngle}deg)`;

        setTimeout(() => {
          resBox.textContent = `🎉 مبروك! ربحت: ${data.prize} (+${data.points} نقطة)`;
          btn.disabled = false;
        }, 4100);
      } catch (err) {
        resBox.textContent = "❌ خطأ في الاتصال بالسيرفر";
        btn.disabled = false;
      }
    }
  </script>
</body>
</html>
"""

@app.route("/wheel")
def wheel_page():
    with db_lock:
        cursor.execute("SELECT prize_name FROM wheel_prizes ORDER BY id ASC")
        rows = [r[0] for r in cursor.fetchall()]
    return render_template_string(WHEEL_HTML, prizes_json=json.dumps(rows, ensure_ascii=False))

@app.route("/api/wheel/spin", methods=["POST"])
def api_wheel_spin():
    if not is_wheel_enabled():
        return jsonify({"ok": False, "error": "🛑 عجلة الحظ متوقفة مؤقتاً."}), 403

    payload = request.get_json(silent=True) or {}
    try:
        uid = int(payload.get("user_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "❌ معرّف المستخدم غير صالح."}), 400

    user = get_user(uid)
    if not user:
        return jsonify({"ok": False, "error": "❌ المستخدم غير مسجل في البوت."}), 404
    if user[5] == 1:
        return jsonify({"ok": False, "error": "🚫 الحساب محظور."}), 403

    with db_lock:
        cursor.execute("SELECT last_spin FROM wheel_cooldowns WHERE user_id=?", (uid,))
        row = cursor.fetchone()
        if row:
            last_time = datetime.fromisoformat(row[0])
            if datetime.now() - last_time < timedelta(hours=24):
                rem = timedelta(hours=24) - (datetime.now() - last_time)
                hrs = int(rem.total_seconds() // 3600)
                mins = int((rem.total_seconds() % 3600) // 60)
                return jsonify({"ok": False, "error": f"⏳ انتظر {hrs} ساعة و {mins} دقيقة."}), 429

        cursor.execute("SELECT prize_name FROM wheel_prizes")
        prizes = [r[0] for r in cursor.fetchall()]
        if not prizes:
            return jsonify({"ok": False, "error": "⚠️ لا توجد جوائز مضافة حالياً."}), 400

        won_prize = random.choice(prizes)
        nums = re.findall(r"\d+", won_prize)
        points_won = int(nums[0]) if nums else 10

        cursor.execute("UPDATE users SET balance=balance+?, spins=spins+1 WHERE user_id=?", (points_won, uid))
        cursor.execute("INSERT OR REPLACE INTO wheel_cooldowns (user_id, last_spin) VALUES (?, ?)", (uid, datetime.now().isoformat()))
        db.commit()

    return jsonify({"ok": True, "prize": won_prize, "points": points_won})

def run_web():
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, use_reloader=False)

threading.Thread(target=run_web, daemon=True).start()

# ==================================================
# واجهة المستخدم الأساسية
# ==================================================
def main_menu_markup():
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("🎡 عجلة الحظ", web_app=types.WebAppInfo(url=WEBAPP_URL)),
        types.InlineKeyboardButton("💰 رصيدي", callback_data="btn_balance")
    )
    kb.add(
        types.InlineKeyboardButton("👥 رابط الإحالة", callback_data="btn_ref"),
        types.InlineKeyboardButton("💸 سحب الرصيد", callback_data="btn_withdraw")
    )
    kb.add(
        types.InlineKeyboardButton("🎁 أكواد الهدايا", callback_data="btn_gift"),
        types.InlineKeyboardButton("🎯 المكافأة اليومية", callback_data="btn_daily")
    )
    kb.add(
        types.InlineKeyboardButton("ℹ️ معلوماتي", callback_data="btn_my_info"),
        types.InlineKeyboardButton("🏆 المتصدرين", callback_data="btn_leaderboard")
    )
    kb.add(
        types.InlineKeyboardButton("📞 تواصل مع الدعم الفني", callback_data="btn_support")
    )
    return kb

def admin_menu_markup():
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("📊 إحصائيات البوت", callback_data="adm_stats"),
        types.InlineKeyboardButton("🎁 مكافأة الإحالات", callback_data="adm_ref_reward")
    )
    kb.add(types.InlineKeyboardButton("🔥 مكافأة الإحالات المؤقتة", callback_data="adm_temp_ref"))
    kb.add(
        types.InlineKeyboardButton("📥 مراجعة طلبات السحب", callback_data="adm_withdraw_req"),
        types.InlineKeyboardButton("⚖️ حد الأدنى والأقصى للسحب", callback_data="adm_withdraw_limits")
    )
    kb.add(types.InlineKeyboardButton("📅 سقف السحب اليومي", callback_data="adm_daily_limit"))
    kb.add(
        types.InlineKeyboardButton("➕ إضافة قناة اشتراك", callback_data="adm_add_chan"),
        types.InlineKeyboardButton("🗑️ حذف قناة اشتراك", callback_data="adm_del_chan")
    )
    kb.add(
        types.InlineKeyboardButton("💰 إضافة رصيد لمستخدم", callback_data="adm_add_balance"),
        types.InlineKeyboardButton("💸 خصم رصيد من مستخدم", callback_data="adm_sub_balance")
    )
    kb.add(types.InlineKeyboardButton("👥 البحث وإدارة المستخدمين", callback_data="adm_manage_users"))
    kb.add(types.InlineKeyboardButton("📢 إرسال وإدارة الإعلانات", callback_data="adm_broadcast"))
    kb.add(
        types.InlineKeyboardButton("📋 إدارة أكواد الهدايا", callback_data="adm_manage_gifts"),
        types.InlineKeyboardButton("🎟️ إنشاء كود هدية", callback_data="adm_create_gift")
    )
    kb.add(types.InlineKeyboardButton("🗑️ حذف الاكواد القديمة", callback_data="adm_del_old_gifts"))
    kb.add(types.InlineKeyboardButton("♻️ تصفير جميع الأرصدة", callback_data="adm_reset_all"))
    kb.add(types.InlineKeyboardButton("🎁 تحديد قيمة الهدية اليومية", callback_data="adm_daily_gift_val"))
    kb.add(types.InlineKeyboardButton("📖 تعديل شرح البوت", callback_data="adm_edit_desc"))
    kb.add(types.InlineKeyboardButton("🎡 إدارة عجلة الحظ", callback_data="adm_wheel"))
    kb.add(
        types.InlineKeyboardButton("🏠 الرئيسية", callback_data="adm_main_menu"),
        types.InlineKeyboardButton("💳 طرق السحب", callback_data="adm_withdraw_methods")
    )
    return kb

def withdraw_methods_admin_markup():
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(types.InlineKeyboardButton("➕ إضافة طريقة سحب", callback_data="wd_meth_add"))
    methods = get_withdraw_methods()
    for m_id, m_name, m_q in methods:
        kb.add(types.InlineKeyboardButton(f"🗑️ حذف: {m_name}", callback_data=f"wd_meth_del_{m_id}"))
    kb.add(types.InlineKeyboardButton("↩️ لوحة الإدارة", callback_data="adm_panel"))
    return kb

def wheel_menu_markup():
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("⚙️ إعدادات العجلة", callback_data="wh_settings"),
        types.InlineKeyboardButton("➕ إضافة جائزة", callback_data="wh_add_prize"),
        types.InlineKeyboardButton("🎁 قائمة الجوائز وإدارتها", callback_data="wh_list_prizes"),
        types.InlineKeyboardButton("👥 إدارة مستخدمي العجلة", callback_data="wh_users"),
        types.InlineKeyboardButton("🔄 تحديث الإحصائيات", callback_data="wh_stats"),
        types.InlineKeyboardButton("↩️ لوحة الإدارة", callback_data="adm_panel")
    )
    return kb

def wheel_users_markup():
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("🎡 إضافة لفة لشخص عبر ID", callback_data="wh_add_spin"),
        types.InlineKeyboardButton("↩️ رجوع لإدارة العجلة", callback_data="adm_wheel")
    )
    return kb

def wheel_settings_markup():
    enabled = is_wheel_enabled()
    kb = types.InlineKeyboardMarkup(row_width=1)
    if enabled:
        kb.add(types.InlineKeyboardButton("🛑 إيقاف تشغيل العجلة", callback_data="wh_toggle_off"))
    else:
        kb.add(types.InlineKeyboardButton("✅ تشغيل العجلة", callback_data="wh_toggle_on"))
    kb.add(types.InlineKeyboardButton("↩️ رجوع لإدارة العجلة", callback_data="adm_wheel"))
    return kb

def register_user(message, inviter=None):
    uid = message.from_user.id
    if get_user(uid):
        return False
    username = message.from_user.username or ""
    reward = get_active_ref_reward()
    with db_lock:
        valid_inviter = None
        if inviter and inviter != uid:
            cursor.execute("SELECT 1 FROM users WHERE user_id=?", (inviter,))
            if cursor.fetchone():
                valid_inviter = inviter

        cursor.execute(
            "INSERT INTO users (user_id, username, invited_by) VALUES (?, ?, ?)",
            (uid, username, valid_inviter)
        )
        if valid_inviter:
            cursor.execute(
                "UPDATE users SET referrals=referrals+1, balance=balance+? WHERE user_id=?",
                (reward, valid_inviter)
            )
        db.commit()
    return True

@bot.message_handler(commands=["start"])
def start(message):
    uid = message.from_user.id
    if check_ban_message(message):
        return
    inviter = None
    parts = (message.text or "").split()
    if len(parts) > 1:
        try:
            inviter = int(parts[1])
        except ValueError:
            inviter = None
    register_user(message, inviter)
    bot.send_message(
        uid,
        "🎉 أهلاً بك في البوت التفاعلي!\n\nاختر الخدمة المطلوبة من القائمة أدناه 👇",
        reply_markup=main_menu_markup()
    )

@bot.message_handler(commands=["admin"])
def admin_panel(message):
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ هذه اللوحة للمشرفين فقط.")
        return
    bot.send_message(
        message.chat.id,
        "👨‍💻 لوحة التحكم والإدارة",
        reply_markup=admin_menu_markup()
    )

# ==================================================
# معالجة الضغطات (Callback Queries)
# ==================================================
@bot.callback_query_handler(func=lambda call: True)
def handle_callbacks(call):
    uid = call.from_user.id
    if check_ban_callback(call):
        return

    chat_id = call.message.chat.id if (call.message and call.message.chat) else uid

    if getattr(call, "game_short_name", None) == "agla_black":
        bot.answer_callback_query(
            call.id,
            url=f"https://t.me/{BOT_USERNAME}?game=agla_black"
        )
        return

    data = call.data or ""

    if data.startswith("reply_user_"):
        if not is_admin(uid):
            bot.answer_callback_query(call.id, "غير مصرح لك", show_alert=True)
            return
        target_id = data.replace("reply_user_", "")
        states[uid] = f"admin_reply_to_{target_id}"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "اكتب ردك الآن:")
        return

    if data.startswith("approve_wd_"):
        if not is_admin(uid):
            bot.answer_callback_query(call.id, "غير مصرح لك", show_alert=True)
            return
        target_uid = data.replace("approve_wd_", "")
        try:
            if call.message and call.message.chat:
                bot.edit_message_text(
                    (call.message.text or "") + "\n\n✅ حالة الطلب: تم القبول بنجاح ✔️",
                    call.message.chat.id,
                    call.message.message_id
                )
            bot.send_message(int(target_uid), "🎉 تم قبول طلب السحب الخاص بك وتمت معالجته بنجاح!")
            bot.answer_callback_query(call.id, "✅ تم قبول الطلب وإشعار المستخدم.")
        except Exception as e:
            bot.answer_callback_query(call.id, f"خطأ: {e}", show_alert=True)
        return

    if data.startswith("reject_wd_"):
        if not is_admin(uid):
            bot.answer_callback_query(call.id, "⛔ للمشرفين فقط", show_alert=True)
            return
        parts = data.replace("reject_wd_", "").split("_")
        target_uid = parts[0]
        amount = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        try:
            if amount > 0:
                with db_lock:
                    cursor.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amount, int(target_uid)))
                    db.commit()
            if call.message and call.message.chat:
                bot.edit_message_text(
                    (call.message.text or "") + "\n\n❌ حالة الطلب: تم الرفض وإعادة الرصيد 🔄",
                    call.message.chat.id,
                    call.message.message_id
                )
            bot.send_message(int(target_uid), f"❌ عذراً، تم رفض طلب السحب وتمت إعادة {amount} نقطة إلى رصيدك.")
            bot.answer_callback_query(call.id, "❌ تم رفض الطلب وإعادة الرصيد.")
        except Exception as e:
            bot.answer_callback_query(call.id, f"خطأ: {e}", show_alert=True)
        return

    if data == "btn_ref":
        link = f"https://t.me/{BOT_USERNAME}?start={uid}"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, f"🔗 رابط الإحالة الخاص بك:\n\n{link}")

    elif data == "btn_balance":
        user = get_user(uid)
        if not user:
            register_user(call.message or call)
            user = get_user(uid)
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, f"💰 رصيدك الحالي: {user[2]} نقطة")

    elif data == "btn_withdraw":
        user = get_user(uid)
        if not user:
            register_user(call.message or call)
            user = get_user(uid)
        min_w = int(get_setting("min_withdraw") or 100)
        if user[2] < min_w:
            bot.answer_callback_query(call.id, f"❌ رصيدك غير كافٍ. الحد الأدنى للسحب هو {min_w} نقطة.", show_alert=True)
            return

        today_str = date.today().isoformat()
        with db_lock:
            cursor.execute("SELECT count FROM daily_withdraw_counts WHERE user_id=? AND withdraw_date=?", (uid, today_str))
            row = cursor.fetchone()
            cursor.execute("SELECT method_name FROM withdraw_methods ORDER BY id ASC")
            db_methods = cursor.fetchall()

        current_count = row[0] if row else 0
        daily_limit = int(get_setting("daily_withdraw_limit") or 17)

        if current_count >= daily_limit:
            bot.answer_callback_query(call.id, f"⚠️ وصلت لسقف السحب اليومي ({daily_limit} عمليات).", show_alert=True)
            return

        if not db_methods:
            bot.answer_callback_query(call.id, "⚠️ لم يتم إضافة طرق سحب بعد من قِبل الإدارة.", show_alert=True)
            return

        kb = types.InlineKeyboardMarkup(row_width=1)
        for m in db_methods:
            kb.add(types.InlineKeyboardButton(f"💳 {m[0]}", callback_data=f"withdraw_meth_{m[0]}"))

        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "💸 اختر طريقة السحب المناسبة:", reply_markup=kb)

    elif data.startswith("withdraw_meth_"):
        meth_name = data.replace("withdraw_meth_", "")
        states[uid] = f"withdraw_amount_{meth_name}"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, f"📝 الطريقة المحددة: {meth_name}\n\nأرسل الآن المبلغ المراد سحبه (أرقام فقط):")

    elif data == "btn_gift":
        states[uid] = "user_gift"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "🎁 أرسل كود الهدية الآن:")

    elif data == "btn_daily":
        today = date.today().isoformat()
        with db_lock:
            cursor.execute("SELECT claim_date FROM daily_claims WHERE user_id=?", (uid,))
            row = cursor.fetchone()
        if row and row[0] == today:
            bot.answer_callback_query(call.id, "⏳ استلمت مكافأتك اليومية مسبقاً!", show_alert=True)
            return

        daily_points = int(get_setting("daily_gift_val") or 5)
        with db_lock:
            cursor.execute("INSERT OR REPLACE INTO daily_claims (user_id, claim_date) VALUES (?, ?)", (uid, today))
            cursor.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (daily_points, uid))
            db.commit()

        try:
            uname = f"@{call.from_user.username}" if call.from_user.username else "لا يوجد"
            bot.send_message(
                BALANCE_CHANNEL,
                f"🎯 استلام مكافأة يومية جديدة:\n\n"
                f"👤 المستخدم: {uname} (ID: {uid})\n"
                f"🎁 القيمة: {daily_points} نقطة"
            )
        except Exception as e:
            print(f"Error sending daily reward notice: {e}")

        bot.answer_callback_query(call.id, f"🎉 مبروك، حصلت على {daily_points} نقاط!", show_alert=True)

    elif data == "btn_my_info":
        user = get_user(uid)
        if not user:
            register_user(call.message or call)
            user = get_user(uid)
        uname = f"@{user[1]}" if user[1] else "لا يوجد"
        bot.answer_callback_query(call.id)
        bot.send_message(
            chat_id,
            f"ℹ️ معلومات حسابك:\n\n🆔 المعرف: {uid}\n👤 اليوزر: {uname}\n💰 الرصيد: {user[2]} نقطة\n👥 الإحالات: {user[3]}"
        )

    elif data == "btn_leaderboard":
        with db_lock:
            cursor.execute("SELECT username, user_id, referrals FROM users ORDER BY referrals DESC LIMIT 5")
            top_users = cursor.fetchall()
        text = "🏆 قائمة المتصدرين (أعلى الإحالات):\n\n"
        for i, u in enumerate(top_users, 1):
            name = f"@{u[0]}" if u[0] else f"ID: {u[1]}"
            text += f"{i}. {name} ⟵ {u[2]} إحالة\n"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, text)

    elif data == "btn_support":
        states[uid] = "user_support"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "📞 أرسل رسالتك لفريق الدعم الفني:")

    elif data == "adm_main_menu":
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "🏠 القائمة الرئيسية:", reply_markup=main_menu_markup())

    elif data == "adm_panel":
        if not is_admin(uid):
            return
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "👨‍💻 لوحة الإدارة:", reply_markup=admin_menu_markup())

    elif data == "adm_stats":
        if not is_admin(uid):
            return
        with db_lock:
            cursor.execute("SELECT COUNT(*) FROM users")
            u_count = cursor.fetchone()[0]
            cursor.execute("SELECT COALESCE(SUM(balance), 0) FROM users")
            p_total = cursor.fetchone()[0]
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, f"📊 إحصائيات البوت:\n\n👥 المستخدمين: {u_count}\n💰 إجمالي الأرصدة: {p_total}")

    elif data == "adm_ref_reward":
        if not is_owner(uid):
            bot.answer_callback_query(call.id, "⛔ للمدير الأساسي فقط", show_alert=True)
            return
        states[uid] = "admin_ref"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, f"🎁 مكافأة الإحالات الحالية: {get_setting('ref_reward')}\nأرسل القيمة الجديدة:")

    elif data == "adm_temp_ref":
        if not is_admin(uid):
            return
        temp_ref_data.pop(uid, None)
        states[uid] = "admin_temp_ref_value"
        bot.answer_callback_query(call.id)
        bot.send_message(
            chat_id,
            "🔥 إعداد مكافأة الإحالات المؤقتة\n\n1️⃣ أرسل الآن قيمة المكافأة (أرقام فقط):"
        )

    elif data == "adm_withdraw_req":
        if not is_admin(uid):
            return
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, f"📥 طلبات السحب تصل مباشرة لقناة: {WITHDRAW_CHANNEL}")

    elif data == "adm_withdraw_limits":
        if not is_admin(uid):
            return
        states[uid] = "admin_set_min_w"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, f"⚖️ الحد الأدنى الحالي: {get_setting('min_withdraw')}\nأرسل القيمة الجديدة:")

    elif data == "adm_daily_limit":
        if not is_admin(uid):
            return
        states[uid] = "admin_set_daily_limit"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, f"📅 سقف السحب اليومي الحالي: {get_setting('daily_withdraw_limit')}\nأرسل العدد الجديد:")

    elif data == "adm_add_chan":
        if not is_admin(uid):
            return
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "➕ أرسل معرف القناة المراد إضافتها:")

    elif data == "adm_del_chan":
        if not is_admin(uid):
            return
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "🗑️ أرسل معرف القناة المراد حذفها:")

    elif data == "adm_add_balance":
        if not is_admin(uid):
            return
        states[uid] = "admin_points"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "💰 أرسل المعرف والكمية (مثال: 123456789 50):")

    elif data == "adm_sub_balance":
        if not is_admin(uid):
            return
        states[uid] = "admin_sub_points"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "💸 أرسل المعرف والكمية للخصم (مثال: 123456789 20):")

    elif data == "adm_manage_users":
        if not is_admin(uid):
            return
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "👥 إدارة المستخدمين.")

    elif data == "adm_broadcast":
        if not is_admin(uid):
            return
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "📢 أرسل نص الإعلان:")

    elif data == "adm_manage_gifts":
        if not is_admin(uid):
            return
        with db_lock:
            cursor.execute("SELECT code, amount, max_uses, used_count FROM gifts WHERE used_count < max_uses")
            rows = cursor.fetchall()
        res = "📋 الأكواد النشطة:\n\n"
        for r in rows:
            res += f"🔑 {r[0]} ⟵ القيمة: {r[1]} | الاستخدامات: {r[3]}/{r[2]}\n"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, res if rows else "📭 لا توجد أكواد نشطة.")

    elif data == "adm_create_gift":
        if not is_admin(uid):
            return
        states[uid] = "admin_gift_name"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "🎟️ خطوة 1/3: أرسل الآن اسم الكود (مثلاً: WELCOME):")

    elif data == "adm_del_old_gifts":
        if not is_admin(uid):
            return
        with db_lock:
            cursor.execute("DELETE FROM gifts WHERE used_count >= max_uses")
            db.commit()
        bot.answer_callback_query(call.id, "🗑️ تم حذف الأكواد المنتهية!", show_alert=True)

    elif data == "adm_reset_all":
        if not is_owner(uid):
            bot.answer_callback_query(call.id, "⛔ للمدير الأساسي فقط", show_alert=True)
            return
        with db_lock:
            cursor.execute("UPDATE users SET balance=0")
            db.commit()
        bot.answer_callback_query(call.id, "♻️ تم تصفير جميع الأرصدة!", show_alert=True)

    elif data == "adm_daily_gift_val":
        if not is_admin(uid):
            return
        states[uid] = "admin_daily_val"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "🎁 أرسل القيمة الجديدة للهدية اليومية:")

    elif data == "adm_edit_desc":
        if not is_admin(uid):
            return
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "📖 أرسل شرح البوت الجديد:")

    elif data == "adm_wheel":
        if not is_admin(uid):
            return
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "🎡 إدارة عجلة الحظ:", reply_markup=wheel_menu_markup())

    elif data == "adm_withdraw_methods":
        if not is_admin(uid):
            return
        methods = get_withdraw_methods()
        msg_text = "💳 طرق السحب الحالية:\n\n"
        if methods:
            for idx, (_, m_name, m_q) in enumerate(methods, 1):
                msg_text += f"{idx}. {m_name}\n   ❓ السؤال: {m_q}\n"
        else:
            msg_text += "📭 لا توجد طرق سحب مضافة حالياً.\n"
        msg_text += "\nاختر إضافة طريقة أو اضغط على طريقة لحذفها:"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, msg_text, reply_markup=withdraw_methods_admin_markup())

    elif data == "wd_meth_add":
        if not is_admin(uid):
            return
        temp_method_data.pop(uid, None)
        states[uid] = "admin_wd_meth_name"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "➕ أرسل الآن **اسم طريقة السحب** أولاً:")

    elif data.startswith("wd_meth_del_"):
        if not is_admin(uid):
            return
        m_id_str = data.replace("wd_meth_del_", "")
        if m_id_str.isdigit():
            with db_lock:
                cursor.execute("DELETE FROM withdraw_methods WHERE id=?", (int(m_id_str),))
                db.commit()
            bot.answer_callback_query(call.id, "🗑️ تم حذف طريقة السحب.", show_alert=True)
            methods = get_withdraw_methods()
            msg_text = "💳 طرق السحب الحالية:\n\n"
            if methods:
                for idx, (_, m_name, m_q) in enumerate(methods, 1):
                    msg_text += f"{idx}. {m_name}\n   ❓ السؤال: {m_q}\n"
            else:
                msg_text += "📭 لا توجد طرق سحب مضافة حالياً.\n"
            msg_text += "\nاختر إضافة طريقة أو اضغط على طريقة لحذفها:"
            if call.message and call.message.chat:
                bot.edit_message_text(
                    msg_text,
                    call.message.chat.id,
                    call.message.message_id,
                    reply_markup=withdraw_methods_admin_markup()
                )
            else:
                bot.send_message(chat_id, msg_text, reply_markup=withdraw_methods_admin_markup())

    elif data == "wh_settings":
        if not is_admin(uid):
            return
        status_text = "مفعّلة ✅" if is_wheel_enabled() else "متوقفة 🛑"
        bot.answer_callback_query(call.id)
        bot.send_message(
            chat_id,
            f"⚙️ إعدادات عجلة الحظ\n\nالحالة الحالية: {status_text}",
            reply_markup=wheel_settings_markup()
        )

    elif data == "wh_toggle_off":
        if not is_admin(uid):
            return
        save_setting("wheel_enabled", "0")
        bot.answer_callback_query(call.id, "🛑 تم إيقاف تشغيل عجلة الحظ.", show_alert=True)
        if call.message and call.message.chat:
            bot.edit_message_text(
                "⚙️ إعدادات عجلة الحظ\n\nالحالة الحالية: متوقفة 🛑",
                call.message.chat.id,
                call.message.message_id,
                reply_markup=wheel_settings_markup()
            )
        else:
            bot.send_message(
                chat_id,
                "⚙️ إعدادات عجلة الحظ\n\nالحالة الحالية: متوقفة 🛑",
                reply_markup=wheel_settings_markup()
            )

    elif data == "wh_toggle_on":
        if not is_admin(uid):
            return
        save_setting("wheel_enabled", "1")
        bot.answer_callback_query(call.id, "✅ تم تشغيل عجلة الحظ.", show_alert=True)
        if call.message and call.message.chat:
            bot.edit_message_text(
                "⚙️ إعدادات عجلة الحظ\n\nالحالة الحالية: مفعّلة ✅",
                call.message.chat.id,
                call.message.message_id,
                reply_markup=wheel_settings_markup()
            )
        else:
            bot.send_message(
                chat_id,
                "⚙️ إعدادات عجلة الحظ\n\nالحالة الحالية: مفعّلة ✅",
                reply_markup=wheel_settings_markup()
            )

    elif data == "wh_add_prize":
        if not is_admin(uid):
            return
        states[uid] = "admin_wheel_prize"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, "➕ أرسل اسم الجائزة واحتمالها (مثال: 50نقطة 1.5):")

    elif data == "wh_list_prizes":
        if not is_admin(uid):
            return
        with db_lock:
            cursor.execute("SELECT prize_name, probability FROM wheel_prizes")
            rows = cursor.fetchall()
        res = "🎁 الجوائز النشطة:\n\n"
        for r in rows:
            res += f"🏆 {r[0]} — {r[1]}%\n"
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, res if rows else "📭 لا توجد جوائز.")

    elif data == "wh_users":
        if not is_admin(uid):
            return
        with db_lock:
            cursor.execute("SELECT COUNT(*), COALESCE(SUM(spins), 0) FROM users")
            u_cnt, tot_spins = cursor.fetchone()
        bot.answer_callback_query(call.id)
        bot.send_message(
            chat_id,
            f"👥 إدارة مستخدمي العجلة\n\n"
            f"👤 إجمالي المستخدمين: {u_cnt}\n"
            f"🎡 إجمالي اللفات المسجلة: {tot_spins}",
            reply_markup=wheel_users_markup()
        )

    elif data == "wh_add_spin":
        if not is_admin(uid):
            return
        states[uid] = "admin_wh_add_spin"
        bot.answer_callback_query(call.id)
        bot.send_message(
            chat_id,
            "🎡 أرسل آيدي المستخدم وعدد اللفات المراد إضافتها (مثال: 123456789 2):"
        )

    elif data == "wh_stats":
        if not is_admin(uid):
            return
        with db_lock:
            cursor.execute("SELECT SUM(probability) FROM wheel_prizes")
            tot = cursor.fetchone()[0] or 0.0
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, f"🔄 مجموع احتمالات العجلة: {tot}%")

# ==================================================
# استقبال النصوص والحالات
# ==================================================
@bot.message_handler(content_types=["text"], func=lambda m: not (m.text or "").startswith("/"))
def handle_text(message):
    uid = message.from_user.id
    text = (message.text or "").strip()

    if text == "إلغاء":
        states.pop(uid, None)
        temp_withdraw_data.pop(uid, None)
        temp_gift_data.pop(uid, None)
        temp_ref_data.pop(uid, None)
        temp_method_data.pop(uid, None)
        bot.reply_to(message, "تم إلغاء العملية.")
        return

    if check_ban_message(message):
        return

    state = states.get(uid)

    if state == "admin_wd_meth_name":
        if not is_admin(uid):
            states.pop(uid, None)
            return
        if not text:
            bot.reply_to(message, "❌ يرجى إرسال اسم صحيح لطريقة السحب:")
            return
        temp_method_data[uid] = {"name": text}
        states[uid] = "admin_wd_meth_question"
        bot.reply_to(
            message,
            f"✅ تم حفظ الاسم: {text}\n\n❓ أرسل الآن **السؤال الثاني** الذي سيظهر للمستخدم عند اختيار هذه الطريقة:"
        )
        return

    if state == "admin_wd_meth_question":
        if not is_admin(uid):
            states.pop(uid, None)
            return
        info = temp_method_data.get(uid)
        if not info:
            states.pop(uid, None)
            bot.reply_to(message, "❌ حدث خطأ، أعد المحاولة من قسم طرق السحب.")
            return
        if not text:
            bot.reply_to(message, "❌ يرجى إرسال نص السؤال:")
            return
        m_name = info["name"]
        with db_lock:
            cursor.execute(
                "INSERT OR REPLACE INTO withdraw_methods (method_name, question) VALUES (?, ?)",
                (m_name, text)
            )
            db.commit()
        states.pop(uid, None)
        temp_method_data.pop(uid, None)
        bot.reply_to(
            message,
            f"✅ تمت إضافة طريقة السحب بنجاح!\n\n💳 الطريقة: {m_name}\n❓ السؤال: {text}",
            reply_markup=withdraw_methods_admin_markup()
        )
        return

    if state == "admin_temp_ref_value":
        if not is_admin(uid):
            states.pop(uid, None)
            return
        try:
            val = int(text)
            if val <= 0:
                bot.reply_to(message, "❌ يرجى إرسال قيمة أكبر من صفر:")
                return
            temp_ref_data[uid] = {"reward": val}
            states[uid] = "admin_temp_ref_minutes"
            bot.reply_to(
                message,
                f"✅ تم تحديد القيمة: {val} نقطة.\n\n2️⃣ أرسل الآن الوقت بالدقائق (أرقام فقط):"
            )
        except ValueError:
            bot.reply_to(message, "❌ يرجى إرسال أرقام صحيحة فقط للقيمة:")
        return

    if state == "admin_temp_ref_minutes":
        if not is_admin(uid):
            states.pop(uid, None)
            return
        try:
            minutes = int(text)
            if minutes <= 0:
                bot.reply_to(message, "❌ يرجى إرسال عدد دقائق أكبر من صفر:")
                return
            info = temp_ref_data.get(uid)
            if not info:
                states.pop(uid, None)
                bot.reply_to(message, "❌ حدث خطأ، أعد المحاولة من لوحة الإدارة.")
                return
            reward_val = info["reward"]
            until_dt = datetime.now() + timedelta(minutes=minutes)
            save_setting("temp_ref_reward", str(reward_val))
            save_setting("temp_ref_until", until_dt.isoformat())
            states.pop(uid, None)
            temp_ref_data.pop(uid, None)
            bot.reply_to(
                message,
                f"🔥 تم تفعيل مكافأة الإحالات المؤقتة بنجاح!\n\n"
                f"🎁 القيمة: {reward_val} نقطة\n"
                f"⏱️ المدة: {minutes} دقيقة\n"
                f"⏳ تنتهي في: {until_dt.strftime('%Y-%m-%d %H:%M:%S')}"
            )
        except ValueError:
            bot.reply_to(message, "❌ يرجى إرسال رقم صحيح للوقت بالدقائق:")
        return

    if state == "admin_wh_add_spin":
        if not is_admin(uid):
            states.pop(uid, None)
            return
        try:
            parts = text.split()
            if len(parts) != 2:
                raise ValueError("Invalid format")
            target_id = int(parts[0])
            spins_add = int(parts[1])
            if spins_add <= 0:
                bot.reply_to(message, "❌ يجب أن يكون عدد اللفات أكبر من صفر.")
                return
            with db_lock:
                cursor.execute("SELECT spins FROM users WHERE user_id=?", (target_id,))
                row = cursor.fetchone()
                if not row:
                    bot.reply_to(message, "❌ هذا المستخدم غير مسجل في قاعدة بيانات البوت.")
                    return
                cursor.execute("UPDATE users SET spins = COALESCE(spins, 0) + ? WHERE user_id=?", (spins_add, target_id))
                db.commit()
                cursor.execute("SELECT spins FROM users WHERE user_id=?", (target_id,))
                new_spins = cursor.fetchone()[0]
            states.pop(uid, None)
            bot.reply_to(
                message,
                f"✅ تمت إضافة {spins_add} لفة للمستخدم {target_id}.\n🎡 إجمالي لفاته الآن: {new_spins}"
            )
            try:
                bot.send_message(target_id, f"🎡 مبروك! أضافت الإدارة لك {spins_add} لفة في عجلة الحظ.")
            except Exception:
                pass
        except ValueError:
            bot.reply_to(message, "❌ صيغة خاطئة. أرسل الآيدي وعدد اللفات مثل: 123456789 2")
        return

    if state and state.startswith("admin_reply_to_"):
        target_id = int(state.replace("admin_reply_to_", ""))
        try:
            bot.send_message(target_id, f"💬 رد من الدعم الفني:\n\n{text}")
            states.pop(uid, None)
            bot.reply_to(message, "✅ تم إرسال الرد إلى المستخدم بنجاح!")
        except Exception as e:
            bot.reply_to(message, f"❌ خطأ أثناء إرسال الرد: {e}")
        return

    if state == "admin_gift_name":
        temp_gift_data[uid] = {"code": text.upper()}
        states[uid] = "admin_gift_amount"
        bot.reply_to(message, f"✅ اسم الكود: {text.upper()}\n\n📝 خطوة 2/3: أرسل الآن قيمة الكود بالنقاط (أرقام فقط):")
        return

    if state == "admin_gift_amount":
        try:
            amount = int(text)
            temp_gift_data[uid]["amount"] = amount
            states[uid] = "admin_gift_uses"
            bot.reply_to(message, f"✅ القيمة: {amount} نقطة.\n\n👥 خطوة 3/3: أرسل الآن عدد المستخدمين الذين يمكنهم استخدام هذا الكود (أرقام فقط):")
        except ValueError:
            bot.reply_to(message, "❌ يرجى إرسال أرقام صحيحة فقط للقيمة:")
        return

    if state == "admin_gift_uses":
        try:
            max_uses = int(text)
            gift_info = temp_gift_data.get(uid)
            if not gift_info:
                states.pop(uid, None)
                bot.reply_to(message, "❌ حدث خطأ، يرجى إعادة محاولة إنشاء الكود.")
                return

            code = gift_info["code"]
            amount = gift_info["amount"]

            with db_lock:
                cursor.execute("INSERT OR REPLACE INTO gifts (code, amount, max_uses, used_count) VALUES (?, ?, ?, 0)", (code, amount, max_uses))
                db.commit()

            states.pop(uid, None)
            temp_gift_data.pop(uid, None)
            bot.reply_to(message, f"🎉 تم إنشاء كود الهدية بنجاح!\n\n🔑 الكود: {code}\n💰 القيمة: {amount} نقطة\n👥 مخصص لـ: {max_uses} مستخدمين")
        except ValueError:
            bot.reply_to(message, "❌ يرجى إرسال رقم صحيح لعدد المستخدمين:")
        return

    if state and state.startswith("withdraw_amount_"):
        meth = state.replace("withdraw_amount_", "")
        user = get_user(uid)
        if not user:
            register_user(message)
            user = get_user(uid)
        try:
            amount = int(text)
            min_w = int(get_setting("min_withdraw") or 100)
            if amount < min_w:
                bot.reply_to(message, f"❌ أقل مبلغ للسحب هو {min_w} نقطة:")
                return
            if user[2] < amount:
                bot.reply_to(message, "❌ رصيدك لا يكفي:")
                return

            temp_withdraw_data[uid] = {"method": meth, "amount": amount}
            states[uid] = f"withdraw_address_{meth}"
            question_text = get_method_question(meth)
            bot.reply_to(message, f"✅ المبلغ المطلوب: {amount} نقطة.\n\n📝 {question_text}")
        except ValueError:
            bot.reply_to(message, "❌ أرسل أرقاماً صحيحة فقط:")
        return

    if state and state.startswith("withdraw_address_"):
        data = temp_withdraw_data.get(uid)
        if not data:
            states.pop(uid, None)
            bot.reply_to(message, "❌ حدث خطأ، يرجى إعادة بدء طلب السحب.")
            return
        meth = data["method"]
        amount = data["amount"]
        address = text
        user = get_user(uid)
        if not user or user[2] < amount:
            states.pop(uid, None)
            temp_withdraw_data.pop(uid, None)
            bot.reply_to(message, "❌ رصيدك غير كافٍ لإتمام السحب.")
            return

        today_str = date.today().isoformat()
        with db_lock:
            cursor.execute("UPDATE users SET balance=balance-? WHERE user_id=?", (amount, uid))
            cursor.execute("""
                INSERT INTO daily_withdraw_counts (user_id, withdraw_date, count)
                VALUES (?, ?, 1)
                ON CONFLICT(user_id, withdraw_date) DO UPDATE SET count = count + 1
            """, (uid, today_str))
            db.commit()

        states.pop(uid, None)
        temp_withdraw_data.pop(uid, None)

        uname = f"@{message.from_user.username}" if message.from_user.username else "لا يوجد"
        wd_text = (
            f"💸 طلب سحب جديد:\n\n"
            f"👤 المستخدم: {uname} (ID: {uid})\n"
            f"💳 الطريقة: {meth}\n"
            f"💰 المبلغ: {amount} نقطة\n"
            f"📌 العنوان / الحساب: {address}"
        )
        kb_wd = types.InlineKeyboardMarkup(row_width=2)
        kb_wd.add(
            types.InlineKeyboardButton("✅ قبول", callback_data=f"approve_wd_{uid}"),
            types.InlineKeyboardButton("❌ رفض وإعادة الرصيد", callback_data=f"reject_wd_{uid}_{amount}")
        )
        try:
            bot.send_message(WITHDRAW_CHANNEL, wd_text, reply_markup=kb_wd)
        except Exception as e:
            print(f"Error sending withdraw request to channel: {e}")

        bot.reply_to(message, "✅ تم إرسال طلب السحب بنجاح وسيتم مراجعته قريباً.")
        return

    if state == "user_gift":
        code = text.upper()
        with db_lock:
            cursor.execute("SELECT amount, max_uses, used_count FROM gifts WHERE code=?", (code,))
            gift = cursor.fetchone()
            if not gift:
                bot.reply_to(message, "❌ كود الهدية غير صحيح.")
                states.pop(uid, None)
                return
            amount, max_uses, used_count = gift
            if used_count >= max_uses:
                bot.reply_to(message, "❌ تم استهلاك هذا الكود بالكامل.")
                states.pop(uid, None)
                return
            cursor.execute("SELECT 1 FROM gift_usages WHERE user_id=? AND code=?", (uid, code))
            if cursor.fetchone():
                bot.reply_to(message, "❌ لقد استخدمت هذا الكود مسبقاً.")
                states.pop(uid, None)
                return

            if not get_user(uid):
                cursor.execute("INSERT INTO users (user_id, username) VALUES (?, ?)", (uid, message.from_user.username or ""))
            cursor.execute("INSERT INTO gift_usages (user_id, code) VALUES (?, ?)", (uid, code))
            cursor.execute("UPDATE gifts SET used_count = used_count + 1 WHERE code=?", (code,))
            cursor.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (amount, uid))
            db.commit()

        states.pop(uid, None)
        bot.reply_to(message, f"🎉 مبروك! تم إضافة {amount} نقطة إلى رصيدك.")
        return

    if state == "user_support":
        uname = f"@{message.from_user.username}" if message.from_user.username else "لا يوجد"
        kb_sup = types.InlineKeyboardMarkup()
        kb_sup.add(types.InlineKeyboardButton("💬 رد على المستخدم", callback_data=f"reply_user_{uid}"))
        try:
            bot.send_message(
                SUPPORT_CHANNEL,
                f"📩 رسالة دعم فني جديدة:\n\n👤 المستخدم: {uname} (ID: {uid})\n📝 الرسالة:\n{text}",
                reply_markup=kb_sup
            )
            states.pop(uid, None)
            bot.reply_to(message, "✅ تم إرسال رسالتك إلى الدعم الفني بنجاح.")
        except Exception as e:
            bot.reply_to(message, f"❌ تعذر إرسال الرسالة: {e}")
        return

    if state == "admin_ref" and is_owner(uid):
        try:
            val = int(text)
            save_setting("ref_reward", val)
            states.pop(uid, None)
            bot.reply_to(message, f"✅ تم تحديث مكافأة الإحالات إلى {val} نقطة.")
        except ValueError:
            bot.reply_to(message, "❌ أرسل رقماً صحيحاً.")
        return

    if state == "admin_set_min_w" and is_admin(uid):
        try:
            val = int(text)
            save_setting("min_withdraw", val)
            states.pop(uid, None)
            bot.reply_to(message, f"✅ تم تحديث الحد الأدنى للسحب إلى {val} نقطة.")
        except ValueError:
            bot.reply_to(message, "❌ أرسل رقماً صحيحاً.")
        return

    if state == "admin_set_daily_limit" and is_admin(uid):
        try:
            val = int(text)
            save_setting("daily_withdraw_limit", val)
            states.pop(uid, None)
            bot.reply_to(message, f"✅ تم تحديث سقف السحب اليومي إلى {val}.")
        except ValueError:
            bot.reply_to(message, "❌ أرسل رقماً صحيحاً.")
        return

    if state == "admin_points" and is_admin(uid):
        try:
            parts = text.split()
            target_id, pts = int(parts[0]), int(parts[1])
            with db_lock:
                cursor.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (pts, target_id))
                db.commit()
            states.pop(uid, None)
            bot.reply_to(message, f"✅ تم إضافة {pts} نقطة للمستخدم {target_id}.")
        except Exception:
            bot.reply_to(message, "❌ صيغة غير صحيحة. مثال: 123456789 50")
        return

    if state == "admin_sub_points" and is_admin(uid):
        try:
            parts = text.split()
            target_id, pts = int(parts[0]), int(parts[1])
            with db_lock:
                cursor.execute("UPDATE users SET balance = balance - ? WHERE user_id=?", (pts, target_id))
                db.commit()
            states.pop(uid, None)
            bot.reply_to(message, f"✅ تم خصم {pts} نقطة من المستخدم {target_id}.")
        except Exception:
            bot.reply_to(message, "❌ صيغة غير صحيحة. مثال: 123456789 20")
        return

    if state == "admin_daily_val" and is_admin(uid):
        try:
            val = int(text)
            save_setting("daily_gift_val", val)
            states.pop(uid, None)
            bot.reply_to(message, f"✅ تم تحديث قيمة الهدية اليومية إلى {val} نقطة.")
        except ValueError:
            bot.reply_to(message, "❌ أرسل رقماً صحيحاً.")
        return

    if state == "admin_wheel_prize" and is_admin(uid):
        try:
            parts = text.rsplit(" ", 1)
            p_name = parts[0].strip()
            prob = float(parts[1])
            with db_lock:
                cursor.execute("INSERT INTO wheel_prizes (prize_name, probability) VALUES (?, ?)", (p_name, prob))
                db.commit()
            states.pop(uid, None)
            bot.reply_to(message, f"✅ تمت إضافة الجائزة: {p_name} ({prob}%)")
        except Exception:
            bot.reply_to(message, "❌ صيغة غير صحيحة. مثال: 50نقطة 1.5")
        return

# ==================================================
# حلقة التشغيل الرئيسية (Polling)
# ==================================================
if __name__ == "__main__":
    print("Bot and Flask WebApp are starting...")
    while True:
        try:
            bot.infinity_polling(skip_pending=True, timeout=20, long_polling_timeout=20)
        except Exception as e:
            print(f"Polling error: {e}")
            time.sleep(5)
