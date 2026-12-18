# app.py - NICL system, all stages (Python + Flask + SQLite)
import os
import re
import sqlite3
import secrets
from urllib.parse import urlencode
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
from pathlib import Path
from flask import (Flask, g, render_template, request, redirect, url_for, session, flash,
                   abort, get_flashed_messages, send_from_directory)
from markupsafe import Markup
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE = Path(__file__).parent
DB_FILE = BASE / "nicl.db"
UPLOADS = BASE / "uploads"                       # attached documents are saved here
VAT_PERCENT = 18
# Details printed on every quotation. Edit these to match your company.
COMPANY = {
    "name": "NKONYA INVESTMENT CO LTD", "tagline": "Supplier of Personal Protective Equipments",
    "tin": "129-774-495", "vrn": "40-025268-A", "po_box": "P.O.BOX 60689", "city": "DAR ES SALAAM",
    "phone": "+255719(754)767675", "website": "www.nkonya.co.tz", "email": "info@nkonya.co.tz",
}
QUOTE_TERMS = [
    "Payment terms: We accept payment on cash basis.",
    "Delivery point and time: NICL will deliver the goods at {place} within 24 hours after LPO signing.",
]
# Quotations are approved by the CEO, then emailed manually by the Admin.
ALLOWED_FILES = {"pdf", "png", "jpg", "jpeg", "doc", "docx", "xls", "xlsx"}
IMAGE_FILES = {"png", "jpg", "jpeg", "webp"}      # product photos must be one of these
# Starting categories for the products page. Staff can add, rename and delete categories under Stock > Categories.
SEED_CATEGORIES = [
    ("PPEs", "Protective equipment for the head, eyes, ears, lungs, hands, feet and body, plus fire, fall and high-visibility safety.",
     ["Head and Face Protection", "Eye Protection", "Hearing Protection", "Respiratory Protection", "Hand Protection", "Safety Footwear",
      "Body Protection", "Fire Safety PPE", "High-Visibility and Reflective Wear", "Fall Protection", "Other Safety Equipment"]),
    ("Industrial Work Wear", "Durable work clothing for sites, workshops, factories and security teams.", []),
    ("Uniforms", "Uniforms for hospitals, offices and schools.", ["Hospital Uniforms", "Executive Uniforms", "School Uniforms"]),
    ("Cleaning Tools", "Brushes, squeegees, mops and other tools for keeping workplaces clean.", ["Brushes", "Squeegees and Scrapers", "Mops"]),
]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

app = Flask(__name__)
app.secret_key = os.environ.get("NICL_SECRET", "change-this-secret-key")   # set a long random value for real use
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024                         # files up to 10 MB

# Starting accounts (username, password, role). CHANGE THESE before the first run.
DEFAULT_USERS = [
    ("admin",    "ChangeMe-admin1", "admin"),
    ("stock",    "ChangeMe-stock1", "stock_manager"),
    ("ceo",      "ChangeMe-ceo1",   "ceo"),
    ("delivery", "ChangeMe-deliv1", "delivery"),
]

# All money is stored as whole cents (integers), so there are no rounding errors.
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL, role TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS customers (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, location TEXT NOT NULL,
    address TEXT, contact_person TEXT NOT NULL, contact_phone TEXT NOT NULL, contact_email TEXT,
    earned_by TEXT NOT NULL, credit_days INTEGER NOT NULL DEFAULT 30);
CREATE TABLE IF NOT EXISTS products (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, description TEXT,
    buying_price INTEGER NOT NULL, selling_price INTEGER NOT NULL, qty INTEGER NOT NULL, limit_qty INTEGER NOT NULL DEFAULT 0, unit TEXT NOT NULL DEFAULT 'PCS', photo TEXT);
CREATE TABLE IF NOT EXISTS quotes (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    name TEXT, contact TEXT, product TEXT, qty INTEGER, place TEXT, notes TEXT,
    email TEXT, quote_no TEXT, status TEXT NOT NULL DEFAULT 'pending',   -- pending, approved
    approved_by TEXT, approved_at TEXT, emailed_at TEXT, email_error TEXT);
CREATE TABLE IF NOT EXISTS quote_items (id INTEGER PRIMARY KEY AUTOINCREMENT, quote_id INTEGER NOT NULL,
    product TEXT NOT NULL, qty INTEGER NOT NULL, unit TEXT NOT NULL DEFAULT 'PCS', unit_price INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_no TEXT UNIQUE NOT NULL, customer_id INTEGER NOT NULL,
    release_date TEXT, expected_date TEXT, payment_terms TEXT, contact_person TEXT, contact_phone TEXT, contact_email TEXT, order_doc TEXT,
    status TEXT NOT NULL DEFAULT 'new',          -- new, processed, confirmed, delivered
    color TEXT NOT NULL DEFAULT 'red',           -- green complete, orange partial, red untouched or nothing supplied
    reason TEXT, processed_at TEXT,
    invoice_no TEXT, invoice_date TEXT, due_date TEXT, delivery_note_no TEXT, efd_no TEXT, efd_doc TEXT, extra_doc TEXT,
    confirmed_by TEXT, ceo_goahead INTEGER NOT NULL DEFAULT 0, planned_delivery TEXT, delivered_at TEXT,
    paid INTEGER NOT NULL DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, product_id INTEGER, product_name TEXT NOT NULL,
    qty INTEGER NOT NULL, unit_price INTEGER NOT NULL, approved_qty INTEGER NOT NULL DEFAULT 0, unit_cost INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS year_comments (id INTEGER PRIMARY KEY AUTOINCREMENT, year INTEGER NOT NULL, text TEXT NOT NULL,
    author TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS categories (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, slug TEXT UNIQUE NOT NULL,
    parent_id INTEGER, description TEXT, sort INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS product_images (id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL, filename TEXT NOT NULL);
"""


# ---------- database ----------
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_FILE)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(DB_FILE)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    # add the new columns to a database made by an older version of the app
    for table, column, ddl in [
        ("products", "unit", "TEXT NOT NULL DEFAULT 'PCS'"), ("products", "photo", "TEXT"), ("products", "category_id", "INTEGER"), ("products", "limit_qty", "INTEGER NOT NULL DEFAULT 0"), ("orders", "contact_person", "TEXT"), ("orders", "delivery_place", "TEXT"), ("orders", "invoice_doc", "TEXT"),
        ("orders", "delivery_note_doc", "TEXT"), ("order_items", "reason", "TEXT"), ("order_items", "extra_qty", "INTEGER NOT NULL DEFAULT 0"), ("orders", "parent_id", "INTEGER"),
        ("orders", "invoice_revision", "INTEGER NOT NULL DEFAULT 0"), ("orders", "invoice_revised_at", "TEXT"), ("orders", "invoice_doc_rev", "INTEGER NOT NULL DEFAULT 0"),
        ("quotes", "email", "TEXT"), ("quotes", "quote_no", "TEXT"),
        ("quotes", "status", "TEXT NOT NULL DEFAULT 'pending'"), ("quotes", "approved_by", "TEXT"),
        ("quotes", "approved_at", "TEXT"), ("quotes", "emailed_at", "TEXT"), ("quotes", "email_error", "TEXT"),
        ("quote_items", "unit", "TEXT NOT NULL DEFAULT 'PCS'"), ("quote_items", "unit_price", "INTEGER NOT NULL DEFAULT 0"),
    ]:
        if column not in [r[1] for r in db.execute(f"PRAGMA table_info({table})")]:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    # Convert legacy combined EFD-INV-...-DN-... references to standalone EFD-0001 references.
    legacy_efd = db.execute("SELECT id FROM orders WHERE efd_no LIKE 'EFD-INV-%' ORDER BY id").fetchall()
    for (legacy_id,) in legacy_efd:
        db.execute("UPDATE orders SET efd_no = ? WHERE id = ?", (next_number(db, "efd_no", "EFD-"), legacy_id))
    # quotes sent before this version are treated as already handled
    db.execute("UPDATE quotes SET status = 'old' WHERE quote_no IS NULL AND status = 'pending'")
    if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        for username, password, role in DEFAULT_USERS:
            db.execute("INSERT INTO users (username, password_hash, role) VALUES (?,?,?)",
                       (username, generate_password_hash(password), role))
    if db.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
        db.executemany("INSERT INTO products (name, description, buying_price, selling_price, qty) VALUES (?,?,?,?,?)",
                       [("Product A", "Short description of product A", 2000000, 2500000, 1200),
                        ("Product B", "Short description of product B", 3200000, 4000000, 640),
                        ("Product C", "Short description of product C", 1100000, 1500000, 310)])
    # orders processed by an older version get their invoice and delivery note numbers now
    for (oid,) in db.execute("SELECT id FROM orders WHERE status IN ('processed', 'confirmed', 'delivered') AND (invoice_no IS NULL OR delivery_note_no IS NULL)").fetchall():
        issue_documents(db, oid)
    seed_categories(db)
    db.commit()
    db.close()


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def add_category(db, name, description, parent_id):
    base = slugify(name) or "category"
    slug, n = base, 2
    while slug == "other" or db.execute("SELECT 1 FROM categories WHERE slug = ?", (slug,)).fetchone():   # 'other' is kept for uncategorised products
        slug, n = f"{base}-{n}", n + 1
    cur = db.execute("INSERT INTO categories (name, slug, parent_id, description, sort) VALUES (?,?,?,?, (SELECT COALESCE(MAX(sort), 0) + 1 FROM categories))",
                     (name, slug, parent_id, description))
    return cur.lastrowid


def seed_categories(db):
    if db.execute("SELECT COUNT(*) FROM categories").fetchone()[0]:
        return
    for name, blurb, subs in SEED_CATEGORIES:
        top_id = add_category(db, name, blurb, None)
        for s in subs:
            add_category(db, s, "", top_id)


# ---------- small helpers ----------
def to_cents(text):
    try:
        value = Decimal(text)
    except (InvalidOperation, TypeError):
        raise ValueError("Prices must be numbers.")
    if value < 0:
        raise ValueError("Prices cannot be negative.")
    return int((value * 100).quantize(Decimal("1")))


def money(cents):
    return "" if cents is None else f"{cents / 100:,.2f}"


app.jinja_env.filters["money"] = money


def tzs(cents):
    # shillings for quotations: no decimals unless the amount really has cents
    return f"{cents // 100:,}" if cents % 100 == 0 else f"{cents / 100:,.2f}"


app.jinja_env.filters["tzs"] = tzs

_ONES = ["", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE", "TEN", "ELEVEN", "TWELVE",
         "THIRTEEN", "FOURTEEN", "FIFTEEN", "SIXTEEN", "SEVENTEEN", "EIGHTEEN", "NINETEEN"]
_TENS = ["", "", "TWENTY", "THIRTY", "FORTY", "FIFTY", "SIXTY", "SEVENTY", "EIGHTY", "NINETY"]


def _words_below_1000(n):
    out = []
    if n >= 100:
        out.append(_ONES[n // 100] + " HUNDRED")
        n %= 100
        if n:
            out.append("AND")
    if n >= 20:
        out.append(_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))
    elif n:
        out.append(_ONES[n])
    return " ".join(out)


def amount_in_words(cents):
    n = cents // 100
    if n == 0:
        return "ZERO SHILLINGS ONLY."
    parts = []
    for size, name in ((10**9, "BILLION"), (10**6, "MILLION"), (10**3, "THOUSAND")):
        if n >= size:
            parts.append(_words_below_1000(n // size) + " " + name)
            n %= size
    if n:
        parts.append(("AND " if parts and n < 100 else "") + _words_below_1000(n))
    return " ".join(parts) + " SHILLINGS ONLY."


def whole(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        raise ValueError("Quantities must be whole numbers.")


def day(text):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        raise ValueError("Please enter valid dates.")


def calc_totals(items, approved=False):
    # sum, 18% VAT (rounded half up) and total, using ordered or approved quantities
    subtotal = sum((i["approved_qty"] if approved else i["qty"]) * i["unit_price"] for i in items)
    vat = (subtotal * VAT_PERCENT + 50) // 100
    return {"subtotal": subtotal, "vat": vat, "total": subtotal + vat}


def save_upload(field, order_no, tag):
    f = request.files.get(field)
    if not f or not f.filename:
        return None
    ext = f.filename.rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED_FILES:
        raise ValueError("Allowed files: PDF, images, Word and Excel.")
    UPLOADS.mkdir(exist_ok=True)
    name = f"{secure_filename(order_no)}_{tag}_{secrets.token_hex(3)}.{ext}"
    f.save(UPLOADS / name)
    return name


def save_image(file, label):
    # saves one product photo (PNG, JPG or WEBP only) and returns the saved file name
    ext = file.filename.rsplit(".", 1)[-1].lower()
    if ext not in IMAGE_FILES:
        raise ValueError("Photos must be PNG, JPG or WEBP files.")
    UPLOADS.mkdir(exist_ok=True)
    name = f"{secure_filename(label) or 'product'}_photo_{secrets.token_hex(4)}.{ext}"
    file.save(UPLOADS / name)
    return name


def read_category(db, text):
    # '' means no category; otherwise the number of an existing category
    if not text:
        return None
    cid = whole(text)
    if not db.execute("SELECT 1 FROM categories WHERE id = ?", (cid,)).fetchone():
        raise ValueError("Choose a valid category.")
    return cid


def category_options(db):
    # flat list for the category drop-down: main categories, each followed by its subcategories
    cats = db.execute("SELECT * FROM categories ORDER BY sort, id").fetchall()
    out = []
    for t in (c for c in cats if c["parent_id"] is None):
        out.append({"id": t["id"], "label": t["name"]})
        out += [{"id": s["id"], "label": f"{t['name']} > {s['name']}"} for s in cats if s["parent_id"] == t["id"]]
    return out


DOC_FIELDS = ("invoice_doc", "efd_doc", "delivery_note_doc", "extra_doc")     # all order document fields
CONFIRM_DOC_FIELDS = ("invoice_doc", "efd_doc", "extra_doc")                       # admin confirmation attachments only


def item_color(approved, qty, status):
    # green: approved in full, orange: approved in part, red: nothing approved (or the stock manager has not looked at it yet)
    if status == "new" or approved <= 0:
        return "red"
    return "green" if approved >= qty else "orange"


def with_colors(rows, status):
    return [dict(i, color=item_color(i["approved_qty"] + (i["extra_qty"] or 0), i["qty"], status)) for i in rows]


def next_number(db, column, prefix):
    # the next free number such as INV-0007 (column and prefix are fixed words from this file)
    row = db.execute(f"SELECT MAX(CAST(SUBSTR({column}, ?) AS INTEGER)) FROM orders WHERE {column} IS NOT NULL", (len(prefix) + 1,)).fetchone()
    return f"{prefix}{(row[0] or 0) + 1:04d}"


def issue_documents(db, order_id):
    # Prepares the invoice and the delivery note automatically once an order has approved goods. Returns the invoice number.
    o = db.execute("SELECT o.*, c.credit_days FROM orders o JOIN customers c ON c.id = o.customer_id WHERE o.id = ?", (order_id,)).fetchone()
    approved = db.execute("SELECT COALESCE(SUM(approved_qty), 0) FROM order_items WHERE order_id = ?", (order_id,)).fetchone()[0]
    if o is None or not approved:
        return None
    base = date.fromisoformat(o["processed_at"][:10]) if o["processed_at"] else date.today()
    if not o["invoice_no"]:
        db.execute("UPDATE orders SET invoice_no = ?, invoice_date = ?, due_date = ? WHERE id = ?",
                   (next_number(db, "invoice_no", "INV-"), base.isoformat(), (base + timedelta(days=o["credit_days"])).isoformat(), order_id))
    if not o["delivery_note_no"]:
        db.execute("UPDATE orders SET delivery_note_no = ? WHERE id = ?", (next_number(db, "delivery_note_no", "DN-"), order_id))
    # EFD is its own sequential NICL tracking reference, independent of invoice and DN numbers.
    current = db.execute("SELECT invoice_no, delivery_note_no, efd_no FROM orders WHERE id = ?", (order_id,)).fetchone()
    if current["invoice_no"] and current["delivery_note_no"] and not current["efd_no"]:
        reference = next_number(db, "efd_no", "EFD-")
        db.execute("UPDATE orders SET efd_no = ? WHERE id = ?", (reference, order_id))
    return db.execute("SELECT invoice_no FROM orders WHERE id = ?", (order_id,)).fetchone()[0]


def store_documents(db, order, fields):
    # Saves the files chosen in the form for the given fields, replacing older ones. Returns (how many, old file names to delete after commit).
    saved = {}
    try:
        for field in fields:
            name = save_upload(field, order["order_no"], field[:-4])
            if name:
                saved[field] = name
    except ValueError:
        for fn in saved.values():
            (UPLOADS / fn).unlink(missing_ok=True)
        raise
    old = [order[field] for field in saved if order[field]]
    for field, name in saved.items():
        db.execute(f"UPDATE orders SET {field} = ? WHERE id = ?", (name, order["id"]))
    if "invoice_doc" in saved:
        db.execute("UPDATE orders SET invoice_doc_rev = invoice_revision WHERE id = ?", (order["id"],))
    return len(saved), old


def delete_files(names):
    for fn in names:
        (UPLOADS / fn).unlink(missing_ok=True)


def refresh_status(db, order_id):
    # Works out again whether the whole order is green, orange or red, and the reasons that are still open
    items = db.execute("SELECT * FROM order_items WHERE order_id = ?", (order_id,)).fetchall()
    supplied = {i["id"]: i["approved_qty"] + (i["extra_qty"] or 0) for i in items}
    if all(supplied[i["id"]] >= i["qty"] for i in items):
        color = "green"
    elif any(supplied.values()):
        color = "orange"
    else:
        color = "red"
    reason = "; ".join(f"{i['product_name']}: {i['reason']}" for i in items if i["reason"] and supplied[i["id"]] < i["qty"])
    db.execute("UPDATE orders SET color = ?, reason = ? WHERE id = ?", (color, reason, order_id))
    return color


def revise_invoice(db, order_id):
    # The invoice is worked out from the approved goods, so it changes by itself. This records the revision and
    # clears 'paid' because the amount to pay is no longer the one that was paid. Returns True if it was paid.
    o = db.execute("SELECT paid FROM orders WHERE id = ?", (order_id,)).fetchone()
    db.execute("UPDATE orders SET invoice_revision = invoice_revision + 1, invoice_revised_at = ?, paid = 0 WHERE id = ?",
               (datetime.now().strftime("%Y-%m-%d %H:%M"), order_id))
    return bool(o["paid"])


def add_supply(db, order_id, item, add, unit_cost_now):
    # adds goods to an item of an order that is not delivered yet; the unit cost becomes the average of old and new goods
    total = item["approved_qty"] + add
    new_cost = (item["unit_cost"] * item["approved_qty"] + unit_cost_now * add + total // 2) // total
    db.execute("UPDATE order_items SET approved_qty = ?, unit_cost = ? WHERE id = ?", (total, new_cost, item["id"]))


def get_order(order_id):
    db = get_db()
    order = db.execute("""SELECT o.*, c.name AS customer, COALESCE(o.contact_person,c.contact_person) AS contact_person, c.contact_phone AS cust_phone,
                          c.contact_email AS cust_email, c.earned_by, c.credit_days, c.location, c.address, po.order_no AS parent_no
                          FROM orders o JOIN customers c ON c.id = o.customer_id LEFT JOIN orders po ON po.id = o.parent_id WHERE o.id = ?""", (order_id,)).fetchone()
    if order is None:
        abort(404)
    items = db.execute("SELECT i.*, p.photo, p.unit FROM order_items i LEFT JOIN products p ON p.id=i.product_id WHERE i.order_id = ? ORDER BY i.id", (order_id,)).fetchall()
    return order, with_colors(items, order["status"])


def order_rows(where="1=1", params=(), order_by="o.id DESC"):
    # orders with customer details, items and totals (where/order_by are fixed strings from this file)
    db = get_db()
    rows = db.execute(f"""SELECT o.*, c.name AS customer, COALESCE(o.contact_person,c.contact_person) AS contact_person, c.contact_phone AS cust_phone,
                          c.contact_email AS cust_email, c.earned_by, po.order_no AS parent_no FROM orders o
                          JOIN customers c ON c.id = o.customer_id LEFT JOIN orders po ON po.id = o.parent_id WHERE {where} ORDER BY {order_by}""", params).fetchall()
    result = []
    for o in rows:
        items = with_colors(db.execute("SELECT i.*, p.photo FROM order_items i LEFT JOIN products p ON p.id = i.product_id WHERE i.order_id = ? ORDER BY i.id", (o["id"],)).fetchall(), o["status"])
        d = dict(o)
        d["lines"] = items
        d["t"] = calc_totals(items, o["status"] != "new")
        d["ordered_text"] = ", ".join(f"{i['product_name']} x {i['qty']}" for i in items)
        d["goods"] = ", ".join(f"{i['product_name']} x {i['approved_qty']}" for i in items if i["approved_qty"]) or "-"
        result.append(d)
    return result


# ---------- security ----------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def check_csrf():
    if request.method == "POST":
        token = session.get("csrf")
        if not token or request.form.get("csrf") != token:   # a missing token is rejected too
            abort(400)


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if "user" not in session:
                return redirect(url_for("login", next=request.path))
            # the CEO may open and use every page; every other role only the pages listed for it
            if session.get("role") != "ceo" and session.get("role") not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapper
    return decorator


ALL_STAFF = ("admin", "ceo", "stock_manager", "delivery")


# ---------- public pages and login ----------
def catalog_data():
    # Loads categories and products once, with photo links and counts, for every public product page
    db = get_db()
    cats = db.execute("SELECT * FROM categories ORDER BY sort, id").fetchall()
    cat_by_id = {c["id"]: c for c in cats}
    extra = defaultdict(list)
    for r in db.execute("SELECT product_id, filename FROM product_images ORDER BY id"):
        extra[r["product_id"]].append(r["filename"])
    products = []
    for p in db.execute("SELECT * FROM products ORDER BY name COLLATE NOCASE"):
        files = ([p["photo"]] if p["photo"] else []) + extra[p["id"]]
        cat = cat_by_id.get(p["category_id"])
        products.append({"id": p["id"], "name": p["name"], "description": p["description"] or "", "unit": p["unit"],
                         "category_id": p["category_id"], "label": cat["name"] if cat else "Other products",
                         "images": [url_for("product_image", name=f) for f in files]})
    by_cat = defaultdict(list)
    for p in products:
        by_cat[p["category_id"]].append(p)
    tops = []
    for t in (c for c in cats if c["parent_id"] is None):
        subs = [{"id": s["id"], "name": s["name"], "slug": s["slug"], "count": len(by_cat[s["id"]])}
                for s in cats if s["parent_id"] == t["id"]]
        tops.append({"id": t["id"], "name": t["name"], "slug": t["slug"], "description": t["description"] or "", "subs": subs,
                     "count": len(by_cat[t["id"]]) + sum(s["count"] for s in subs)})
    return {"tops": tops, "products": products, "by_cat": by_cat, "total": len(products), "other": by_cat[None]}


def top_groups(t, by_cat):
    # the groups shown under one main category: products placed directly in it, then one group per subcategory
    groups = []
    if by_cat[t["id"]]:
        groups.append({"title": t["name"], "products": by_cat[t["id"]]})
    groups += [{"title": s["name"], "products": by_cat[s["id"]]} for s in t["subs"] if by_cat[s["id"]]]
    return groups


@app.route("/")
def home():
    # Staff who are already signed in should land in their role workspace,
    # not the public-facing company website.
    if session.get("user"):
        return redirect(url_for("dashboard"))
    data = catalog_data()
    featured = sorted(data["products"], key=lambda p: not p["images"])[:6]      # products that have photos come first
    message = " ".join(get_flashed_messages(category_filter=["quote"]))
    return render_template("index.html", products=data["products"], featured=featured, tops=data["tops"], total=data["total"],
                           preselect=request.args.get("product", ""), message=message)


@app.route("/products")
@app.route("/products/category/<slug>")
def products(slug=None):
    data = catalog_data()
    tops, by_cat = data["tops"], data["by_cat"]
    q = request.args.get("q", "").strip()
    other_view = slug == "other"
    active_top = next((t for t in tops if t["slug"] == slug), None)
    if slug and not active_top and not other_view:
        abort(404)
    active_sub = None
    sections = []
    if q:                                                                       # search across every product
        needle = q.lower()
        found = [p for p in data["products"] if needle in p["name"].lower() or needle in p["description"].lower() or needle in p["label"].lower()]
        active_top, other_view, shown = None, False, len(found)
        if found:
            sections = [{"heading": None, "blurb": "", "groups": [{"title": f"Results for \u201c{q}\u201d", "products": found}]}]
    elif other_view:
        shown = len(data["other"])
        sections = [{"heading": None, "blurb": "", "groups": [{"title": "Other products", "products": data["other"]}]}]
    elif active_top:
        active_sub = next((s for s in active_top["subs"] if s["slug"] == request.args.get("type")), None)
        if active_sub:
            shown = active_sub["count"]
            groups = [{"title": active_sub["name"], "products": by_cat[active_sub["id"]]}] if shown else []
        else:
            shown, groups = active_top["count"], top_groups(active_top, by_cat)
        sections = [{"heading": None, "blurb": "", "groups": groups}] if groups else []
    else:                                                                       # all products, grouped like the category tree
        shown = data["total"]
        for t in tops:
            if t["count"]:
                sections.append({"heading": t["name"] if t["subs"] else None, "blurb": t["description"] if t["subs"] else "",
                                 "groups": top_groups(t, by_cat)})
        if data["other"]:
            sections.append({"heading": None, "blurb": "", "groups": [{"title": "Other products", "products": data["other"]}]})
    return render_template("products.html", tops=tops, total=data["total"], other_count=len(data["other"]), q=q, sections=sections,
                           active_top=active_top, active_sub=active_sub, other_view=other_view, shown=shown)


@app.route("/products/<int:pid>")
def product_detail(pid):
    data = catalog_data()
    p = next((x for x in data["products"] if x["id"] == pid), None)
    if p is None:
        abort(404)
    crumbs = []
    for t in data["tops"]:
        if p["category_id"] == t["id"]:
            crumbs = [(t["name"], url_for("products", slug=t["slug"]))]
        for s in t["subs"]:
            if p["category_id"] == s["id"]:
                crumbs = [(t["name"], url_for("products", slug=t["slug"])), (s["name"], url_for("products", slug=t["slug"], type=s["slug"]))]
    related = [x for x in data["by_cat"][p["category_id"]] if x["id"] != pid][:3]
    return render_template("product_detail.html", p=p, crumbs=crumbs, related=related)


@app.route("/product-image/<path:name>")
def product_image(name):
    # public: only files that really are product photos can be opened here (never order documents)
    db = get_db()
    is_photo = db.execute("SELECT 1 FROM products WHERE photo = ? UNION SELECT 1 FROM product_images WHERE filename = ?", (name, name)).fetchone()
    if not is_photo or name.rsplit(".", 1)[-1].lower() not in IMAGE_FILES:
        abort(404)
    return send_from_directory(UPLOADS, name)


@app.route("/quote", methods=["POST"])
def quote():
    f = request.form
    db = get_db()
    email = f.get("email", "").strip()
    if "@" not in email or "." not in email.split("@")[-1]:
        flash("Please enter a valid email address so we can send your quotation.", "quote")
        return redirect(url_for("home") + "#quote")
    prices = {r["name"]: r for r in db.execute("SELECT name, selling_price, unit FROM products")}
    items = []
    for product, qty in zip(f.getlist("product"), f.getlist("qty")):
        try:
            qty = int(qty)
        except ValueError:
            continue
        if product in prices and qty > 0:
            items.append((product, qty, prices[product]["unit"], prices[product]["selling_price"]))
    if not items:
        flash("Please add at least one product with a quantity.", "quote")
        return redirect(url_for("home") + "#quote")
    # the old product/qty columns keep a summary so existing records and reports still work
    summary = ", ".join(f"{p} x {q}" for p, q, _, _ in items)
    today = date.today()
    cur = db.execute("""INSERT INTO quotes (name, contact, email, product, qty, place, notes, status)
                        VALUES (?,?,?,?,?,?,?, 'pending')""",
                     (f["name"].strip(), f["contact"].strip(), email, summary, sum(i[1] for i in items),
                      f["place"].strip(), f.get("notes", "").strip()))
    qid = cur.lastrowid
    # the quotation is written automatically: prices come from the product list
    db.execute("UPDATE quotes SET quote_no = ? WHERE id = ?", (f"NICL/{today.year}/{today.month:02d}/{qid:03d}", qid))
    db.executemany("INSERT INTO quote_items (quote_id, product, qty, unit, unit_price) VALUES (?,?,?,?,?)",
                   [(qid, p, q, u, price) for p, q, u, price in items])
    db.commit()
    flash(f"Thank you, {f['name'].strip()}. Your quote request has been received. "
          f"Your quotation will be sent to {email} once it has been approved.", "quote")
    return redirect(url_for("home") + "#quote")


# ---------- quotations: written automatically, approved by the CEO, then emailed ----------
def get_quote(qid):
    db = get_db()
    q = db.execute("SELECT * FROM quotes WHERE id = ? AND quote_no IS NOT NULL", (qid,)).fetchone()
    if q is None:
        abort(404)
    items = db.execute("SELECT * FROM quote_items WHERE quote_id = ? ORDER BY id", (qid,)).fetchall()
    t = calc_totals(items)
    quote_day = (q["created_at"] or "")[:10]
    try:
        shown_date = date.fromisoformat(quote_day).strftime("%B %d, %Y")
    except ValueError:
        shown_date = quote_day
    return q, items, t, shown_date


def quote_context(q, items, t, shown_date):
    return {"q": q, "items": items, "t": t, "words": amount_in_words(t["total"]), "shown_date": shown_date,
            "company": COMPANY, "vat": VAT_PERCENT, "terms": [x.format(place=q["place"]) for x in QUOTE_TERMS]}


@app.route("/quotes")
@role_required("admin", "ceo")
def quotes():
    db = get_db()
    search = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    date_from, date_to = request.args.get("date_from", "").strip(), request.args.get("date_to", "").strip()
    clauses, params = ["q.quote_no IS NOT NULL"], []
    if search:
        like = f"%{search}%"
        clauses.append("(q.quote_no LIKE ? OR q.name LIKE ? OR q.contact LIKE ? OR q.product LIKE ? OR q.email LIKE ?)")
        params.extend([like] * 5)
    if status in ("pending", "approved", "old"):
        clauses.append("q.status = ?"); params.append(status)
    if date_from:
        clauses.append("date(q.created_at) >= date(?)"); params.append(date_from)
    if date_to:
        clauses.append("date(q.created_at) <= date(?)"); params.append(date_to)
    rows = db.execute(f"""SELECT q.*, (SELECT COALESCE(SUM(qty * unit_price), 0) FROM quote_items WHERE quote_id = q.id) AS subtotal
                          FROM quotes q WHERE {' AND '.join(clauses)} ORDER BY q.id DESC""", params).fetchall()
    quotes = [dict(r, total=r["subtotal"] + (r["subtotal"] * VAT_PERCENT + 50) // 100) for r in rows]
    return render_template("quotes.html", quotes=quotes, q=search, status=status, date_from=date_from, date_to=date_to)


@app.route("/quotes/<int:qid>")
@role_required("admin", "ceo")
def quote_detail(qid):
    q, items, t, shown_date = get_quote(qid)
    return render_template("quote_detail.html", **quote_context(q, items, t, shown_date))


@app.route("/quotes/<int:qid>/save-prices", methods=["POST"])
@role_required("admin")
def quote_save_prices(qid):
    db = get_db()
    q, items, _, _ = get_quote(qid)
    if q["status"] != "pending":
        abort(400)
    try:
        new_prices = [(to_cents(request.form.get(f"price_{i['id']}", "")), i["id"]) for i in items]
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("quote_detail", qid=qid))
    db.executemany("UPDATE quote_items SET unit_price = ? WHERE id = ?", new_prices)
    db.commit()
    flash("Quotation prices saved. The CEO can now review and confirm the quotation.", "ok")
    return redirect(url_for("quote_detail", qid=qid))


@app.route("/quotes/<int:qid>/approve", methods=["POST"])
@role_required("ceo")
def quote_approve(qid):
    db = get_db()
    q, *_ = get_quote(qid)
    if q["status"] != "pending":
        flash("This quotation was already confirmed.", "error")
        return redirect(url_for("quote_detail", qid=qid))
    db.execute("UPDATE quotes SET status = 'approved', approved_by = ?, approved_at = ? WHERE id = ?",
               (session["user"], datetime.now().strftime("%Y-%m-%d %H:%M"), qid))
    db.commit()
    flash("Quotation confirmed by the CEO. Admin can now print it and send it manually to the customer.", "ok")
    return redirect(url_for("quote_detail", qid=qid))


@app.route("/quotes/<int:qid>/email-draft")
@role_required("admin")
def quote_email_draft(qid):
    q, *_ = get_quote(qid)
    if q["status"] != "approved":
        abort(400)
    subject = f"Quotation {q['quote_no']} - Nkonya Investment Co Ltd"
    body = (f"Dear {q['name']},\n\nPlease find attached our quotation {q['quote_no']}.\n\n"
            "Thank you for considering Nkonya Investment Co Ltd.\n\nKind regards,\n"
            "Nkonya Investment Co Ltd")
    return redirect("mailto:" + q["email"] + "?" + urlencode({"subject": subject, "body": body}))


@app.route("/quotes/<int:qid>/mark-emailed", methods=["POST"])
@role_required("admin")
def quote_mark_emailed(qid):
    db = get_db()
    q, *_ = get_quote(qid)
    if q["status"] != "approved":
        abort(400)
    db.execute("UPDATE quotes SET emailed_at = ?, email_error = NULL WHERE id = ?",
               (datetime.now().strftime("%Y-%m-%d %H:%M"), qid))
    db.commit()
    flash("Quotation marked as emailed. Make sure you actually sent it from your email application.", "ok")
    return redirect(url_for("quote_detail", qid=qid))


@app.route("/dashboard")
@role_required(*ALL_STAFF)
def dashboard():
    role = session.get("role")
    # Each role sees only the work areas intended for that role.
    role_links = {
        "admin": [
            ("Customers", "Manage customer records and contacts.", "customers"),
            ("Orders", "View and manage customer orders.", "orders"),
            ("Quotations", "Review requests and adjust quotation prices.", "quotes"),
            ("Stock", "Manage products, quantities and stock levels.", "stock"),
            ("Stock analysis", "Review best-selling products and stock movement.", "stock_analysis"),
            ("Stock orders", "View orders awaiting stock processing.", "stock_orders"),
            ("Processing", "Review processed orders and supporting documents.", "processing"),
            ("Delivery", "Coordinate delivery schedules and delivery documents.", "delivery"),
            ("Sales documents", "View invoices, EFD references and sales records.", "sales"),
            ("Graphs", "View business performance charts.", "graphs"),
        ],
        "ceo": [
            ("Customers", "Manage customer records and contacts.", "customers"),
            ("Orders", "Oversee customer orders.", "orders"),
            ("Quotations", "Approve and send quotations.", "quotes"),
            ("Stock", "Oversee products and stock levels.", "stock"),
            ("Stock analysis", "Review product rankings and stock movement.", "stock_analysis"),
            ("Stock orders", "Review orders awaiting stock processing.", "stock_orders"),
            ("Processing", "Oversee order processing and documents.", "processing"),
            ("Delivery", "Oversee delivery schedules and completion.", "delivery"),
            ("Sales documents", "Review invoices and sales records.", "sales"),
            ("Graphs", "Review business performance charts.", "graphs"),
        ],
        "stock_manager": [
            ("Stock", "Manage stock quantities and product levels.", "stock"),
            ("Stock analysis", "Review product rankings and stock movement.", "stock_analysis"),
            ("Orders to process", "Open orders requiring stock processing.", "stock_orders"),
            ("Processing", "Review processing tasks.", "processing"),
        ],
        "delivery": [
            ("Delivery", "View assigned deliveries and upload signed delivery notes.", "delivery"),
        ],
    }
    if role not in role_links:
        abort(403)
    return render_template("dashboard.html", role=role, links=role_links[role])


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        user = get_db().execute("SELECT * FROM users WHERE username = ?", (request.form["username"].strip().lower(),)).fetchone()
        if user and check_password_hash(user["password_hash"], request.form["password"]):
            session.clear()
            session["user"], session["role"] = user["username"], user["role"]
            nxt = request.args.get("next", "")
            if not nxt.startswith("/") or nxt.startswith("//") or nxt == url_for("home"):
                nxt = url_for("dashboard")
            return redirect(nxt)
        error = "Wrong username or password."
    return render_template("login.html", error=error)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/files/<path:name>")
@role_required(*ALL_STAFF)
def files(name):
    return send_from_directory(UPLOADS, name)


# ---------- A. customers ----------
@app.route("/customers", methods=["GET", "POST"])
@role_required("admin", "ceo")
def customers():
    db = get_db()
    if request.method == "POST":
        if session["role"] not in ("admin", "ceo"):
            abort(403)
        f = request.form
        try:
            days = whole(f.get("credit_days", "30"))
            db.execute("""INSERT INTO customers (name, location, address, contact_person, contact_phone, contact_email, earned_by, credit_days)
                          VALUES (?,?,?,?,?,?,?,?)""",
                       (f["name"].strip(), f["location"].strip(), f.get("address", "").strip(), f["contact_person"].strip(),
                        f["contact_phone"].strip(), f.get("contact_email", "").strip(), f["earned_by"].strip(), days))
            db.commit()
            flash("Customer saved.", "ok")
        except ValueError as e:
            flash(str(e), "error")
        return redirect(url_for("customers"))
    q = request.args.get("q", "").strip().lower()
    everyone = [dict(r, sn=k) for k, r in enumerate(db.execute("SELECT * FROM customers ORDER BY id"), 1)]   # S/N follows the order of registration
    shown = [c for c in everyone if not q or q in " ".join(str(c[k] or "") for k in ("name", "location", "address", "contact_person", "contact_phone", "contact_email", "earned_by")).lower()]
    return render_template("customers.html", customers=shown, q=q, total=len(everyone))


@app.route("/customers/<int:cid>/edit", methods=["GET", "POST"])
@role_required("admin", "ceo")
def customer_edit(cid):
    db = get_db()
    customer = db.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone()
    if customer is None:
        abort(404)
    if request.method == "POST":
        f = request.form
        try:
            days = whole(f.get("credit_days", "30"))
            if not 0 <= days <= 365:
                raise ValueError("Credit days must be between 0 and 365.")
            required = [f.get(k, "").strip() for k in ("name", "location", "contact_person", "contact_phone", "earned_by")]
            if not all(required):
                raise ValueError("Name, location, contact person, phone and earned-by are required.")
            db.execute("""UPDATE customers SET name=?, location=?, address=?, contact_person=?, contact_phone=?,
                          contact_email=?, earned_by=?, credit_days=? WHERE id=?""",
                       (required[0], required[1], f.get("address", "").strip(), required[2], required[3],
                        f.get("contact_email", "").strip(), required[4], days, cid))
            db.commit()
            flash("Customer details updated.", "ok")
            return redirect(url_for("customers"))
        except ValueError as e:
            flash(str(e), "error")
    return render_template("customer_edit.html", c=customer)


@app.route("/customers/<int:cid>/credit-days", methods=["POST"])
@role_required("admin")
def credit_days(cid):
    try:
        days = whole(request.form["credit_days"])
        if not 0 <= days <= 365:
            raise ValueError("Credit days must be between 0 and 365.")
        db = get_db()
        db.execute("UPDATE customers SET credit_days = ? WHERE id = ?", (days, cid))
        db.commit()
        flash("Payment period updated. It applies to new invoices.", "ok")
    except ValueError as e:
        flash(str(e), "error")
    return redirect(url_for("customers"))


# ---------- B. stock (add products) ----------
@app.route("/stock", methods=["GET", "POST"])
@role_required("stock_manager", "ceo", "admin")
def stock():
    db = get_db()
    if request.method == "POST":
        f = request.form
        photos = []
        try:
            name = f["name"].strip()
            buying, selling, qty = to_cents(f["buying_price"]), to_cents(f["selling_price"]), whole(f["qty"])
            limit_qty = whole(f.get("limit_qty") or "0")
            if qty < 0 or limit_qty < 0:
                raise ValueError("Quantity and stock limit cannot be negative.")
            category_id = read_category(db, f.get("category_id"))
            for x in request.files.getlist("photos"):
                if x and x.filename:
                    photos.append(save_image(x, name))
            cur = db.execute("INSERT INTO products (name, description, buying_price, selling_price, qty, limit_qty, unit, photo, category_id) VALUES (?,?,?,?,?,?,?,?,?)",
                             (name, f.get("description", "").strip(), buying, selling, qty, limit_qty,
                              (f.get("unit", "").strip().upper() or "PCS")[:10], photos[0] if photos else None, category_id))
            for extra in photos[1:]:
                db.execute("INSERT INTO product_images (product_id, filename) VALUES (?,?)", (cur.lastrowid, extra))
            db.commit()
            flash("Product added to stock.", "ok")
        except (ValueError, sqlite3.IntegrityError) as e:
            for fn in photos:
                (UPLOADS / fn).unlink(missing_ok=True)                  # do not keep photos of a product that was not saved
            flash(str(e) if isinstance(e, ValueError) else "A product with that name already exists.", "error")
        return redirect(url_for("stock"))
    rows = db.execute("""SELECT p.*, c.name AS category,
                         (SELECT COUNT(*) FROM product_images i WHERE i.product_id = p.id) + (p.photo IS NOT NULL) AS photo_count
                         FROM products p LEFT JOIN categories c ON c.id = p.category_id ORDER BY p.name""").fetchall()
    return render_template("stock.html", products=rows, cat_options=category_options(db))


@app.route("/stock/<int:pid>/edit", methods=["GET", "POST"])
@role_required("stock_manager", "ceo", "admin")
def product_edit(pid):
    db = get_db()
    p = db.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
    if p is None:
        abort(404)

    def gallery():                                                      # [(token, file name)] cover photo first
        items = [("c", p["photo"])] if p["photo"] else []
        return items + [(f"i{r['id']}", r["filename"]) for r in db.execute("SELECT id, filename FROM product_images WHERE product_id = ? ORDER BY id", (pid,))]

    if request.method == "POST":
        f = request.form
        new_files = []
        try:
            name = f["name"].strip()
            if not name:
                raise ValueError("Product name is required.")
            buying, selling = to_cents(f["buying_price"]), to_cents(f["selling_price"])
            added = whole(f.get("add_qty") or "0")
            limit_qty = whole(f.get("limit_qty") or "0")
            set_qty = None
            if session.get("role") in ("admin", "ceo") and f.get("set_qty", "").strip():
                set_qty = whole(f.get("set_qty"))
            if added < 0 or limit_qty < 0 or (set_qty is not None and set_qty < 0):
                raise ValueError("Stock quantity and warning level cannot be negative.")
            category_id = read_category(db, f.get("category_id"))
            for x in request.files.getlist("photos"):
                if x and x.filename:
                    new_files.append(save_image(x, name))
            remove = set(f.getlist("remove"))
            old = gallery()
            final = [fn for tok, fn in old if tok not in remove] + new_files   # the first photo is the cover
            old_name = p["name"]
            new_unit = (f.get("unit", "").strip().upper() or "PCS")[:10]

            # Find quotations that contain this product and have NOT been emailed.
            # Once emailed_at is set, the quotation is a frozen customer-facing record.
            unsent_quote_ids = [r["quote_id"] for r in db.execute("""
                SELECT DISTINCT qi.quote_id
                FROM quote_items qi
                JOIN quotes q ON q.id = qi.quote_id
                WHERE qi.product = ? AND q.emailed_at IS NULL AND q.quote_no IS NOT NULL
            """, (old_name,)).fetchall()]

            if set_qty is None:
                db.execute("""UPDATE products SET name = ?, description = ?, unit = ?, category_id = ?, buying_price = ?, selling_price = ?,
                              limit_qty = ?, qty = qty + ?, photo = ? WHERE id = ?""",
                           (name, f.get("description", "").strip(), new_unit, category_id,
                            buying, selling, limit_qty, added, final[0] if final else None, pid))
            else:
                db.execute("""UPDATE products SET name = ?, description = ?, unit = ?, category_id = ?, buying_price = ?, selling_price = ?,
                              limit_qty = ?, qty = ?, photo = ? WHERE id = ?""",
                           (name, f.get("description", "").strip(), new_unit, category_id,
                            buying, selling, limit_qty, set_qty, final[0] if final else None, pid))

            # Keep every unsent quotation synchronized with the current product catalogue.
            # Sent quotations are intentionally left unchanged as historical records.
            if unsent_quote_ids:
                db.execute("""UPDATE quote_items
                              SET product = ?, unit = ?, unit_price = ?
                              WHERE product = ?
                                AND quote_id IN (SELECT id FROM quotes WHERE emailed_at IS NULL)""",
                           (name, new_unit, selling, old_name))
                for quote_id in unsent_quote_ids:
                    quote_lines = db.execute(
                        "SELECT product, qty FROM quote_items WHERE quote_id = ? ORDER BY id",
                        (quote_id,)
                    ).fetchall()
                    summary = ", ".join(f"{line['product']} x {line['qty']}" for line in quote_lines)
                    db.execute("UPDATE quotes SET product = ? WHERE id = ? AND emailed_at IS NULL",
                               (summary, quote_id))

            db.execute("DELETE FROM product_images WHERE product_id = ?", (pid,))
            for fn in final[1:]:
                db.execute("INSERT INTO product_images (product_id, filename) VALUES (?,?)", (pid, fn))
            db.commit()
            for tok, fn in old:
                if tok in remove:
                    (UPLOADS / fn).unlink(missing_ok=True)
            flash("Product updated.", "ok")
            return redirect(url_for("stock"))
        except (ValueError, sqlite3.IntegrityError) as e:
            for fn in new_files:
                (UPLOADS / fn).unlink(missing_ok=True)
            flash(str(e) if isinstance(e, ValueError) else "A product with that name already exists.", "error")
    return render_template("product_edit.html", p=p, gallery=gallery(), cat_options=category_options(db))


@app.route("/stock/categories", methods=["GET", "POST"])
@role_required("stock_manager", "ceo", "admin")
def stock_categories():
    db = get_db()
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        try:
            if action == "add":
                name = f["name"].strip()
                if not name:
                    raise ValueError("Category name is required.")
                parent = None
                if f.get("parent_id"):
                    parent = whole(f["parent_id"])
                    row = db.execute("SELECT parent_id FROM categories WHERE id = ?", (parent,)).fetchone()
                    if row is None or row["parent_id"] is not None:
                        raise ValueError("A subcategory can only go under a main category.")
                add_category(db, name, f.get("description", "").strip(), parent)
                flash("Category added.", "ok")
            elif action == "save":
                name = f["name"].strip()
                if not name:
                    raise ValueError("Category name is required.")
                db.execute("UPDATE categories SET name = ?, description = ? WHERE id = ?", (name, f.get("description", "").strip(), whole(f["id"])))
                flash("Category saved.", "ok")
            elif action == "delete":
                cid = whole(f["id"])
                if db.execute("SELECT 1 FROM products WHERE category_id = ?", (cid,)).fetchone() or \
                   db.execute("SELECT 1 FROM categories WHERE parent_id = ?", (cid,)).fetchone():
                    raise ValueError("Only an empty category can be deleted. Move its products and subcategories first.")
                db.execute("DELETE FROM categories WHERE id = ?", (cid,))
                flash("Category deleted.", "ok")
            db.commit()
        except ValueError as e:
            flash(str(e), "error")
        return redirect(url_for("stock_categories"))
    cats = db.execute("""SELECT c.*, (SELECT COUNT(*) FROM products p WHERE p.category_id = c.id) AS n_products,
                         (SELECT COUNT(*) FROM categories s WHERE s.parent_id = c.id) AS n_subs FROM categories c ORDER BY c.sort, c.id""").fetchall()
    rows = []
    for t in (c for c in cats if c["parent_id"] is None):
        rows.append({"c": t, "indent": False})
        rows += [{"c": s, "indent": True} for s in cats if s["parent_id"] == t["id"]]
    return render_template("categories.html", rows=rows, tops=[c for c in cats if c["parent_id"] is None])


# ---------- orders (administrator) ----------
@app.route("/orders")
@role_required("admin", "ceo")
def orders():
    return render_template("orders.html", orders=order_rows())


@app.route("/orders/new", methods=["GET", "POST"])
@role_required("admin", "ceo")
def order_new():
    db = get_db()
    customers_ = db.execute("SELECT id, name, location, address, contact_person, contact_phone, contact_email, credit_days FROM customers ORDER BY name").fetchall()
    products_ = db.execute("SELECT * FROM products ORDER BY name").fetchall()
    f = {}
    if request.method == "POST":
        f = request.form
        try:
            order_no = f["order_no"].strip()
            if not order_no:
                raise ValueError("Order number is required.")
            if db.execute("SELECT 1 FROM orders WHERE order_no = ?", (order_no,)).fetchone():
                raise ValueError("That order number already exists.")
            cust = db.execute("SELECT * FROM customers WHERE id = ?", (whole(f["customer_id"]) if f.get("customer_id") else 0,)).fetchone()
            if cust is None:
                raise ValueError("Choose a customer.")
            release, expected = day(f["release_date"]), day(f["expected_date"])
            if expected < release:
                raise ValueError("The delivery date cannot be before the release date.")
            # whatever the administrator left empty is taken from the customer database
            person = f.get("contact_person", "").strip() or cust["contact_person"] or ""
            phone = f.get("contact_phone", "").strip() or cust["contact_phone"] or ""
            email = f.get("contact_email", "").strip() or cust["contact_email"] or ""
            place = f.get("delivery_place", "").strip() or cust["address"] or cust["location"] or ""
            if not phone and not email:
                raise ValueError("Enter the customer's phone, WhatsApp number or email.")
            lines, wanted = [], {}
            product_ids = f.getlist("product_id")
            quantities = f.getlist("qty")
            entered_prices = f.getlist("unit_price")
            for index, (pid_text, qty_text) in enumerate(zip(product_ids, quantities)):
                price_text = entered_prices[index].strip() if index < len(entered_prices) else ""
                if not pid_text and not qty_text.strip() and not price_text:
                    continue
                if not pid_text or not qty_text.strip():
                    raise ValueError("Every product row needs a product and a quantity.")
                qty = whole(qty_text)
                if qty <= 0:
                    raise ValueError("Quantities must be at least 1.")
                pid_ = whole(pid_text)
                product = next((p for p in products_ if p["id"] == pid_), None)
                if product is None:
                    raise ValueError("Choose the products from the list.")
                unit_price = to_cents(price_text) if price_text else product["selling_price"]
                if pid_ in wanted and wanted[pid_]["unit_price"] != unit_price:
                    raise ValueError("If the same product appears more than once, use the same unit price on each row.")
                if pid_ not in wanted:
                    wanted[pid_] = {"product": product, "qty": 0, "unit_price": unit_price}
                wanted[pid_]["qty"] += qty
            for item in wanted.values():
                lines.append((item["product"], item["qty"], item["unit_price"]))
            if not lines:
                raise ValueError("Choose at least one product.")
            doc = save_upload("order_doc", order_no, "order")
            cur = db.execute("""INSERT INTO orders (order_no, customer_id, release_date, expected_date, payment_terms, contact_person,
                                contact_phone, contact_email, delivery_place, order_doc, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                             (order_no, cust["id"], release.isoformat(), expected.isoformat(), f.get("payment_terms", "").strip(), person,
                              phone, email, place, doc, datetime.now().strftime("%Y-%m-%d %H:%M")))
            for p, qty, unit_price in lines:
                db.execute("INSERT INTO order_items (order_id, product_id, product_name, qty, unit_price) VALUES (?,?,?,?,?)",
                           (cur.lastrowid, p["id"], p["name"], qty, unit_price))
            if f.get("save_to_customer"):                    # details that were missing in the customer database are kept for next time
                if email:
                    db.execute("UPDATE customers SET contact_email = ? WHERE id = ? AND COALESCE(contact_email, '') = ''", (email, cust["id"]))
                if place:
                    db.execute("UPDATE customers SET address = ? WHERE id = ? AND COALESCE(address, '') = ''", (place, cust["id"]))
            db.commit()
            flash("Order saved. It now waits for the stock manager.", "ok")
            return redirect(url_for("order_detail", order_id=cur.lastrowid))
        except ValueError as e:
            flash(str(e), "error")
    rows_in = list(zip(f.getlist("product_id"), f.getlist("qty"))) if f else []
    return render_template("order_new.html", customers=customers_, products=products_, f=f, rows_in=rows_in)


@app.route("/orders/<int:order_id>/edit", methods=["GET", "POST"])
@role_required("admin", "ceo")
def order_edit(order_id):
    db = get_db()
    order, existing_items = get_order(order_id)
    # Header/customer details remain editable; product lines are editable only before stock processing.
    customers_ = db.execute("SELECT id, name FROM customers ORDER BY name").fetchall()
    products_ = db.execute("SELECT id, name, selling_price, qty, unit FROM products ORDER BY name").fetchall()
    f = request.form if request.method == "POST" else None
    rows_in = [(str(i["product_id"] or ""), str(i["qty"])) for i in existing_items]
    if request.method == "POST":
        try:
            order_no = f.get("order_no", "").strip()
            if not order_no:
                raise ValueError("Order number is required.")
            duplicate = db.execute("SELECT 1 FROM orders WHERE order_no=? AND id<>?", (order_no, order_id)).fetchone()
            if duplicate:
                raise ValueError("That order number already exists.")
            customer_id = whole(f.get("customer_id") or "0")
            customer = db.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
            if customer is None:
                raise ValueError("Choose a valid customer.")
            release, expected = day(f["release_date"]), day(f["expected_date"])
            if expected < release:
                raise ValueError("The expected delivery date cannot be before the release date.")
            person = f.get("contact_person", "").strip() or customer["contact_person"]
            phone = f.get("contact_phone", "").strip() or customer["contact_phone"]
            email = f.get("contact_email", "").strip() or customer["contact_email"] or ""
            place = f.get("delivery_place", "").strip() or customer["address"] or customer["location"]
            if not phone and not email:
                raise ValueError("Enter the customer's phone, WhatsApp number or email.")
            wanted = {}
            product_rows = {}
            # Prices can be amended by Admin/CEO even after processing; quantities remain protected after processing.
            price_changed = False
            for item in existing_items:
                price_text = f.get(f"price_{item['id']}")
                if price_text is not None:
                    amended_price = to_cents(price_text)
                    price_changed = price_changed or amended_price != item["unit_price"]
                    db.execute("UPDATE order_items SET unit_price = ? WHERE id = ? AND order_id = ?",
                               (amended_price, item["id"], order_id))
            if order["status"] == "new":
                for pid_text, qty_text in zip(f.getlist("product_id"), f.getlist("qty")):
                    if not pid_text and not qty_text.strip():
                        continue
                    if not pid_text or not qty_text.strip():
                        raise ValueError("Every product row needs a product and a quantity.")
                    pid, qty = whole(pid_text), whole(qty_text)
                    if qty <= 0:
                        raise ValueError("Quantities must be at least 1.")
                    wanted[pid] = wanted.get(pid, 0) + qty
                if not wanted:
                    raise ValueError("Choose at least one product.")
                product_rows = {r["id"]: r for r in db.execute(
                    f"SELECT id, name, selling_price FROM products WHERE id IN ({','.join('?' for _ in wanted)})", tuple(wanted))}
                if len(product_rows) != len(wanted):
                    raise ValueError("One or more selected products no longer exist.")
            db.execute("""UPDATE orders SET order_no=?, customer_id=?, release_date=?, expected_date=?, payment_terms=?,
                          contact_person=?, contact_phone=?, contact_email=?, delivery_place=? WHERE id=?""",
                       (order_no, customer_id, release.isoformat(), expected.isoformat(), f.get("payment_terms", "").strip(),
                        person, phone, email, place, order_id))
            if order["status"] == "new":
                db.execute("DELETE FROM order_items WHERE order_id=?", (order_id,))
                for pid, qty in wanted.items():
                    product = product_rows[pid]
                    price_text = f.get(f"price_product_{pid}", "").strip()
                    unit_price = to_cents(price_text) if price_text else product["selling_price"]
                    db.execute("INSERT INTO order_items (order_id, product_id, product_name, qty, unit_price) VALUES (?,?,?,?,?)",
                               (order_id, pid, product["name"], qty, unit_price))
            if price_changed and order["invoice_no"]:
                was_paid = revise_invoice(db, order_id)
            else:
                was_paid = False
            db.commit()
            message = "Order details and prices updated. Product quantities remain protected after stock processing."
            if price_changed and order["invoice_no"]:
                message += " The invoice has been marked as revised; upload the newly stamped invoice."
                if was_paid:
                    message += " Its paid status was reset because the total changed."
            flash(message, "ok")
            return redirect(url_for("order_detail", order_id=order_id))
        except (ValueError, sqlite3.IntegrityError) as e:
            flash(str(e) if isinstance(e, ValueError) else "That order number already exists.", "error")
            rows_in = list(zip(f.getlist("product_id"), f.getlist("qty")))
    return render_template("order_edit.html", order=order, customers=customers_, products=products_, f=f or {}, rows_in=rows_in, existing_items=existing_items)


@app.route("/orders/<int:order_id>")
@role_required(*ALL_STAFF)
def order_detail(order_id):
    order, items = get_order(order_id)
    children = get_db().execute("SELECT id, order_no, invoice_no, status FROM orders WHERE parent_id = ? ORDER BY id", (order_id,)).fetchall()
    totals = calc_totals(items, order["status"] != "new")
    return render_template("order_detail.html", order=order, items=items, children=children, t=totals, words=amount_in_words(totals["total"]))


@app.route("/orders/<int:order_id>/invoice")
@role_required(*ALL_STAFF)
def invoice(order_id):
    order, items = get_order(order_id)
    if not order["invoice_no"]:
        abort(404)
    items = [i for i in items if i["approved_qty"]]
    totals = calc_totals(items, True)
    return render_template("invoice.html", order=order, items=items, t=totals, words=amount_in_words(totals["total"]))


@app.route("/orders/<int:order_id>/delivery-note")
@role_required(*ALL_STAFF)
def delivery_note(order_id):
    order, items = get_order(order_id)
    if not order["delivery_note_no"]:
        abort(404)
    return render_template("delivery_note.html", order=order, items=[i for i in items if i["approved_qty"]])


# ---------- stock manager: process orders ----------
@app.route("/stock/orders")
@role_required("stock_manager", "ceo", "admin")
def stock_orders():
    return render_template("stock_orders.html", orders=order_rows("o.status = 'new'", order_by="o.expected_date"))


@app.route("/stock/process/<int:order_id>", methods=["GET", "POST"])
@role_required("stock_manager")
def stock_process(order_id):
    db = get_db()
    order, items = get_order(order_id)
    if order["status"] != "new":
        flash("This order has already been processed.", "error")
        return redirect(url_for("stock_orders"))
    stock_now = {p["id"]: p for p in db.execute("SELECT * FROM products")}
    if request.method == "POST":
        try:
            approvals = []
            for i in items:                                           # every item is approved on its own
                qty = whole(request.form.get(f"approve_{i['id']}", "0"))
                reason = request.form.get(f"reason_{i['id']}", "").strip()
                p = stock_now.get(i["product_id"])
                available = p["qty"] if p else 0
                if qty < 0 or qty > i["qty"]:
                    raise ValueError(f"{i['product_name']}: approve between 0 and {i['qty']}.")
                if qty > available:
                    raise ValueError(f"{i['product_name']}: only {available} in stock.")
                if qty < i["qty"] and not reason:
                    raise ValueError(f"{i['product_name']}: write why it is not approved in full.")
                approvals.append((i, qty, reason if qty < i["qty"] else "", p))
            # then the whole order: green if every item is approved in full, red if nothing is approved, otherwise orange
            if all(q == i["qty"] for i, q, _, _ in approvals):
                color = "green"
            elif any(q > 0 for _, q, _, _ in approvals):
                color = "orange"
            else:
                color = "red"
            order_reason = "; ".join(f"{i['product_name']}: {r}" for i, _, r, _ in approvals if r)
        except ValueError as e:
            flash(str(e), "error")
        else:
            for i, q, r, p in approvals:
                db.execute("UPDATE order_items SET approved_qty = ?, unit_cost = ?, reason = ? WHERE id = ?", (q, p["buying_price"] if p else 0, r, i["id"]))
                if q:
                    db.execute("UPDATE products SET qty = qty - ? WHERE id = ?", (q, i["product_id"]))   # automatic deduction
            db.execute("UPDATE orders SET status = 'processed', color = ?, reason = ?, processed_at = ? WHERE id = ?",
                       (color, order_reason, datetime.now().strftime("%Y-%m-%d %H:%M"), order_id))
            invoice_no = issue_documents(db, order_id)               # the invoice and delivery note are prepared automatically
            db.commit()
            if invoice_no:
                flash(f"Order processed and stock updated. Invoice {invoice_no} was prepared automatically.", "ok")
            else:
                flash("Order processed. Nothing was approved, so no invoice was prepared.", "ok")
            return redirect(url_for("stock_orders"))
    return render_template("stock_process.html", order=order, items=items, stock=stock_now)


@app.route("/orders/<int:order_id>/complete", methods=["GET", "POST"])
@role_required("stock_manager")
def order_complete(order_id):
    # Supplies the goods that were missing from a partial order, once they are back in stock.
    db = get_db()
    order, items = get_order(order_id)
    if order["status"] == "new":
        flash("Process this order first.", "error")
        return redirect(url_for("stock_orders"))
    for i in items:
        i["supplied"] = i["approved_qty"] + (i["extra_qty"] or 0)
        i["missing"] = i["qty"] - i["supplied"]
    todo = [i for i in items if i["missing"] > 0]
    if not todo:
        flash("This order is already complete.", "ok")
        return redirect(url_for("order_detail", order_id=order_id))
    delivered = order["status"] == "delivered"
    child = db.execute("SELECT * FROM orders WHERE parent_id = ? AND status != 'delivered' ORDER BY id DESC LIMIT 1", (order_id,)).fetchone() if delivered else None
    stock_now = {p["id"]: p for p in db.execute("SELECT * FROM products")}
    if request.method == "POST":
        try:
            plan = []
            for i in todo:
                add = whole(request.form.get(f"supply_{i['id']}", "0"))
                reason = request.form.get(f"reason_{i['id']}", "").strip()
                p = stock_now.get(i["product_id"])
                available = p["qty"] if p else 0
                if add < 0 or add > i["missing"]:
                    raise ValueError(f"{i['product_name']}: supply between 0 and {i['missing']}.")
                if add > available:
                    raise ValueError(f"{i['product_name']}: only {available} in stock.")
                if add < i["missing"] and not reason:
                    raise ValueError(f"{i['product_name']}: write why it is still not complete.")
                plan.append((i, add, reason if add < i["missing"] else "", p))
        except ValueError as e:
            flash(str(e), "error")
        else:
            notes = []
            supplies = [(i, add, p) for i, add, _, p in plan if add]
            for i, add, reason, p in plan:
                db.execute("UPDATE order_items SET reason = ? WHERE id = ?", (reason, i["id"]))
                if add:
                    db.execute("UPDATE products SET qty = qty - ? WHERE id = ?", (add, i["product_id"]))          # automatic deduction
            if supplies and not delivered:
                # not delivered yet: the goods join the same order, so its invoice is altered automatically
                had_invoice = bool(order["invoice_no"])
                for i, add, p in supplies:
                    add_supply(db, order_id, i, add, p["buying_price"] if p else 0)
                if had_invoice:
                    was_paid = revise_invoice(db, order_id)
                    notes.append(f"Invoice {order['invoice_no']} was altered automatically (revision {order['invoice_revision'] + 1})."
                                 + (" It had been marked paid, so it is marked not paid again until the new amount is received." if was_paid else ""))
                else:
                    notes.append(f"Invoice {issue_documents(db, order_id)} was prepared automatically.")
            elif supplies:
                # already delivered: the additional goods get their own (second) invoice and delivery note
                for i, add, p in supplies:
                    db.execute("UPDATE order_items SET extra_qty = extra_qty + ? WHERE id = ?", (add, i["id"]))
                cost_now = {i["id"]: (p["buying_price"] if p else 0) for i, _, p in supplies}
                if child:
                    for i, add, p in supplies:
                        mine = db.execute("SELECT * FROM order_items WHERE order_id = ? AND product_id = ?", (child["id"], i["product_id"])).fetchone()
                        if mine:
                            add_supply(db, child["id"], mine, add, cost_now[i["id"]])
                            db.execute("UPDATE order_items SET qty = qty + ? WHERE id = ?", (add, mine["id"]))
                        else:
                            db.execute("INSERT INTO order_items (order_id, product_id, product_name, qty, unit_price, approved_qty, unit_cost) VALUES (?,?,?,?,?,?,?)",
                                       (child["id"], i["product_id"], i["product_name"], add, i["unit_price"], add, cost_now[i["id"]]))
                    revise_invoice(db, child["id"])
                    notes.append(f"The extra goods were added to {child['order_no']}, which is not delivered yet. Its invoice {child['invoice_no']} was altered automatically.")
                else:
                    n = db.execute("SELECT COUNT(*) FROM orders WHERE parent_id = ?", (order_id,)).fetchone()[0] + 2
                    while db.execute("SELECT 1 FROM orders WHERE order_no = ?", (f"{order['order_no']}/{n}",)).fetchone():
                        n += 1
                    now = datetime.now().strftime("%Y-%m-%d %H:%M")
                    cur = db.execute("""INSERT INTO orders (order_no, customer_id, release_date, expected_date, payment_terms, contact_person, contact_phone,
                                        contact_email, delivery_place, order_doc, status, color, processed_at, parent_id, created_at)
                                        VALUES (?,?,?,?,?,?,?,?,?,?,'processed','green',?,?,?)""",
                                     (f"{order['order_no']}/{n}", order["customer_id"], order["release_date"], order["expected_date"], order["payment_terms"],
                                      order["contact_person"], order["contact_phone"], order["contact_email"], order["delivery_place"], order["order_doc"], now, order_id, now))
                    for i, add, p in supplies:
                        db.execute("INSERT INTO order_items (order_id, product_id, product_name, qty, unit_price, approved_qty, unit_cost) VALUES (?,?,?,?,?,?,?)",
                                   (cur.lastrowid, i["product_id"], i["product_name"], add, i["unit_price"], add, cost_now[i["id"]]))
                    notes.append(f"Because {order['order_no']} was already delivered, the extra goods became order {order['order_no']}/{n} with a second invoice, "
                                 f"{issue_documents(db, cur.lastrowid)}, and its own delivery note.")
            color = refresh_status(db, order_id)
            db.commit()
            flash(" ".join(notes) or "Reasons saved. No goods were added.", "ok")
            if supplies and color == "green":
                flash(f"Order {order['order_no']} is now complete (green).", "ok")
            return redirect(url_for("processing"))
    return render_template("order_complete.html", order=order, items=items, todo=todo, stock=stock_now, delivered=delivered, child=child)


# ---------- C. processing section ----------
@app.route("/processing")
@role_required("admin", "ceo", "stock_manager")
def processing():
    search = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    color = request.args.get("color", "").strip()
    clauses, params = [], []
    if search:
        like = f"%{search}%"
        clauses.append("(o.order_no LIKE ? OR c.name LIKE ? OR o.invoice_no LIKE ? OR o.delivery_note_no LIKE ? OR o.efd_no LIKE ?)")
        params.extend([like] * 5)
    if status in ("new", "processed", "confirmed", "delivered"):
        clauses.append("o.status = ?"); params.append(status)
    if color in ("green", "orange", "red"):
        clauses.append("o.color = ?"); params.append(color)
    rows = order_rows(" AND ".join(clauses) if clauses else "1=1", params)
    counts = {"green": 0, "orange": 0, "red": 0}
    for r in rows:
        counts[r["color"]] += 1
    return render_template("processing.html", rows=rows, counts=counts, q=search, status=status, color=color)


@app.route("/processing/<int:order_id>/confirm", methods=["POST"])
@role_required("admin", "ceo")
def confirm(order_id):
    order, items = get_order(order_id)
    if order["status"] != "processed" or not any(i["approved_qty"] for i in items):
        flash("Only processed orders with goods to deliver can be confirmed.", "error")
        return redirect(url_for("processing"))
    db = get_db()
    try:
        count, old = store_documents(db, order, CONFIRM_DOC_FIELDS)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("processing"))
    # The EFD reference is generated by issue_documents; staff only upload the stamped copy.
    issue_documents(db, order_id)
    db.execute("UPDATE orders SET status = 'confirmed', confirmed_by = ? WHERE id = ?", (session["user"], order_id))
    db.commit()
    delete_files(old)
    flash("Order confirmed for delivery.", "ok")
    return redirect(url_for("processing"))


@app.route("/orders/<int:order_id>/documents", methods=["POST"])
@role_required("admin", "ceo", "delivery")
def attach_documents(order_id):
    order, _ = get_order(order_id)
    back = url_for("delivery") if session["role"] == "delivery" else url_for("order_detail", order_id=order_id) + "#documents"
    only_note = session["role"] == "delivery"                      # the delivery person attaches the signed delivery note only
    db = get_db()
    try:
        count, old = store_documents(db, order, ("delivery_note_doc",) if only_note else DOC_FIELDS)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(back)
    if not only_note:
        issue_documents(db, order_id)
    if not count:
        flash("Choose a file to attach.", "error")
        return redirect(back)
    db.commit()
    delete_files(old)
    flash("Documents saved.", "ok")
    return redirect(back)


# ---------- D. delivery ----------
@app.route("/delivery")
@role_required("delivery", "ceo", "admin")
def delivery():
    return render_template("delivery.html", queue=order_rows("o.status = 'confirmed'", order_by="o.ceo_goahead DESC, o.expected_date"),
                           done=order_rows("o.status = 'delivered'", order_by="o.delivered_at DESC")[:20])


def _delivery_update(order_id, sql, params):
    db = get_db()
    db.execute(sql, params)
    db.commit()
    return redirect(url_for("delivery"))


@app.route("/delivery/<int:order_id>/goahead", methods=["POST"])
@role_required("ceo")
def goahead(order_id):
    flash("Go-ahead given.", "ok")
    return _delivery_update(order_id, "UPDATE orders SET ceo_goahead = 1 WHERE id = ? AND status = 'confirmed'", (order_id,))


@app.route("/delivery/<int:order_id>/delivered", methods=["POST"])
@role_required("delivery")
def delivered(order_id):
    db = get_db()
    order = db.execute("SELECT status, delivery_note_doc, ceo_goahead FROM orders WHERE id = ?", (order_id,)).fetchone()
    if not order or order["status"] != "confirmed" or not order["ceo_goahead"]:
        flash("This order is not approved for delivery completion.", "error")
        return redirect(url_for("delivery"))
    if not order["delivery_note_doc"]:
        flash("Attach the signed Delivery Note before marking this order delivered.", "error")
        return redirect(url_for("delivery"))
    db.execute("UPDATE orders SET status = 'delivered', delivered_at = ? WHERE id = ? AND status = 'confirmed' AND ceo_goahead = 1",
               (datetime.now().strftime("%Y-%m-%d %H:%M"), order_id))
    db.commit()
    flash("Order marked as delivered and stored.", "ok")
    return redirect(url_for("delivery"))


@app.route("/delivery/<int:order_id>/schedule", methods=["POST"])
@role_required("admin", "ceo")
def schedule(order_id):
    try:
        planned = datetime.fromisoformat(request.form["planned"]).strftime("%Y-%m-%dT%H:%M")
    except (ValueError, KeyError):
        flash("Enter a valid date and time.", "error")
        return redirect(url_for("delivery"))
    flash("Delivery time saved.", "ok")
    return _delivery_update(order_id, "UPDATE orders SET planned_delivery = ? WHERE id = ? AND status = 'confirmed'", (planned, order_id))


# ---------- E. sales documents ----------
@app.route("/sales")
@role_required("admin", "ceo")
def sales():
    db = get_db()
    q = request.args.get("q", "").strip()
    status, color, delivered = (request.args.get(k, "").strip() for k in ("status", "color", "delivered"))
    customer, earned_by = request.args.get("customer", "").strip(), request.args.get("earned_by", "").strip()
    clauses, params = [], []
    if q:
        clauses.append("""(c.name LIKE ? OR o.order_no LIKE ? OR o.invoice_no LIKE ? OR o.efd_no LIKE ? OR o.delivery_note_no LIKE ? OR c.contact_person LIKE ?
                           OR c.contact_phone LIKE ? OR EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.id AND i.product_name LIKE ?))""")
        params += [f"%{q}%"] * 8
    if status == "paid":
        clauses.append("o.paid = 1")
    elif status == "unpaid":                                       # only invoiced orders can be unpaid
        clauses.append("o.paid = 0 AND o.invoice_no IS NOT NULL")
    if color in ("green", "orange", "red"):
        clauses.append("o.color = ?")
        params.append(color)
    if delivered in ("yes", "no"):
        clauses.append("o.status = 'delivered'" if delivered == "yes" else "o.status != 'delivered'")
    if customer.isdigit():
        clauses.append("o.customer_id = ?")
        params.append(int(customer))
    if earned_by:
        clauses.append("c.earned_by = ?")
        params.append(earned_by)
    dates = {}
    for key, op in (("date_from", ">="), ("date_to", "<=")):
        try:
            dates[key] = date.fromisoformat(request.args.get(key, "")).isoformat()
        except ValueError:
            dates[key] = ""
        if dates[key]:
            clauses.append(f"o.invoice_date {op} ?")
            params.append(dates[key])
    rows = order_rows(" AND ".join(clauses) or "1=1", params, order_by="o.id")      # oldest first, so S/N 1 is the first order
    all_count = db.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    monthly, yearly = defaultdict(int), defaultdict(int)
    for r in rows:
        if r["invoice_date"]:
            monthly[r["invoice_date"][:7]] += r["t"]["total"]
            yearly[r["invoice_date"][:4]] += r["t"]["total"]
    invoiced = [r for r in rows if r["invoice_no"]]
    totals = {"invoiced": sum(r["t"]["total"] for r in invoiced), "unpaid": sum(r["t"]["total"] for r in invoiced if not r["paid"])}
    return render_template("sales.html", rows=rows, monthly=sorted(monthly.items()), yearly=sorted(yearly.items()), q=q, status=status, color=color,
                           delivered=delivered, customer=customer, earned_by=earned_by, date_from=dates["date_from"], date_to=dates["date_to"],
                           customers=db.execute("SELECT id, name FROM customers ORDER BY name").fetchall(),
                           earners=[r[0] for r in db.execute("SELECT DISTINCT earned_by FROM customers WHERE earned_by != '' ORDER BY earned_by")],
                           all_count=all_count, totals=totals, filtered=bool(clauses))


@app.route("/sales/<int:order_id>/paid", methods=["POST"])
@role_required("admin")
def toggle_paid(order_id):
    db = get_db()
    db.execute("UPDATE orders SET paid = 1 - paid WHERE id = ? AND invoice_no IS NOT NULL", (order_id,))
    db.commit()
    return redirect(url_for("sales"))


# ---------- Stock movement and product ranking ----------
@app.route("/stock/analysis")
@role_required("admin", "ceo", "stock_manager")
def stock_analysis():
    db = get_db()
    # Approved quantities are treated as sales; include later supplies and additional invoices.
    sold_rows = db.execute("""SELECT oi.product_id, oi.product_name,
        SUM(COALESCE(oi.approved_qty,0)) AS units_sold,
        SUM(COALESCE(oi.approved_qty,0) * oi.unit_price) AS sales_value
        FROM order_items oi JOIN orders o ON o.id=oi.order_id
        WHERE o.status IN ('processed','confirmed','delivered')
        GROUP BY COALESCE(oi.product_id, oi.product_name), oi.product_name
        ORDER BY units_sold DESC, oi.product_name""").fetchall()
    monthly_rows = db.execute("""SELECT substr(COALESCE(o.invoice_date, o.processed_at, o.created_at),1,7) AS period,
        oi.product_name, SUM(COALESCE(oi.approved_qty,0)) AS units
        FROM order_items oi JOIN orders o ON o.id=oi.order_id
        WHERE o.status IN ('processed','confirmed','delivered') AND period IS NOT NULL
        GROUP BY period, oi.product_name ORDER BY period DESC, units DESC""").fetchall()
    yearly_rows = db.execute("""SELECT substr(COALESCE(o.invoice_date, o.processed_at, o.created_at),1,4) AS period,
        oi.product_name, SUM(COALESCE(oi.approved_qty,0)) AS units
        FROM order_items oi JOIN orders o ON o.id=oi.order_id
        WHERE o.status IN ('processed','confirmed','delivered') AND period IS NOT NULL
        GROUP BY period, oi.product_name ORDER BY period DESC, units DESC""").fetchall()
    movements = db.execute("""SELECT substr(COALESCE(o.invoice_date, o.processed_at, o.created_at),1,7) AS period,
        SUM(COALESCE(oi.approved_qty,0)) AS units,
        SUM(COALESCE(oi.approved_qty,0)*oi.unit_price) AS value
        FROM order_items oi JOIN orders o ON o.id=oi.order_id
        WHERE o.status IN ('processed','confirmed','delivered')
        GROUP BY period ORDER BY period DESC""").fetchall()
    return render_template("stock_analysis.html", ranking=sold_rows, monthly=monthly_rows,
                           yearly=yearly_rows, movements=movements)


# ---------- F. graphs ----------
def bar_svg(labels, values):
    # a simple bar chart drawn as SVG: profit above the line, loss below it
    w, h, pad = 640, 260, 36
    top, bottom = max(max(values, default=0), 0), min(min(values, default=0), 0)
    span = (top - bottom) or 1
    y = lambda v: pad + (top - v) / span * (h - 2 * pad)
    step = (w - 2 * pad) / max(len(values), 1)
    bw = step * 0.6
    parts = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="Profit and loss chart">',
             f'<line x1="{pad}" y1="{y(0):.1f}" x2="{w - pad}" y2="{y(0):.1f}" class="axis"/>']
    for k, (lab, v) in enumerate(zip(labels, values)):
        x = pad + k * step + (step - bw) / 2
        parts.append(f'<rect x="{x:.1f}" y="{min(y(v), y(0)):.1f}" width="{bw:.1f}" height="{max(abs(y(v) - y(0)), 1):.1f}" '
                     f'class="{"pos" if v >= 0 else "neg"}"><title>{lab}: {money(v)}</title></rect>')
        parts.append(f'<text x="{x + bw / 2:.1f}" y="{h - 10}" text-anchor="middle" class="lbl">{lab}</text>')
    parts.append("</svg>")
    return Markup("".join(parts))


@app.route("/graphs")
@role_required("admin", "ceo")
def graphs():
    db = get_db()
    data = db.execute("""SELECT substr(o.delivered_at, 1, 4) AS y, substr(o.delivered_at, 6, 2) AS m,
                         SUM(i.approved_qty * i.unit_price) AS revenue, SUM(i.approved_qty * i.unit_cost) AS cost
                         FROM orders o JOIN order_items i ON i.order_id = o.id
                         WHERE o.status = 'delivered' GROUP BY y, m""").fetchall()
    years = sorted({int(r["y"]) for r in data} | {date.today().year})
    try:
        year = int(request.args.get("year", date.today().year))
    except ValueError:
        year = date.today().year
    month_rev, month_cost, year_rev, year_cost = [0] * 12, [0] * 12, defaultdict(int), defaultdict(int)
    for r in data:
        year_rev[int(r["y"])] += r["revenue"]
        year_cost[int(r["y"])] += r["cost"]
        if int(r["y"]) == year:
            month_rev[int(r["m"]) - 1] = r["revenue"]
            month_cost[int(r["m"]) - 1] = r["cost"]
    month_profit = [a - b for a, b in zip(month_rev, month_cost)]
    monthly = [{"name": MONTHS[k], "revenue": month_rev[k], "cost": month_cost[k], "profit": month_profit[k],
                "change": None if k == 0 else month_profit[k] - month_profit[k - 1]} for k in range(12)]
    yearly = [{"year": yr, "revenue": year_rev[yr], "cost": year_cost[yr], "profit": year_rev[yr] - year_cost[yr]} for yr in years]
    comments = db.execute("SELECT * FROM year_comments WHERE year = ? ORDER BY id DESC", (year,)).fetchall()
    return render_template("graphs.html", year=year, years=years, monthly=monthly, yearly=yearly, comments=comments,
                           month_chart=bar_svg(MONTHS, month_profit), year_chart=bar_svg([str(r["year"]) for r in yearly], [r["profit"] for r in yearly]))


@app.route("/graphs/comment", methods=["POST"])
@role_required("admin", "ceo")
def comment():
    try:
        year, text = whole(request.form["year"]), request.form["text"].strip()
        if not text:
            raise ValueError("Write a comment first.")
        db = get_db()
        db.execute("INSERT INTO year_comments (year, text, author, created_at) VALUES (?,?,?,?)",
                   (year, text, session["user"], datetime.now().strftime("%Y-%m-%d %H:%M")))
        db.commit()
        flash("Comment saved.", "ok")
    except ValueError as e:
        flash(str(e), "error")
        year = date.today().year
    return redirect(url_for("graphs", year=year))


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
