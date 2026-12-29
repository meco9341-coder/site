import os, re, sqlite3, secrets, uuid, time, threading, struct, zlib, csv, io, json, zipfile, posixpath, hashlib, unicodedata
import xml.etree.ElementTree as ET
from functools import wraps
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from flask import Flask, g, render_template, request, redirect, url_for, session, flash, jsonify, send_from_directory, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.exceptions import HTTPException
from xml.sax.saxutils import escape
from urllib.parse import urlparse
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR,'.env'),override=False)
DB_PATH = os.path.join(BASE_DIR, 'database.sqlite3')
UPLOAD_DIR = os.path.join(BASE_DIR, 'static', 'uploads')
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp'}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
LOGIN_ATTEMPT_LIMIT = 5
LOGIN_WINDOW_SECONDS = 15 * 60
MAX_TRACKED_LOGIN_IPS = 10000
MAX_PRODUCT_IMAGES = 10
MAX_IMPORT_ROWS = 500
STANDARD_CATEGORIES = [
    'Komple Farlar','Stop Lambaları','Far İç Parçaları','Far Camları',
    'Far Tamir Parçaları','LED Ampuller','LED Projektör Ampuller',
    'Bi-LED Projektör Mercekler','LED Projektör Mercekleri','Xenon Ampuller',
    'Xenon Balastlar','Far Beyinleri','Angel Eyes','DRL Gündüz Farları',
    'Orijinal Yedek Parçalar','Otomotiv Aydınlatma Aksesuarları',
]
INITIAL_CATEGORIES = [
    'Farlar','Stop Lambaları','Far İç Parçaları','LED Ampuller',
    'LED Projektör Ampuller','LED Projektör Mercekler','Bi-LED Mercekler',
    'Xenon Ampuller','Balast ve Beyinler','Far Camları','Far Tamir Parçaları',
    'Orijinal Yedek Parçalar','Otomotiv Aydınlatma Aksesuarları',
]
PRODUCT_IMPORT_FIELDS = [
    'name','sku','stock_code','barcode','category','brand','description','specs','price',
    'dealer_discount','stock','min_stock','active','featured','is_new','warranty',
]
ORDER_STATUSES = [
    'Ödeme Bekleniyor',
    'Ödeme Kontrol Ediliyor',
    'Ödeme Onaylandı',
    'Hazırlanıyor',
    'Kargoya Verildi',
    'Tamamlandı',
    'İptal Edildi',
]
STATUS_TRANSITIONS = {
    'Ödeme Bekleniyor': {'Ödeme Kontrol Ediliyor', 'İptal Edildi'},
    'Ödeme Kontrol Ediliyor': {'Ödeme Bekleniyor', 'Ödeme Onaylandı', 'İptal Edildi'},
    'Ödeme Onaylandı': {'Hazırlanıyor', 'İptal Edildi'},
    'Hazırlanıyor': {'Kargoya Verildi', 'İptal Edildi'},
    'Kargoya Verildi': {'Tamamlandı', 'İptal Edildi'},
    'Tamamlandı': set(),
    'İptal Edildi': set(),
}
ORDER_TERMINAL_STATUSES = {'İptal Edildi', 'İptal'}
REPAIR_TERMINAL_STATUSES = {'İptal Edildi', 'İptal'}
CUSTOMER_ORDER_CANCELLABLE_STATUSES = {'Ödeme Bekleniyor', 'Ödeme Kontrol Ediliyor'}
CUSTOMER_REPAIR_CANCELLABLE_STATUSES = {
    'Yeni Talep','İnceleniyor','Fiyat Verildi','Müşteri Onayı Bekleniyor',
    'Yeni','İletişime Geçildi','Onaylandı',
}
ADMIN_PERMISSION_KEYS = (
    'dashboard','products','stock','orders','customers','dealers','repairs',
    'settings','staff','audit',
)
ADMIN_ROUTE_PERMISSIONS = {
    'dashboard':'dashboard',
    'products':'products',
    'stock':'stock',
    'orders':'orders',
    'customers':'customers',
    'dealers':'dealers',
    'repairs':'repairs',
    'settings':'settings',
    'staff':'staff',
    'audit':'audit',
}
REPAIR_STATUSES = [
    'Yeni Talep','İnceleniyor','Fiyat Verildi','Müşteri Onayı Bekleniyor',
    'İşlemde','Tamamlandı','İptal Edildi',
]
DEALER_DISCOUNT_MIN = 0
DEALER_DISCOUNT_MAX = 80
STOCK_MOVEMENT_LABELS = {
    'opening_balance': 'Mevcut stok açılış bakiyesi',
    'new_product_entry': 'Yeni ürün girişi',
    'manual_increase': 'Manuel stok artırma',
    'manual_decrease': 'Manuel stok azaltma',
    'order_deduction': 'Sipariş nedeniyle stok düşümü',
    'order_return': 'İptal nedeniyle stok iadesi',
}
PAYMENT_STATUS_LABELS = {
    'pending': 'Ödeme Bekleniyor',
    'checking': 'Ödeme Kontrol Ediliyor',
    'approved': 'Ödeme Onaylandı',
    'cancelled': 'İptal Edildi',
    'refund_required': 'İade gerekiyor',
}
VEHICLE_LIGHT_TECHNOLOGIES = (
    'Halojen far','Xenon far','Bi-Xenon far','LED far','Full LED far',
    'Matrix LED far','Adaptif LED far','Bilinmiyor',
)
VEHICLE_BULB_TYPES = (
    'H1','H2','H3','H4','H7','H8','H9','H10','H11','H13','H15','H16',
    'HB1 / 9004','HB2 / 9003','HB3 / 9005','HB4 / 9006','HB5 / 9007',
    'HIR1 / 9011','HIR2 / 9012',
    'D1S','D1R','D2S','D2R','D3S','D3R','D4S','D4R','D5S','D8S',
    'W3W','W5W','T10','WY5W','W16W','W21W','W21/5W','WY21W',
    'P21W','PY21W','P21/5W','P21/4W','R5W','R10W','H6W','H21W','T4W',
    'C5W','C10W','C21W','Festoon (uzunluk/soket varyantlı)',
    'LED (entegre/modül)','LED retrofit (uygunluğu kaynakla doğrulanmalı)',
    'Bilinmiyor',
)
VEHICLE_LIGHT_OPTICS = {
    'projector':'Projektör mercekli',
    'reflector':'Reflektörlü',
    'other':'Diğer',
    'unknown':'Bilinmiyor',
}
VEHICLE_LIGHT_POSITIONS = {
    'low_beam':'Kısa far',
    'high_beam':'Uzun far',
    'fog':'Sis farı',
    'parking':'Park lambası',
    'turn_signal':'Sinyal lambası',
    'daytime_running':'Gündüz farı',
    'rear_brake':'Arka fren / stop lambası',
    'rear_tail':'Arka park lambası',
    'rear_turn_signal':'Arka sinyal lambası',
    'reverse':'Geri vites lambası',
    'rear_fog':'Arka sis lambası',
    'other':'Diğer',
}
VEHICLE_SUBMISSION_EQUIPMENT_TYPES = {
    'factory':'Fabrika çıkışı',
    'optional':'Opsiyonel donanım',
    'unknown':'Bilinmiyor',
}
INVENTORY_STATUS_LABELS = {
    'legacy': 'Eski sipariş (stok hareketi yok)',
    'deducted': 'Stok düşüldü',
    'returned': 'Stok iade edildi',
}
LOGIN_ATTEMPTS = {}
LOGIN_ATTEMPTS_LOCK = threading.Lock()
DEFAULT_ADMIN_VALIDATION_CACHE = set()

app = Flask(__name__)
APP_ENV = os.environ.get('APP_ENV', os.environ.get('FLASK_ENV', 'development')).lower()
IS_PRODUCTION = APP_ENV == 'production'
if IS_PRODUCTION and os.environ.get('FLASK_DEBUG', '').lower() in {'1', 'true', 'yes', 'on'}:
    raise RuntimeError('FLASK_DEBUG must be disabled in production.')
SECRET_KEY = os.environ.get('SECRET_KEY')
if not SECRET_KEY or len(SECRET_KEY) < 32:
    raise RuntimeError('SECRET_KEY must be configured with at least 32 characters.')
app.config.update(
    SECRET_KEY=SECRET_KEY,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=IS_PRODUCTION,
    SESSION_COOKIE_SAMESITE='Lax',
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    MAX_CONTENT_LENGTH=MAX_UPLOAD_BYTES * MAX_PRODUCT_IMAGES + 1024 * 1024,
)
os.makedirs(UPLOAD_DIR, exist_ok=True)

def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys = ON')
    return g.db

@app.teardown_appcontext
def close_db(_error=None):
    db = g.pop('db', None)
    if db is not None: db.close()

def reject_default_admin_password(db):
    if APP_ENV=='test':
        return
    if DB_PATH in DEFAULT_ADMIN_VALIDATION_CACHE:
        return
    has_users_table=db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"
    ).fetchone()
    if not has_users_table:
        return
    admins=db.execute('SELECT password FROM users WHERE role=?',('admin',)).fetchall()
    if any(check_password_hash(row['password'],'Admin123!') for row in admins):
        raise RuntimeError(
            'The default administrator password is not permitted. '
            'Run .venv\\Scripts\\python.exe change_admin_password.py before starting the local server.'
        )
    DEFAULT_ADMIN_VALIDATION_CACHE.add(DB_PATH)

def init_db():
    db = get_db()
    reject_default_admin_password(db)
    db.executescript('''
    CREATE TABLE IF NOT EXISTS users (
      id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
      password TEXT NOT NULL, role TEXT DEFAULT 'customer', active INTEGER DEFAULT 1,
      phone TEXT, company TEXT, city TEXT, tax_number TEXT, tax_office TEXT, address TEXT,
      dealer_status TEXT DEFAULT 'none', dealer_discount REAL DEFAULT 20
    );
    CREATE TABLE IF NOT EXISTS categories (
      id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL,
      sort_order INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS products (
      id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, code TEXT, category_id INTEGER,
      brand TEXT, model TEXT, description TEXT, specs TEXT, price REAL DEFAULT 0,
      stock INTEGER DEFAULT 0, image TEXT, active INTEGER DEFAULT 1,
      barcode TEXT, dealer_discount REAL, is_featured INTEGER NOT NULL DEFAULT 0,
      is_new INTEGER NOT NULL DEFAULT 0, warranty TEXT, created_at TEXT,
      FOREIGN KEY(category_id) REFERENCES categories(id)
    );
    CREATE TABLE IF NOT EXISTS cart_items (
      id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, session_id TEXT,
      product_id INTEGER NOT NULL, quantity INTEGER DEFAULT 1,
      UNIQUE(user_id, product_id), UNIQUE(session_id, product_id)
    );
    CREATE TABLE IF NOT EXISTS orders (
      id INTEGER PRIMARY KEY AUTOINCREMENT, order_no TEXT UNIQUE NOT NULL, user_id INTEGER,
      name TEXT, phone TEXT, city TEXT, address TEXT, subtotal REAL, total REAL,
      status TEXT DEFAULT 'Ödeme Bekleniyor', created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS order_items (
      id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, product_id INTEGER,
      quantity INTEGER, unit_price REAL, name TEXT
    );
    CREATE TABLE IF NOT EXISTS repairs (
      id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, phone TEXT, brand TEXT, model TEXT,
      model_year TEXT, repair_type TEXT, issue TEXT, preference TEXT, photo TEXT,
      status TEXT DEFAULT 'Yeni', created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
    ''')
    db.executemany(
        'INSERT OR IGNORE INTO categories(name) VALUES (?)',
        [(category,) for category in INITIAL_CATEGORIES],
    )
    defaults = {
      'whatsapp':'905319943606','instagram':'','address':'Gültepe Mahallesi, Yeni Sanayi Sitesi, E Blok No:128, Batman.',
      'phone1':'0531 994 36 06','phone2':'0551 649 81 10','hours':'Pazartesi - Cumartesi: 08:30 - 18:30','bank_name':'','iban':'','account_name':''
    }
    db.executemany('INSERT OR IGNORE INTO settings(key,value) VALUES (?,?)', list(defaults.items()))
    admins = db.execute('SELECT password FROM users WHERE role=?', ('admin',)).fetchall()
    if not admins:
        admin_password = os.environ.get('ADMIN_PASSWORD')
        if not admin_password or admin_password == 'Admin123!' or len(admin_password) < 12:
            raise RuntimeError('Set an ADMIN_PASSWORD of at least 12 characters before creating the administrator account.')
        db.execute('INSERT INTO users(name,email,password,role) VALUES (?,?,?,?)',
                   ('Yönetici','admin@batmanfarstop.local',generate_password_hash(admin_password),'admin'))
    db.commit()
    migrate_order_inventory(db)
    migrate_product_catalog(db)
    migrate_admin_console(db)
    migrate_site_settings(db)
    migrate_vehicle_catalog(db)
    migrate_vehicle_lighting(db)
    migrate_vehicle_fitment_submissions(db)
    migrate_workflow_notifications(db)

def migrate_order_inventory(db):
    if db.execute('PRAGMA user_version').fetchone()[0] >= 2:
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        columns = {
            'products': {
                row['name'] for row in db.execute('PRAGMA table_info(products)')
            },
            'orders': {
                row['name'] for row in db.execute('PRAGMA table_info(orders)')
            },
            'order_items': {
                row['name'] for row in db.execute('PRAGMA table_info(order_items)')
            },
        }
        additions = {
            'products': [
                ('min_stock', 'INTEGER NOT NULL DEFAULT 2'),
                ('stock_code', 'TEXT'),
            ],
            'orders': [
                ('idempotency_key', 'TEXT'),
                ('cart_session_id', 'TEXT'),
                ('discount_total', 'REAL NOT NULL DEFAULT 0'),
                ('payment_status', "TEXT NOT NULL DEFAULT 'pending'"),
                ('stock_state', "TEXT NOT NULL DEFAULT 'legacy'"),
            ],
            'order_items': [
                ('product_code', 'TEXT'),
                ('list_unit_price', 'REAL'),
                ('discount_percent', 'REAL NOT NULL DEFAULT 0'),
            ],
        }
        for table, table_additions in additions.items():
            for name, definition in table_additions:
                if name not in columns[table]:
                    db.execute('ALTER TABLE {} ADD COLUMN {} {}'.format(table, name, definition))

        db.execute('''
            CREATE TABLE IF NOT EXISTS stock_movements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER,
                order_id INTEGER,
                actor_user_id INTEGER,
                product_name TEXT NOT NULL,
                product_code TEXT,
                movement_type TEXT NOT NULL,
                quantity_delta INTEGER NOT NULL CHECK(quantity_delta != 0),
                stock_before INTEGER NOT NULL,
                stock_after INTEGER NOT NULL,
                notes TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(product_id) REFERENCES products(id) ON DELETE SET NULL,
                FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE SET NULL,
                FOREIGN KEY(actor_user_id) REFERENCES users(id) ON DELETE SET NULL
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS order_status_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                actor_user_id INTEGER,
                from_status TEXT,
                to_status TEXT NOT NULL,
                note TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE CASCADE,
                FOREIGN KEY(actor_user_id) REFERENCES users(id) ON DELETE SET NULL
            )
        ''')
        db.execute('CREATE INDEX IF NOT EXISTS idx_stock_movements_created ON stock_movements(created_at DESC)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_stock_movements_product ON stock_movements(product_id, created_at DESC)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_order_status_history_order ON order_status_history(order_id, created_at)')
        db.execute('''
            CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_idempotency_key
            ON orders(idempotency_key) WHERE idempotency_key IS NOT NULL
        ''')
        db.execute('''
            CREATE UNIQUE INDEX IF NOT EXISTS idx_stock_order_action
            ON stock_movements(order_id, product_id, movement_type)
            WHERE order_id IS NOT NULL
              AND movement_type IN ('order_deduction', 'order_return')
        ''')
        db.execute('UPDATE products SET stock_code=code WHERE stock_code IS NULL AND code IS NOT NULL')
        db.execute('UPDATE order_items SET list_unit_price=unit_price WHERE list_unit_price IS NULL')
        db.execute('''
            UPDATE order_items
            SET product_code=(SELECT p.code FROM products p WHERE p.id=order_items.product_id)
            WHERE product_code IS NULL
        ''')
        db.execute("UPDATE orders SET payment_status='checking' WHERE status='Ödeme Kontrol Ediliyor'")
        db.execute("""
            UPDATE orders SET payment_status='approved'
            WHERE status IN ('Ödeme Onaylandı','Hazırlanıyor','Kargoya Verildi','Tamamlandı')
        """)
        db.execute('''
            INSERT INTO stock_movements(
                product_id, product_name, product_code, movement_type, quantity_delta,
                stock_before, stock_after, notes
            )
            SELECT p.id, p.name, COALESCE(p.stock_code, p.code), 'opening_balance',
                   p.stock, 0, p.stock, 'Stok geçmişi migration başlangıç bakiyesi'
            FROM products p
            WHERE p.stock > 0
              AND NOT EXISTS (
                  SELECT 1 FROM stock_movements sm
                  WHERE sm.product_id=p.id AND sm.movement_type='opening_balance'
              )
        ''')
        db.execute('''
            INSERT INTO order_status_history(order_id, from_status, to_status, note, created_at)
            SELECT o.id, NULL, o.status, 'Mevcut sipariş durumu migration sırasında kaydedildi',
                   COALESCE(o.created_at, CURRENT_TIMESTAMP)
            FROM orders o
            WHERE NOT EXISTS (
                SELECT 1 FROM order_status_history h WHERE h.order_id=o.id
            )
        ''')
        db.execute('PRAGMA user_version = 2')
        db.commit()
    except Exception:
        db.rollback()
        raise

def migrate_product_catalog(db):
    if db.execute('PRAGMA user_version').fetchone()[0] >= 3:
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        category_columns={row['name'] for row in db.execute('PRAGMA table_info(categories)')}
        if 'sort_order' not in category_columns:
            db.execute('ALTER TABLE categories ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0')

        product_columns={row['name'] for row in db.execute('PRAGMA table_info(products)')}
        product_additions=[
            ('barcode','TEXT'),
            ('dealer_discount','REAL'),
            ('is_featured','INTEGER NOT NULL DEFAULT 0'),
            ('is_new','INTEGER NOT NULL DEFAULT 0'),
            ('warranty','TEXT'),
            ('created_at','TEXT'),
        ]
        for name,definition in product_additions:
            if name not in product_columns:
                db.execute('ALTER TABLE products ADD COLUMN {} {}'.format(name,definition))

        db.execute('''
            CREATE TABLE IF NOT EXISTS product_images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                image_path TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_primary INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(product_id,image_path),
                FOREIGN KEY(product_id) REFERENCES products(id) ON DELETE CASCADE
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS product_compatibility (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                vehicle_brand TEXT NOT NULL,
                vehicle_model TEXT NOT NULL,
                body_code TEXT,
                year_from INTEGER,
                year_to INTEGER,
                headlight_type TEXT,
                bulb_type TEXT,
                socket_type TEXT,
                FOREIGN KEY(product_id) REFERENCES products(id) ON DELETE CASCADE,
                CHECK(year_from IS NULL OR year_from BETWEEN 1900 AND 2200),
                CHECK(year_to IS NULL OR year_to BETWEEN 1900 AND 2200),
                CHECK(year_from IS NULL OR year_to IS NULL OR year_from<=year_to)
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS product_import_batches (
                id TEXT PRIMARY KEY,
                admin_user_id INTEGER NOT NULL,
                preview_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                imported_at TEXT,
                FOREIGN KEY(admin_user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        ''')
        db.execute('CREATE INDEX IF NOT EXISTS idx_products_catalog ON products(active,category_id,brand,price)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_products_brand_active ON products(active,brand)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_categories_order ON categories(sort_order,name)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_product_images_order ON product_images(product_id,sort_order,id)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_product_compatibility_vehicle ON product_compatibility(vehicle_brand,vehicle_model,product_id)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_order_items_product_catalog ON order_items(product_id,order_id)')
        db.execute('PRAGMA user_version = 3')
        db.commit()
    except Exception:
        db.rollback()
        raise

def migrate_admin_console(db):
    if db.execute('PRAGMA user_version').fetchone()[0] >= 4:
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        additions = {
            'users': [
                ('admin_role','TEXT'),
                ('created_at','TEXT'),
            ],
            'orders': [
                ('customer_note','TEXT'),
                ('buyer_type',"TEXT NOT NULL DEFAULT 'customer'"),
            ],
            'repairs': [
                ('user_id','INTEGER'),
                ('ticket_no','TEXT'),
                ('tracking_hash','TEXT'),
                ('admin_notes','TEXT'),
                ('updated_at','TEXT'),
            ],
        }
        for table, table_additions in additions.items():
            columns = {row['name'] for row in db.execute('PRAGMA table_info({})'.format(table))}
            for name, definition in table_additions:
                if name not in columns:
                    db.execute('ALTER TABLE {} ADD COLUMN {} {}'.format(table,name,definition))

        db.execute('''
            CREATE TABLE IF NOT EXISTS admin_roles (
                role_key TEXT PRIMARY KEY,
                role_name TEXT NOT NULL UNIQUE,
                permissions_json TEXT NOT NULL,
                is_system INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS admin_audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_user_id INTEGER,
                actor_name TEXT NOT NULL,
                action TEXT NOT NULL,
                entity TEXT NOT NULL,
                entity_id TEXT,
                old_value TEXT,
                new_value TEXT,
                ip_address TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS repair_status_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                repair_id INTEGER NOT NULL,
                actor_user_id INTEGER,
                from_status TEXT,
                to_status TEXT NOT NULL,
                note TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(repair_id) REFERENCES repairs(id) ON DELETE CASCADE,
                FOREIGN KEY(actor_user_id) REFERENCES users(id) ON DELETE SET NULL
            )
        ''')
        db.execute('CREATE INDEX IF NOT EXISTS idx_repairs_ticket ON repairs(ticket_no)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_repairs_status_created ON repairs(status,created_at DESC)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_admin_audit_created ON admin_audit_logs(created_at DESC)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_admin_audit_entity ON admin_audit_logs(entity,entity_id,created_at DESC)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_repair_history_ticket ON repair_status_history(repair_id,created_at)')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_repairs_ticket_unique ON repairs(ticket_no) WHERE ticket_no IS NOT NULL')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_repairs_tracking_hash ON repairs(tracking_hash) WHERE tracking_hash IS NOT NULL')
        db.execute('''
            CREATE TRIGGER IF NOT EXISTS admin_audit_logs_no_update
            BEFORE UPDATE ON admin_audit_logs
            BEGIN
                SELECT RAISE(ABORT,'audit records are immutable');
            END
        ''')
        db.execute('''
            CREATE TRIGGER IF NOT EXISTS admin_audit_logs_no_delete
            BEFORE DELETE ON admin_audit_logs
            BEGIN
                SELECT RAISE(ABORT,'audit records are immutable');
            END
        ''')

        role_definitions = [
            ('manager','Yönetici',list(ADMIN_PERMISSION_KEYS),1),
            ('order_staff','Sipariş Personeli',['dashboard','orders','customers'],1),
            ('product_stock_staff','Ürün ve Stok Personeli',['dashboard','products','stock'],1),
            ('repair_staff','Tamir Talebi Personeli',['dashboard','repairs','customers'],1),
        ]
        db.executemany(
            'INSERT OR IGNORE INTO admin_roles(role_key,role_name,permissions_json,is_system) VALUES (?,?,?,?)',
            [(key,name,json.dumps(permissions,ensure_ascii=False),system) for key,name,permissions,system in role_definitions],
        )
        db.execute("UPDATE users SET admin_role='super_admin' WHERE role='admin' AND (admin_role IS NULL OR admin_role='')")
        db.execute("""
            UPDATE orders SET buyer_type=CASE
                WHEN COALESCE(discount_total,0)>0 THEN 'dealer' ELSE 'customer'
            END
        """)
        db.execute("""
            UPDATE repairs SET ticket_no='TMR-'||printf('%06d',id)
            WHERE ticket_no IS NULL OR ticket_no=''
        """)
        db.execute("""
            INSERT INTO repair_status_history(repair_id,from_status,to_status,note,created_at)
            SELECT r.id,NULL,r.status,'Mevcut talep durumu yönetim geçmişine aktarıldı',
                   COALESCE(r.updated_at,r.created_at,CURRENT_TIMESTAMP)
            FROM repairs r
            WHERE NOT EXISTS (
                SELECT 1 FROM repair_status_history h WHERE h.repair_id=r.id
            )
        """)
        extra_settings = {
            'business_name':'Batman Far Stop Dünyası',
            'email':'',
            'facebook':'',
            'tiktok':'',
            'youtube':'',
            'map_url':'',
            'logo':'',
            'banner_image':'',
            'banner_title':'GECEYİ GÜNDÜZE ÇEVİREN|OTOMOTİV AYDINLATMA MERKEZİ',
            'banner_description':'Far ve stop tamirinde uzman çözümler. Bi-LED projektör mercek dönüşümü, LED ampuller, far iç parçaları ve orijinal otomotiv aydınlatma ürünleri. Kaliteli işçilik, güvenilir alışveriş.',
            'banner_button_text':'Ürünleri Keşfet',
            'banner_button_url':'/urunler',
            'featured_categories':'',
            'campaign_title':'',
            'campaign_description':'',
            'shipping_text':'',
            'warranty_text':'',
            'privacy_text':'',
            'terms_text':'',
            'transfer_note':'',
        }
        db.executemany(
            'INSERT OR IGNORE INTO settings(key,value) VALUES (?,?)',
            list(extra_settings.items()),
        )
        db.execute('PRAGMA user_version = 4')
        db.commit()
    except Exception:
        db.rollback()
        raise

def migrate_site_settings(db):
    if db.execute('PRAGMA user_version').fetchone()[0] >= 5:
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute(
            "INSERT OR IGNORE INTO settings(key,value) VALUES ('banner_image','')"
        )
        db.execute('PRAGMA user_version = 5')
        db.commit()
    except Exception:
        db.rollback()
        raise

def migrate_vehicle_catalog(db):
    if db.execute('PRAGMA user_version').fetchone()[0] >= 6:
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute('''
            CREATE TABLE IF NOT EXISTS vehicle_brands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS vehicle_models (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                brand_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(brand_id,name_key),
                FOREIGN KEY(brand_id) REFERENCES vehicle_brands(id) ON DELETE RESTRICT
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS vehicle_bodies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                model_id INTEGER NOT NULL,
                body_code TEXT NOT NULL,
                body_code_key TEXT NOT NULL,
                production_year_from INTEGER NOT NULL
                    CHECK(production_year_from BETWEEN 1900 AND 2200),
                production_year_to INTEGER
                    CHECK(production_year_to IS NULL OR production_year_to BETWEEN 1900 AND 2200),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(model_id,body_code_key,production_year_from),
                CHECK(production_year_to IS NULL OR production_year_to>=production_year_from),
                FOREIGN KEY(model_id) REFERENCES vehicle_models(id) ON DELETE RESTRICT
            )
        ''')
        compatibility_columns = {
            row['name'] for row in db.execute('PRAGMA table_info(product_compatibility)')
        }
        if 'vehicle_body_id' not in compatibility_columns:
            db.execute(
                'ALTER TABLE product_compatibility ADD COLUMN vehicle_body_id '
                'INTEGER REFERENCES vehicle_bodies(id) ON DELETE RESTRICT'
            )
        if 'verification_status' not in compatibility_columns:
            db.execute(
                "ALTER TABLE product_compatibility ADD COLUMN verification_status "
                "TEXT NOT NULL DEFAULT 'verified'"
            )
        db.execute(
            'CREATE INDEX IF NOT EXISTS idx_vehicle_models_brand_name '
            'ON vehicle_models(brand_id,name)'
        )
        db.execute(
            'CREATE INDEX IF NOT EXISTS idx_vehicle_bodies_model_year '
            'ON vehicle_bodies(model_id,production_year_from,production_year_to)'
        )
        db.execute(
            'CREATE INDEX IF NOT EXISTS idx_product_compatibility_vehicle_body '
            'ON product_compatibility(vehicle_body_id)'
        )
        db.execute('PRAGMA user_version = 6')
        db.commit()
    except Exception:
        db.rollback()
        raise

def migrate_vehicle_lighting(db):
    if db.execute('PRAGMA user_version').fetchone()[0] >= 7:
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute('''
            CREATE TABLE IF NOT EXISTS vehicle_light_configurations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                vehicle_body_id INTEGER NOT NULL,
                configuration_name TEXT NOT NULL,
                configuration_key TEXT NOT NULL,
                headlight_technology TEXT NOT NULL,
                headlight_optics TEXT NOT NULL DEFAULT 'unknown'
                    CHECK(headlight_optics IN ('projector','reflector','other','unknown')),
                equipment_type TEXT NOT NULL
                    CHECK(equipment_type IN ('factory','optional')),
                source_name TEXT,
                source_url TEXT,
                verification_status TEXT NOT NULL DEFAULT 'unverified'
                    CHECK(verification_status IN ('unverified','verified','rejected')),
                verified_at TEXT,
                approved_at TEXT,
                approved_by INTEGER,
                notes TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(vehicle_body_id,configuration_key),
                FOREIGN KEY(vehicle_body_id) REFERENCES vehicle_bodies(id) ON DELETE RESTRICT,
                FOREIGN KEY(approved_by) REFERENCES users(id) ON DELETE SET NULL
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS vehicle_light_bulbs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                configuration_id INTEGER NOT NULL,
                position TEXT NOT NULL CHECK(position IN (
                    'low_beam','high_beam','fog','parking','turn_signal',
                    'daytime_running','rear_brake','rear_tail','rear_turn_signal',
                    'reverse','rear_fog','other'
                )),
                bulb_type TEXT NOT NULL,
                socket_type TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(configuration_id,position),
                FOREIGN KEY(configuration_id)
                    REFERENCES vehicle_light_configurations(id) ON DELETE CASCADE
            )
        ''')
        db.execute(
            'CREATE INDEX IF NOT EXISTS idx_vehicle_light_config_body_status '
            'ON vehicle_light_configurations(vehicle_body_id,verification_status,approved_at)'
        )
        db.execute('PRAGMA user_version = 7')
        db.commit()
    except Exception:
        db.rollback()
        raise

def migrate_vehicle_fitment_submissions(db):
    if db.execute('PRAGMA user_version').fetchone()[0] >= 8:
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute('''
            CREATE TABLE IF NOT EXISTS vehicle_fitment_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submitter_user_id INTEGER,
                brand_name TEXT NOT NULL,
                model_name TEXT NOT NULL,
                production_year INTEGER NOT NULL
                    CHECK(production_year BETWEEN 1900 AND 2200),
                body_code TEXT NOT NULL,
                configuration_name TEXT NOT NULL,
                headlight_technology TEXT NOT NULL,
                headlight_optics TEXT NOT NULL
                    CHECK(headlight_optics IN ('projector','reflector','other','unknown')),
                equipment_type TEXT NOT NULL
                    CHECK(equipment_type IN ('factory','optional','unknown')),
                source_name TEXT,
                source_url TEXT,
                notes TEXT,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','converted','rejected')),
                reviewed_by INTEGER,
                reviewed_at TEXT,
                resulting_configuration_id INTEGER,
                rejection_reason TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(submitter_user_id) REFERENCES users(id) ON DELETE SET NULL,
                FOREIGN KEY(reviewed_by) REFERENCES users(id) ON DELETE SET NULL,
                FOREIGN KEY(resulting_configuration_id)
                    REFERENCES vehicle_light_configurations(id) ON DELETE SET NULL
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS vehicle_fitment_submission_lamps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_id INTEGER NOT NULL,
                position TEXT NOT NULL CHECK(position IN (
                    'low_beam','high_beam','fog','parking','turn_signal',
                    'daytime_running','rear_brake','rear_tail','rear_turn_signal',
                    'reverse','rear_fog','other'
                )),
                bulb_type TEXT NOT NULL,
                socket_type TEXT,
                UNIQUE(submission_id,position),
                FOREIGN KEY(submission_id)
                    REFERENCES vehicle_fitment_submissions(id) ON DELETE CASCADE
            )
        ''')
        db.execute(
            'CREATE INDEX IF NOT EXISTS idx_vehicle_fitment_submissions_status '
            'ON vehicle_fitment_submissions(status,created_at DESC)'
        )
        db.execute('PRAGMA user_version = 8')
        db.commit()
    except Exception:
        db.rollback()
        raise

def migrate_workflow_notifications(db):
    if db.execute('PRAGMA user_version').fetchone()[0] >= 9:
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        for table in ('orders','repairs'):
            columns={row['name'] for row in db.execute('PRAGMA table_info({})'.format(table))}
            if 'cancel_reason' not in columns:
                db.execute('ALTER TABLE {} ADD COLUMN cancel_reason TEXT'.format(table))

        db.execute('''
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                entity_type TEXT NOT NULL CHECK(entity_type IN ('order','repair')),
                entity_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                target_url TEXT NOT NULL,
                read_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        ''')
        db.execute(
            'CREATE INDEX IF NOT EXISTS idx_notifications_user_unread '
            'ON notifications(user_id,read_at,created_at DESC,id DESC)'
        )
        db.execute('''
            CREATE TRIGGER IF NOT EXISTS orders_cancelled_no_update
            BEFORE UPDATE ON orders
            WHEN OLD.status IN ('İptal Edildi','İptal')
            BEGIN
                SELECT RAISE(ABORT,'cancelled orders are immutable');
            END
        ''')
        db.execute('''
            CREATE TRIGGER IF NOT EXISTS orders_cancelled_no_delete
            BEFORE DELETE ON orders
            WHEN OLD.status IN ('İptal Edildi','İptal')
            BEGIN
                SELECT RAISE(ABORT,'cancelled orders are immutable');
            END
        ''')
        db.execute('''
            CREATE TRIGGER IF NOT EXISTS order_items_cancelled_no_insert
            BEFORE INSERT ON order_items
            WHEN EXISTS (
                SELECT 1 FROM orders WHERE id=NEW.order_id AND status IN ('İptal Edildi','İptal')
            )
            BEGIN
                SELECT RAISE(ABORT,'cancelled order items are immutable');
            END
        ''')
        db.execute('''
            CREATE TRIGGER IF NOT EXISTS order_items_cancelled_no_update
            BEFORE UPDATE ON order_items
            WHEN EXISTS (
                SELECT 1 FROM orders WHERE id=OLD.order_id AND status IN ('İptal Edildi','İptal')
            ) OR EXISTS (
                SELECT 1 FROM orders WHERE id=NEW.order_id AND status IN ('İptal Edildi','İptal')
            )
            BEGIN
                SELECT RAISE(ABORT,'cancelled order items are immutable');
            END
        ''')
        db.execute('''
            CREATE TRIGGER IF NOT EXISTS order_items_cancelled_no_delete
            BEFORE DELETE ON order_items
            WHEN EXISTS (
                SELECT 1 FROM orders WHERE id=OLD.order_id AND status IN ('İptal Edildi','İptal')
            )
            BEGIN
                SELECT RAISE(ABORT,'cancelled order items are immutable');
            END
        ''')
        db.execute('''
            CREATE TRIGGER IF NOT EXISTS repairs_cancelled_no_update
            BEFORE UPDATE ON repairs
            WHEN OLD.status IN ('İptal Edildi','İptal')
            BEGIN
                SELECT RAISE(ABORT,'cancelled repairs are immutable');
            END
        ''')
        db.execute('''
            CREATE TRIGGER IF NOT EXISTS repairs_cancelled_no_delete
            BEFORE DELETE ON repairs
            WHEN OLD.status IN ('İptal Edildi','İptal')
            BEGIN
                SELECT RAISE(ABORT,'cancelled repairs are immutable');
            END
        ''')
        for table in ('order_status_history','repair_status_history'):
            for operation in ('UPDATE','DELETE'):
                trigger='{}_history_no_{}'.format(table,operation.lower())
                db.execute('''
                    CREATE TRIGGER IF NOT EXISTS {}
                    BEFORE {} ON {}
                    BEGIN
                        SELECT RAISE(ABORT,'status history is immutable');
                    END
                '''.format(trigger,operation,table))
        db.execute('PRAGMA user_version = 9')
        db.commit()
    except Exception:
        db.rollback()
        raise

def validate_production_admin():
    if not IS_PRODUCTION:
        return
    configured_password = os.environ.get('ADMIN_PASSWORD')
    if configured_password == 'Admin123!':
        raise RuntimeError('The default administrator password is not permitted in production.')
    if not os.path.exists(DB_PATH):
        if not configured_password or len(configured_password) < 12:
            raise RuntimeError('Set a strong ADMIN_PASSWORD before initializing the production database.')
        return
    db = sqlite3.connect(DB_PATH)
    try:
        has_users_table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        if not has_users_table:
            if not configured_password or len(configured_password) < 12:
                raise RuntimeError('Set a strong ADMIN_PASSWORD before initializing the production database.')
            return
        admins = db.execute('SELECT password FROM users WHERE role=?', ('admin',)).fetchall()
        if not admins:
            if not configured_password or len(configured_password) < 12:
                raise RuntimeError('Set a strong ADMIN_PASSWORD before creating the production administrator account.')
            return
        if any(check_password_hash(row[0], 'Admin123!') for row in admins):
            raise RuntimeError('The default administrator password is not permitted in production.')
    finally:
        db.close()

validate_production_admin()

@app.before_request
def load_context():
    session.setdefault('cart_session', uuid.uuid4().hex)
    session.setdefault('csrf_token', secrets.token_urlsafe(32))
    if request.method in {'POST', 'PUT', 'DELETE'}:
        submitted_token = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token', '')
        if not secrets.compare_digest(session['csrf_token'], submitted_token):
            abort(400)
    init_db()

@app.after_request
def add_security_headers(response):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    return response

@app.errorhandler(Exception)
def handle_unexpected_error(error):
    if isinstance(error, HTTPException):
        if error.code and error.code < 500:
            return error
        app.logger.error('HTTP error %s while handling request.', error.code or 500)
        return 'Beklenmeyen bir hata oluştu.', 500
    app.logger.exception('Unhandled application error')
    return 'Beklenmeyen bir hata oluştu.', 500

def current_user():
    uid = session.get('user_id')
    if not uid:
        return None
    user = get_db().execute('SELECT * FROM users WHERE id=? AND active=1', (uid,)).fetchone()
    if user is None:
        session.pop('user_id', None)
    return user

def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user(): return redirect(url_for('login', next=request.path))
        return f(*args, **kwargs)
    return wrapper

def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        u = current_user()
        if not u:
            return redirect(url_for('login',next=request.path))
        if u['role'] not in {'admin','staff'}:
            abort(403)
        if not (u['role']=='admin' and u['admin_role']=='super_admin'):
            permission=admin_permission_for_path(request.path)
            if permission not in admin_permissions_for(u):
                abort(403)
        return f(*args, **kwargs)
    return wrapper

def super_admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        u=current_user()
        if not u or u['role']!='admin' or u['admin_role']!='super_admin':
            abort(403)
        return f(*args, **kwargs)
    return wrapper

def admin_permission_for_path(path):
    if path.startswith('/admin/staff') or path.startswith('/admin/roles'):
        return 'staff'
    if path.startswith('/admin/audit'):
        return 'audit'
    if path.startswith('/admin/ayarlar'):
        return 'settings'
    if path.startswith('/admin/talep') or path.startswith('/admin/talepler'):
        return 'repairs'
    if path.startswith('/admin/bayi'):
        return 'dealers'
    if path.startswith('/admin/musteri'):
        return 'customers'
    if path.startswith('/admin/siparis'):
        return 'orders'
    if path.startswith('/admin/stok-hareketleri'):
        return 'stock'
    if path.startswith('/admin/urun') or path.startswith('/admin/kategoriler') or path.startswith('/admin/arac'):
        return 'products'
    return 'dashboard'

def admin_permissions_for(user):
    if not user:
        return set()
    if user['role']=='admin' and user['admin_role']=='super_admin':
        return set(ADMIN_PERMISSION_KEYS)
    if user['role'] not in {'admin','staff'} or not user['admin_role']:
        return set()
    row=get_db().execute(
        'SELECT permissions_json FROM admin_roles WHERE role_key=?',
        (user['admin_role'],),
    ).fetchone()
    if not row:
        return set()
    permissions=json.loads(row['permissions_json'])
    return set(permissions).intersection(ADMIN_PERMISSION_KEYS)

def record_admin_audit(db,action,entity,entity_id=None,old_value=None,new_value=None):
    actor=current_user()
    if not actor:
        raise RuntimeError('Audit records require an authenticated actor.')
    db.execute(
        'INSERT INTO admin_audit_logs(actor_user_id,actor_name,action,entity,entity_id,old_value,new_value,ip_address) '
        'VALUES (?,?,?,?,?,?,?,?)',
        (
            actor['id'],actor['name'],action,entity,
            str(entity_id) if entity_id is not None else None,
            json.dumps(old_value,ensure_ascii=False,sort_keys=True,default=str) if old_value is not None else None,
            json.dumps(new_value,ensure_ascii=False,sort_keys=True,default=str) if new_value is not None else None,
            request.remote_addr,
        ),
    )

def create_notification(db,user_id,event_type,entity_type,entity_id,title,message,target_url):
    if entity_type not in {'order','repair'} or not target_url.startswith('/') or target_url.startswith('//'):
        raise ValueError('Invalid notification target.')
    db.execute(
        'INSERT INTO notifications(user_id,event_type,entity_type,entity_id,title,message,target_url) '
        'VALUES (?,?,?,?,?,?,?)',
        (user_id,event_type,entity_type,entity_id,title,message,target_url),
    )

def notify_admins(db,permission,event_type,entity_type,entity_id,title,message,target_url):
    administrators=db.execute(
        "SELECT id,role,admin_role FROM users WHERE active=1 AND role IN ('admin','staff')"
    ).fetchall()
    for administrator in administrators:
        if permission in admin_permissions_for(administrator):
            create_notification(
                db,administrator['id'],event_type,entity_type,entity_id,
                title,message,target_url,
            )

def notify_order_customer(db,order,event_type,message):
    if order['user_id'] is None:
        return
    create_notification(
        db,order['user_id'],event_type,'order',order['id'],
        'Sipariş {} güncellendi'.format(order['order_no']),
        message,url_for('order_confirmation',order_no=order['order_no']),
    )

def notify_repair_customer(db,repair,event_type,message):
    if repair['user_id'] is None:
        return
    create_notification(
        db,repair['user_id'],event_type,'repair',repair['id'],
        'Tamir talebi {} güncellendi'.format(repair['ticket_no'] or repair['id']),
        message,url_for('repair_account_detail',repair_id=repair['id']),
    )

def settings():
    return {r['key']: r['value'] for r in get_db().execute('SELECT * FROM settings')}

def effective_price(product, user):
    price = Decimal(str(product['price'] or 0))
    discount = dealer_discount_percent(user,product)
    return float((price * (Decimal('100') - discount) / Decimal('100')).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP
    ))

def dealer_discount_percent(user,product=None):
    if not user or user['role'] != 'dealer' or user['dealer_status'] != 'approved':
        return Decimal('0')
    product_discount=product['dealer_discount'] if product is not None else None
    configured_discount=product_discount if product_discount is not None else user['dealer_discount']
    discount = Decimal(str(20 if configured_discount is None else configured_discount))
    return max(Decimal('0'), min(Decimal('100'), discount))

def stock_status(product):
    if not product['active']:
        return 'Satışa kapalı'
    if product['stock'] <= 0:
        return 'Stokta yok'
    if product['stock'] <= product['min_stock']:
        return 'Son ürünler'
    return 'Stokta'

def payment_status_label(value):
    return PAYMENT_STATUS_LABELS.get(value,value)

def inventory_status_label(value):
    return INVENTORY_STATUS_LABELS.get(value,value)

def rotate_checkout_key():
    session['checkout_idempotency_key'] = secrets.token_urlsafe(32)

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.',1)[1].lower() in ALLOWED_EXTENSIONS

def _validate_png(data):
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        return False
    offset = 8
    seen_header = seen_data = seen_end = False
    image_header = None
    compressed_data = []
    while offset + 12 <= len(data):
        length = struct.unpack('>I', data[offset:offset + 4])[0]
        chunk_type = data[offset + 4:offset + 8]
        end = offset + 12 + length
        if end > len(data):
            return False
        chunk = data[offset + 4:end - 4]
        expected_crc = struct.unpack('>I', data[end - 4:end])[0]
        if zlib.crc32(chunk) & 0xffffffff != expected_crc:
            return False
        payload = data[offset + 8:end - 4]
        if not seen_header:
            if chunk_type != b'IHDR' or length != 13:
                return False
            width, height = struct.unpack('>II', payload[:8])
            if not width or not height or width * height > MAX_IMAGE_PIXELS:
                return False
            bit_depth, color_type, compression, filtering, interlace = payload[8:]
            channel_counts = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
            valid_depths = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}
            if color_type not in channel_counts or bit_depth not in valid_depths[color_type] or compression != 0 or filtering != 0 or interlace != 0:
                return False
            row_size = (width * channel_counts[color_type] * bit_depth + 7) // 8
            image_header = (height, row_size)
            seen_header = True
        elif chunk_type == b'IHDR':
            return False
        if chunk_type == b'IDAT':
            seen_data = True
            compressed_data.append(payload)
        elif chunk_type == b'IEND':
            seen_end = length == 0 and seen_data and end == len(data)
            break
        elif chunk_type not in {b'IHDR', b'PLTE', b'IDAT'}:
            return False
        offset = end
    if not (seen_header and seen_data and seen_end and image_header):
        return False
    height, row_size = image_header
    expected_size = height * (row_size + 1)
    if expected_size > MAX_IMAGE_PIXELS * 5:
        return False
    try:
        decoder = zlib.decompressobj()
        decoded = decoder.decompress(b''.join(compressed_data), expected_size + 1)
    except zlib.error:
        return False
    if len(decoded) != expected_size or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        return False
    return all(decoded[row * (row_size + 1)] <= 4 for row in range(height))

def _validate_jpeg(data):
    if not data.startswith(b'\xff\xd8'):
        return False
    offset = 2
    seen_frame = seen_scan = False
    frame_markers = {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf}
    while offset < len(data):
        if data[offset] != 0xff:
            return False
        while offset < len(data) and data[offset] == 0xff:
            offset += 1
        if offset >= len(data):
            return False
        marker = data[offset]
        offset += 1
        if marker == 0xd9:
            return seen_frame and seen_scan and offset == len(data)
        if marker == 0xd8 or marker == 0x00 or 0xd0 <= marker <= 0xd7:
            return False
        if offset + 2 > len(data):
            return False
        length = struct.unpack('>H', data[offset:offset + 2])[0]
        if length < 2 or offset + length > len(data):
            return False
        if marker in frame_markers:
            if length < 8:
                return False
            height, width = struct.unpack('>HH', data[offset + 3:offset + 7])
            if not width or not height or width * height > MAX_IMAGE_PIXELS:
                return False
            seen_frame = True
        offset += length
        if marker == 0xda:
            seen_scan = True
            while offset < len(data):
                if data[offset] != 0xff:
                    offset += 1
                    continue
                marker_start = offset
                offset += 1
                while offset < len(data) and data[offset] == 0xff:
                    offset += 1
                if offset >= len(data):
                    return False
                scan_marker = data[offset]
                if scan_marker == 0x00 or 0xd0 <= scan_marker <= 0xd7:
                    offset += 1
                    continue
                offset = marker_start
                break
    return False

def _validate_webp(data):
    if len(data) < 20 or data[:4] != b'RIFF' or data[8:12] != b'WEBP':
        return False
    if struct.unpack('<I', data[4:8])[0] + 8 != len(data):
        return False
    offset = 12
    has_image = False
    dimensions = None
    while offset + 8 <= len(data):
        chunk_type = data[offset:offset + 4]
        length = struct.unpack('<I', data[offset + 4:offset + 8])[0]
        end = offset + 8 + length + (length & 1)
        if end > len(data) or chunk_type not in {b'VP8 ', b'VP8L', b'VP8X', b'ALPH'}:
            return False
        payload = data[offset + 8:offset + 8 + length]
        if chunk_type == b'VP8 ':
            if length < 10 or payload[3:6] != b'\x9d\x01\x2a':
                return False
            width = struct.unpack('<H', payload[6:8])[0] & 0x3fff
            height = struct.unpack('<H', payload[8:10])[0] & 0x3fff
            dimensions = (width, height)
            has_image = True
        elif chunk_type == b'VP8L':
            if length < 5 or payload[0] != 0x2f:
                return False
            width = 1 + payload[1] + ((payload[2] & 0x3f) << 8)
            height = 1 + (payload[2] >> 6) + (payload[3] << 2) + ((payload[4] & 0x0f) << 10)
            dimensions = (width, height)
            has_image = True
        elif chunk_type == b'VP8X':
            if length != 10:
                return False
            width = 1 + int.from_bytes(payload[4:7], 'little')
            height = 1 + int.from_bytes(payload[7:10], 'little')
            dimensions = (width, height)
        offset = end
    return has_image and dimensions is not None and dimensions[0] > 0 and dimensions[1] > 0 and dimensions[0] * dimensions[1] <= MAX_IMAGE_PIXELS and offset == len(data)

def validate_image_upload(file):
    try:
        extension = file.filename.rsplit('.', 1)[1].lower() if allowed_file(file.filename) else ''
        data = file.stream.read(MAX_UPLOAD_BYTES + 1)
        if not data or len(data) > MAX_UPLOAD_BYTES:
            return None
        validators = {
            'png': (_validate_png, 'image/png'),
            'jpg': (_validate_jpeg, 'image/jpeg'),
            'jpeg': (_validate_jpeg, 'image/jpeg'),
            'webp': (_validate_webp, 'image/webp'),
        }
        if extension not in validators:
            return None
        validator, mime_type = validators[extension]
        if not validator(data):
            return None
        return data, mime_type, '.' + extension
    finally:
        file.close()

def save_image_upload(file):
    if not file or not file.filename:
        return None
    validated = validate_image_upload(file)
    if not validated:
        return None
    data, _mime_type, extension = validated
    filename = uuid.uuid4().hex + extension
    path = os.path.join(UPLOAD_DIR, filename)
    with open(path, 'xb') as destination:
        destination.write(data)
    return filename

@app.context_processor
def inject_context():
    u = current_user()
    db = get_db()
    if u: count=db.execute('SELECT COALESCE(SUM(quantity),0) FROM cart_items WHERE user_id=?',(u['id'],)).fetchone()[0]
    else: count=db.execute('SELECT COALESCE(SUM(quantity),0) FROM cart_items WHERE session_id=?',(session['cart_session'],)).fetchone()[0]
    admin_permissions=admin_permissions_for(u) if request.path.startswith('/admin') else set()
    unread_notification_count=0
    latest_unread_notification_id=0
    if u:
        unread_summary=db.execute(
            'SELECT COUNT(*) unread_count,COALESCE(MAX(id),0) latest_id '
            'FROM notifications WHERE user_id=? AND read_at IS NULL',
            (u['id'],),
        ).fetchone()
        unread_notification_count=unread_summary['unread_count']
        latest_unread_notification_id=unread_summary['latest_id']
    admin_role_label=''
    if u and u['role'] in {'admin','staff'}:
        if u['role']=='admin' and u['admin_role']=='super_admin':
            admin_role_label='Süper Admin'
        else:
            role_row=db.execute(
                'SELECT role_name FROM admin_roles WHERE role_key=?',(u['admin_role'],)
            ).fetchone()
            admin_role_label=role_row['role_name'] if role_row else 'Yetkisiz yönetici'
    notifications={}
    if request.path.startswith('/admin') and admin_permissions:
        notifications={
            'orders':db.execute("SELECT COUNT(*) FROM orders WHERE status IN ('Ödeme Bekleniyor','Ödeme Kontrol Ediliyor')").fetchone()[0],
            'dealers':db.execute("SELECT COUNT(*) FROM users WHERE dealer_status='pending'").fetchone()[0],
            'repairs':db.execute("SELECT COUNT(*) FROM repairs WHERE status NOT IN ('Tamamlandı','İptal Edildi','İptal')").fetchone()[0],
        }
    return {
        'settings':settings(),'user':u,'cart_count':count,
        'csrf_token':session['csrf_token'],'stock_status':stock_status,
        'payment_status_label':payment_status_label,
        'inventory_status_label':inventory_status_label,
        'effective_price':effective_price,
        'dealer_discount_percent':dealer_discount_percent,
        'admin_permissions':admin_permissions,
        'admin_role_label':admin_role_label,
        'admin_notifications':notifications,
        'unread_notification_count':unread_notification_count,
        'latest_unread_notification_id':latest_unread_notification_id,
    }

@app.route('/')
def index():
    db=get_db()
    site_settings=settings()
    products=db.execute(
        'SELECT p.*,c.name category FROM products p LEFT JOIN categories c ON c.id=p.category_id '
        'WHERE p.active=1 ORDER BY p.is_featured DESC,p.id DESC LIMIT 8'
    ).fetchall()
    categories=db.execute(
        'SELECT id,name FROM categories ORDER BY sort_order,name LIMIT 8'
    ).fetchall()
    featured_names=[
        item.strip() for item in site_settings.get('featured_categories','').split(',')
        if item.strip()
    ]
    if featured_names:
        placeholders=','.join('?' for _ in featured_names)
        categories=db.execute(
            'SELECT id,name FROM categories WHERE name IN ({}) ORDER BY sort_order,name'.format(placeholders),
            featured_names,
        ).fetchall()
    return render_template('index.html',products=products,categories=categories)

@app.route('/urunler')
def catalog():
    db=get_db()
    u=current_user()
    category=request.args.get('category','').strip()
    search=request.args.get('q','').strip()
    brand=request.args.get('brand','').strip()
    car_brand=request.args.get('car_brand','').strip()
    car_model=request.args.get('car_model','').strip()
    body_code=request.args.get('body_code','').strip()
    stock_filter=request.args.get('stock','').strip()
    new_filter=request.args.get('new','').strip()
    sort=request.args.get('sort','newest').strip()
    where=['p.active=1']
    params=[]
    uses_dealer_price=bool(u and u['role']=='dealer' and u['dealer_status']=='approved')
    dealer_discount_value=float(dealer_discount_percent(u)) if uses_dealer_price else None
    price_expression=(
        'ROUND(CASE WHEN p.dealer_discount IS NULL '
        'THEN p.price*(100-?)/100 ELSE p.price*(100-p.dealer_discount)/100 END,2)'
        if uses_dealer_price else 'p.price'
    )

    if category:
        if category.isdigit():
            where.append('p.category_id=?')
            params.append(int(category))
        else:
            where.append('c.name=?')
            params.append(category)
    if brand:
        where.append('p.brand=?')
        params.append(brand)
    if search:
        where.append(
            '(p.name LIKE ? OR p.code LIKE ? OR p.stock_code LIKE ? OR p.barcode LIKE ? '
            'OR p.description LIKE ? OR p.specs LIKE ? OR p.brand LIKE ?)'
        )
        params.extend(['%{}%'.format(search)]*7)
    if new_filter:
        if new_filter!='1':
            abort(400)
        where.append('p.is_new=1')
    if car_brand or car_model or body_code:
        compatibility_where=['pc.product_id=p.id',"pc.verification_status='verified'"]
        if car_brand:
            compatibility_where.append('pc.vehicle_brand=?')
            params.append(car_brand)
        if car_model:
            compatibility_where.append('pc.vehicle_model=?')
            params.append(car_model)
        if body_code:
            compatibility_where.append('pc.body_code=?')
            params.append(body_code)
        where.append('EXISTS (SELECT 1 FROM product_compatibility pc WHERE {})'.format(' AND '.join(compatibility_where)))

    for parameter,operator in (('min_price','>='),('max_price','<=')):
        value=request.args.get(parameter,'').strip()
        if value:
            try:
                amount=Decimal(value)
            except InvalidOperation:
                abort(400)
            if not amount.is_finite() or amount<0:
                abort(400)
            where.append('{} {} ?'.format(price_expression,operator))
            if uses_dealer_price:
                params.append(dealer_discount_value)
            params.append(float(amount))
    minimum=request.args.get('min_price','').strip()
    maximum=request.args.get('max_price','').strip()
    if minimum and maximum and Decimal(minimum)>Decimal(maximum):
        abort(400)
    if stock_filter=='in_stock':
        where.append('p.stock>0')
    elif stock_filter=='low_stock':
        where.append('p.stock>0 AND p.stock<=p.min_stock')
    elif stock_filter=='out_of_stock':
        where.append('p.stock<=0')
    elif stock_filter:
        abort(400)

    order_by={
        'newest':'CASE WHEN p.created_at IS NULL THEN 1 ELSE 0 END,p.created_at DESC,p.id DESC',
        'price_asc':'{} ASC,p.id DESC'.format(price_expression),
        'price_desc':'{} DESC,p.id DESC'.format(price_expression),
        'best_selling':(
            '(SELECT COALESCE(SUM(oi.quantity),0) FROM order_items oi '
            'JOIN orders o ON o.id=oi.order_id WHERE oi.product_id=p.id AND o.status<>\'İptal Edildi\') DESC,p.id DESC'
        ),
    }
    if sort not in order_by:
        abort(400)
    if uses_dealer_price and sort in {'price_asc','price_desc'}:
        params.append(dealer_discount_value)
    sql=(
        'SELECT p.*,c.name category FROM products p '
        'LEFT JOIN categories c ON c.id=p.category_id WHERE {} ORDER BY {}'
    ).format(' AND '.join(where),order_by[sort])
    products=db.execute(sql,params).fetchall()
    categories=db.execute('SELECT * FROM categories ORDER BY sort_order,name').fetchall()
    brands=db.execute(
        'SELECT DISTINCT brand FROM products WHERE active=1 AND brand IS NOT NULL AND brand<>"" ORDER BY brand'
    ).fetchall()
    vehicle_brands=db.execute(
        'SELECT DISTINCT pc.vehicle_brand FROM product_compatibility pc '
        "JOIN products p ON p.id=pc.product_id WHERE p.active=1 AND pc.verification_status='verified' "
        'ORDER BY pc.vehicle_brand'
    ).fetchall()
    vehicle_models=[]
    vehicle_bodies=[]
    if car_brand:
        vehicle_models=db.execute(
            'SELECT DISTINCT pc.vehicle_model FROM product_compatibility pc JOIN products p ON p.id=pc.product_id '
            "WHERE p.active=1 AND pc.verification_status='verified' AND pc.vehicle_brand=? "
            'ORDER BY pc.vehicle_model',(car_brand,)
        ).fetchall()
        if car_model:
            vehicle_bodies=db.execute(
                'SELECT DISTINCT pc.body_code FROM product_compatibility pc JOIN products p ON p.id=pc.product_id '
                "WHERE p.active=1 AND pc.verification_status='verified' AND pc.vehicle_brand=? "
                'AND pc.vehicle_model=? AND pc.body_code IS NOT NULL '
                'ORDER BY pc.body_code',(car_brand,car_model)
            ).fetchall()
    return render_template(
        'catalog.html',products=products,categories=categories,brands=brands,
        vehicle_brands=vehicle_brands,vehicle_models=vehicle_models,vehicle_bodies=vehicle_bodies,
        selected_category=category,selected_brand=brand,selected_car_brand=car_brand,
        selected_car_model=car_model,selected_body_code=body_code,
        selected_stock=stock_filter,selected_new=new_filter,selected_sort=sort,user=u,
    )

@app.route('/urun/<int:product_id>')
def product_detail(product_id):
    db=get_db()
    product=db.execute(
        'SELECT p.*,c.name category FROM products p LEFT JOIN categories c ON c.id=p.category_id '
        'WHERE p.id=? AND p.active=1',(product_id,)
    ).fetchone()
    if not product:
        return redirect(url_for('catalog'))
    gallery=db.execute(
        'SELECT * FROM product_images WHERE product_id=? ORDER BY is_primary DESC,sort_order,id',(product_id,)
    ).fetchall()
    if not gallery and product['image']:
        gallery=[{'id':None,'image_path':product['image'],'is_primary':1,'sort_order':0}]
    compatibility=db.execute(
        'SELECT * FROM product_compatibility WHERE product_id=? '
        "AND verification_status='verified' "
        'ORDER BY vehicle_brand,vehicle_model,year_from,body_code',(product_id,)
    ).fetchall()
    return render_template(
        'product.html',p=product,gallery=gallery,compatibility=compatibility,
        user=current_user(),
    )

@app.route('/hizmetler')
def services(): return render_template('services.html')

@app.route('/hakkimizda')
def about(): return render_template('about.html')

@app.route('/iletisim')
def contact(): return render_template('contact.html')

@app.route('/gizlilik')
def privacy_page():
    return render_template(
        'info_page.html',title='Gizlilik Politikası',
        body=settings().get('privacy_text',''),
    )

@app.route('/kullanim-kosullari')
def terms_page():
    return render_template(
        'info_page.html',title='Mesafeli Satış ve Kullanım Koşulları',
        body=settings().get('terms_text',''),
    )

@app.route('/kargo-ve-garanti')
def shipping_warranty_page():
    return render_template(
        'info_page.html',title='Kargo, Garanti ve İade',
        body='\n\n'.join(
            text for text in (
                settings().get('shipping_text',''),
                settings().get('warranty_text',''),
            ) if text
        ),
    )

@app.route('/register',methods=['GET','POST'])
def register():
    if request.method=='POST':
        db=get_db(); name=request.form['name']; email=request.form['email'].lower().strip(); password=request.form['password']; dealer=request.form.get('dealer')=='on'
        if db.execute('SELECT id FROM users WHERE email=?',(email,)).fetchone():
            flash('Bu e-posta adresi zaten kayıtlı.','error'); return redirect(url_for('register'))
        fields=(name,email,generate_password_hash(password),'dealer' if dealer else 'customer',request.form.get('phone'),request.form.get('company'),request.form.get('city'),request.form.get('tax_number'),request.form.get('tax_office'),request.form.get('address'), 'pending' if dealer else 'none')
        cur=db.execute('INSERT INTO users(name,email,password,role,phone,company,city,tax_number,tax_office,address,dealer_status,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',fields+(datetime.now().astimezone().isoformat(timespec='seconds'),))
        db.commit(); session['user_id']=cur.lastrowid
        flash('Bayi başvurunuz yönetici onayına gönderildi.' if dealer else 'Hesabınız oluşturuldu.','success')
        return redirect(url_for('index'))
    return render_template('register.html')

@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        remote_addr = request.remote_addr or 'unknown'
        now = time.monotonic()
        with LOGIN_ATTEMPTS_LOCK:
            for address, (_, expires_at) in list(LOGIN_ATTEMPTS.items()):
                if expires_at <= now:
                    LOGIN_ATTEMPTS.pop(address, None)
            attempts = LOGIN_ATTEMPTS.get(remote_addr)
            if attempts and attempts[0] >= LOGIN_ATTEMPT_LIMIT:
                flash('Giriş başarısız. Lütfen daha sonra tekrar deneyin.', 'error')
                return render_template('login.html'), 429
            if not attempts and len(LOGIN_ATTEMPTS) >= MAX_TRACKED_LOGIN_IPS:
                flash('Giriş başarısız. Lütfen daha sonra tekrar deneyin.', 'error')
                return render_template('login.html'), 429
        email = request.form.get('email', '').lower().strip()
        password = request.form.get('password', '')
        u=get_db().execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
        if u and check_password_hash(u['password'],password) and u['active']:
            session.clear()
            session['user_id']=u['id']
            session['cart_session']=uuid.uuid4().hex
            session['csrf_token']=secrets.token_urlsafe(32)
            session.permanent=True
            with LOGIN_ATTEMPTS_LOCK:
                LOGIN_ATTEMPTS.pop(remote_addr, None)
            if u['role'] in {'admin','staff'}:
                next_url=request.form.get('next','')
                if next_url.startswith('/admin') and not next_url.startswith('//') and '\\' not in next_url:
                    destination=next_url
                else:
                    destination=url_for('admin')
            else:
                destination=url_for('account')
            flash('Giriş başarılı.','success')
            return redirect(destination)
        with LOGIN_ATTEMPTS_LOCK:
            attempts = LOGIN_ATTEMPTS.get(remote_addr)
            if not attempts or attempts[1] <= now:
                LOGIN_ATTEMPTS[remote_addr] = (1, now + LOGIN_WINDOW_SECONDS)
            else:
                LOGIN_ATTEMPTS[remote_addr] = (attempts[0] + 1, attempts[1])
        flash('E-posta veya şifre hatalı.','error')
    return render_template('login.html')

@app.route('/logout')
def logout(): session.pop('user_id',None); return redirect(url_for('index'))

@app.route('/hesabim')
@login_required
def account():
    u=current_user(); db=get_db(); orders=db.execute('SELECT * FROM orders WHERE user_id=? ORDER BY id DESC',(u['id'],)).fetchall()
    return render_template('account.html',u=u,orders=orders)

@app.route('/bildirimler')
@login_required
def notification_list():
    u=current_user()
    rows=get_db().execute(
        'SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 200',
        (u['id'],),
    ).fetchall()
    return render_template('notifications.html',notifications=rows)

@app.route('/api/bildirimler/ozet')
@login_required
def notification_summary():
    u=current_user()
    latest=get_db().execute(
        'SELECT id,title,message,created_at FROM notifications '
        'WHERE user_id=? AND read_at IS NULL ORDER BY id DESC LIMIT 1',
        (u['id'],),
    ).fetchone()
    count=get_db().execute(
        'SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL',
        (u['id'],),
    ).fetchone()[0]
    return jsonify(
        unread_count=count,
        latest_notification=dict(latest) if latest else None,
    )

@app.route('/bildirimler/tumunu-oku',methods=['POST'])
@login_required
def mark_all_notifications_read():
    u=current_user()
    get_db().execute(
        'UPDATE notifications SET read_at=CURRENT_TIMESTAMP WHERE user_id=? AND read_at IS NULL',
        (u['id'],),
    )
    get_db().commit()
    return redirect(url_for('notification_list'))

@app.route('/bildirimler/<int:notification_id>',methods=['POST'])
@login_required
def handle_notification(notification_id):
    u=current_user()
    db=get_db()
    notification=db.execute(
        'SELECT * FROM notifications WHERE id=? AND user_id=?',
        (notification_id,u['id']),
    ).fetchone()
    if not notification:
        abort(404)
    db.execute(
        'UPDATE notifications SET read_at=COALESCE(read_at,CURRENT_TIMESTAMP) WHERE id=? AND user_id=?',
        (notification_id,u['id']),
    )
    db.commit()
    if request.form.get('action')=='open':
        target=notification['target_url']
        parsed=urlparse(target)
        if target.startswith('/') and not target.startswith('//') and not parsed.netloc:
            return redirect(target)
    return redirect(url_for('notification_list'))

@app.route('/cart')
def cart():
    u=current_user(); db=get_db()
    where='user_id=?' if u else 'session_id=?'; val=u['id'] if u else session['cart_session']
    rows=db.execute('SELECT ci.*,p.name,p.price,p.code,p.image,p.stock,p.min_stock,p.active,p.dealer_discount,c.name category FROM cart_items ci JOIN products p ON p.id=ci.product_id LEFT JOIN categories c ON c.id=p.category_id WHERE ci.'+where,(val,)).fetchall()
    total=sum(effective_price(r,u)*r['quantity'] for r in rows)
    checkout_key=session.setdefault('checkout_idempotency_key',secrets.token_urlsafe(32))
    return render_template('cart.html',rows=rows,total=total,effective_price=effective_price,stock_status=stock_status,idempotency_key=checkout_key)

@app.route('/cart/add/<int:product_id>',methods=['POST'])
def add_cart(product_id):
    db=get_db(); u=current_user(); key='user_id' if u else 'session_id'; val=u['id'] if u else session['cart_session']
    try:
        quantity=int(request.form.get('quantity','1'))
    except ValueError:
        abort(400)
    if quantity<1 or quantity>1_000_000:
        abort(400)
    product=db.execute('SELECT id,stock FROM products WHERE id=? AND active=1 AND stock>0',(product_id,)).fetchone()
    if not product:
        abort(404)
    existing=db.execute('SELECT id,quantity FROM cart_items WHERE '+key+'=? AND product_id=?',(val,product_id)).fetchone()
    if quantity+(existing['quantity'] if existing else 0)>product['stock']:
        flash('Sepetteki adet mevcut stok miktarını aşıyor.','error')
        return redirect(request.referrer or url_for('catalog'))
    if existing: db.execute('UPDATE cart_items SET quantity=quantity+? WHERE id=?',(quantity,existing['id']))
    else:
        if u: db.execute('INSERT INTO cart_items(user_id,product_id,quantity) VALUES (?,?,?)',(u['id'],product_id,quantity))
        else: db.execute('INSERT INTO cart_items(session_id,product_id,quantity) VALUES (?,?,?)',(session['cart_session'],product_id,quantity))
    db.commit(); rotate_checkout_key(); flash('Ürün sepete eklendi.','success'); return redirect(request.referrer or url_for('catalog'))

@app.route('/cart/update/<int:item_id>',methods=['POST'])
def update_cart(item_id):
    db=get_db(); u=current_user(); key='user_id' if u else 'session_id'; val=u['id'] if u else session['cart_session']
    try:
        qty=max(1,int(request.form.get('quantity',1)))
    except (TypeError, ValueError):
        abort(400)
    cur=db.execute('UPDATE cart_items SET quantity=? WHERE id=? AND '+key+'=?',(qty,item_id,val))
    if cur.rowcount == 0:
        abort(404)
    db.commit(); rotate_checkout_key(); return redirect(url_for('cart'))

@app.route('/cart/remove/<int:item_id>',methods=['POST'])
def remove_cart(item_id):
    db=get_db(); u=current_user(); key='user_id' if u else 'session_id'; val=u['id'] if u else session['cart_session']
    cur=db.execute('DELETE FROM cart_items WHERE id=? AND '+key+'=?',(item_id,val))
    if cur.rowcount == 0:
        abort(404)
    db.commit(); rotate_checkout_key(); return redirect(url_for('cart'))

@app.route('/siparis/olustur',methods=['POST'])
def create_order():
    db=get_db()
    u=current_user()
    user_id=u['id'] if u else None
    cart_session_id=session['cart_session']
    idempotency_key=request.form.get('idempotency_key') or request.headers.get('Idempotency-Key')
    if not idempotency_key or len(idempotency_key)>128:
        abort(400)
    cart_column='user_id' if u else 'session_id'
    cart_owner=user_id if u else cart_session_id
    try:
        db.execute('BEGIN IMMEDIATE')
        previous=db.execute('SELECT * FROM orders WHERE idempotency_key=?',(idempotency_key,)).fetchone()
        if previous:
            same_owner=previous['user_id']==user_id and (
                user_id is not None or previous['cart_session_id']==cart_session_id
            )
            if not same_owner:
                abort(409)
            db.commit()
            session.pop('checkout_idempotency_key',None)
            return redirect(url_for('order_confirmation',order_no=previous['order_no']))

        rows=db.execute(
            'SELECT ci.product_id,ci.quantity,p.name,p.code,p.stock_code,p.price,p.dealer_discount,p.stock,p.active '
            'FROM cart_items ci JOIN products p ON p.id=ci.product_id '
            'WHERE ci.'+cart_column+'=? ORDER BY p.id',
            (cart_owner,),
        ).fetchall()
        if not rows:
            db.rollback()
            flash('Sepetiniz boş.','error')
            return redirect(url_for('cart'))
        if any(not row['active'] for row in rows):
            db.rollback()
            flash('Sepetinizde satışa kapalı ürün var. Lütfen ürünü kaldırıp tekrar deneyin.','error')
            return redirect(url_for('cart'))
        if any(row['quantity']<=0 or row['stock']<row['quantity'] for row in rows):
            db.rollback()
            flash('Sepetinizde yeterli stokta olmayan ürün var. Sepeti güncelleyip tekrar deneyin.','error')
            return redirect(url_for('cart'))

        subtotal=Decimal('0.00')
        total=Decimal('0.00')
        item_snapshots=[]
        for row in rows:
            discount=dealer_discount_percent(u,row)
            list_price=Decimal(str(row['price'] or 0)).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
            unit_price=(list_price*(Decimal('100')-discount)/Decimal('100')).quantize(
                Decimal('0.01'),rounding=ROUND_HALF_UP
            )
            subtotal += list_price*row['quantity']
            total += unit_price*row['quantity']
            item_snapshots.append((row,list_price,unit_price,discount))

        order_no='BFS-'+uuid.uuid4().hex.upper()
        cursor=db.execute(
            'INSERT INTO orders(order_no,user_id,cart_session_id,idempotency_key,name,phone,city,address,subtotal,discount_total,total,status,payment_status,stock_state,customer_note,buyer_type) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (
                order_no,user_id,cart_session_id,idempotency_key,
                request.form['name'],request.form['phone'],request.form['city'],request.form['address'],
                float(subtotal),float(subtotal-total),float(total),'Ödeme Bekleniyor','pending','deducted',
                request.form.get('customer_note','').strip()[:1000],
                'dealer' if u and u['role']=='dealer' and u['dealer_status']=='approved' else 'customer',
            ),
        )
        order_id=cursor.lastrowid
        for row,list_price,unit_price,discount in item_snapshots:
            stock_before=row['stock']
            stock_after=stock_before-row['quantity']
            updated=db.execute(
                'UPDATE products SET stock=stock-? WHERE id=? AND active=1 AND stock>=?',
                (row['quantity'],row['product_id'],row['quantity']),
            )
            if updated.rowcount!=1:
                raise ValueError('Stock changed while creating the order.')
            db.execute(
                'INSERT INTO order_items(order_id,product_id,quantity,unit_price,name,product_code,list_unit_price,discount_percent) '
                'VALUES (?,?,?,?,?,?,?,?)',
                (
                    order_id,row['product_id'],row['quantity'],float(unit_price),row['name'],
                    row['stock_code'] or row['code'],float(list_price),float(discount),
                ),
            )
            record_stock_movement(
                db,row['product_id'],row['name'],row['stock_code'] or row['code'],
                'order_deduction',-row['quantity'],stock_before,stock_after,
                actor_user_id=user_id,order_id=order_id,notes='Sipariş oluşturuldu',
            )
        db.execute(
            'INSERT INTO order_status_history(order_id,actor_user_id,from_status,to_status,note) VALUES (?,?,?,?,?)',
            (order_id,user_id,None,'Ödeme Bekleniyor','Sipariş oluşturuldu'),
        )
        notify_admins(
            db,'orders','order_created','order',order_id,
            'Yeni sipariş: {}'.format(order_no),
            '{} tarafından yeni sipariş oluşturuldu.'.format(request.form['name']),
            url_for('admin_order_detail',order_id=order_id),
        )
        if user_id is not None:
            create_notification(
                db,user_id,'order_created','order',order_id,
                'Siparişiniz alındı: {}'.format(order_no),
                'Siparişiniz alındı ve ödeme kontrolü bekliyor.',
                url_for('order_confirmation',order_no=order_no),
            )
        db.execute('DELETE FROM cart_items WHERE '+cart_column+'=?',(cart_owner,))
        db.commit()
        session.pop('checkout_idempotency_key',None)
        return redirect(url_for('order_confirmation',order_no=order_no))
    except Exception:
        db.rollback()
        raise

def record_stock_movement(db,product_id,product_name,product_code,movement_type,quantity_delta,stock_before,stock_after,actor_user_id=None,order_id=None,notes=None):
    db.execute(
        'INSERT INTO stock_movements(product_id,order_id,actor_user_id,product_name,product_code,movement_type,quantity_delta,stock_before,stock_after,notes) '
        'VALUES (?,?,?,?,?,?,?,?,?,?)',
        (product_id,order_id,actor_user_id,product_name,product_code,movement_type,quantity_delta,stock_before,stock_after,notes),
    )

def cancel_order_record(db,order,reason,actor_user_id,is_admin):
    stock_state=order['stock_state']
    if stock_state=='deducted':
        items=db.execute(
            'SELECT product_id,SUM(quantity) quantity,MAX(name) name,MAX(product_code) product_code '
            'FROM order_items WHERE order_id=? GROUP BY product_id',
            (order['id'],),
        ).fetchall()
        for item in items:
            product=db.execute(
                'SELECT stock,stock_code,code,name FROM products WHERE id=?',
                (item['product_id'],),
            ).fetchone()
            if not product:
                return 'Ürün kaydı bulunamadı; stok iadesi güvenli biçimde yapılamadığı için iptal durduruldu.'
            before=product['stock']
            after=before+item['quantity']
            db.execute('UPDATE products SET stock=? WHERE id=?',(after,item['product_id']))
            record_stock_movement(
                db,item['product_id'],product['name'],product['stock_code'] or product['code'] or item['product_code'],
                'order_return',item['quantity'],before,after,
                actor_user_id=actor_user_id,order_id=order['id'],notes=reason,
            )
        stock_state='returned'

    payment_status='refund_required' if order['payment_status']=='approved' else 'cancelled'
    db.execute(
        "UPDATE orders SET status='İptal Edildi',payment_status=?,stock_state=?,cancel_reason=? WHERE id=?",
        (payment_status,stock_state,reason,order['id']),
    )
    db.execute(
        'INSERT INTO order_status_history(order_id,actor_user_id,from_status,to_status,note) VALUES (?,?,?,?,?)',
        (order['id'],actor_user_id,order['status'],'İptal Edildi',reason),
    )
    if is_admin:
        record_admin_audit(
            db,'order_status_changed','order',order['id'],
            {'status':order['status'],'payment_status':order['payment_status'],'stock_state':order['stock_state']},
            {'status':'İptal Edildi','payment_status':payment_status,'stock_state':stock_state,'cancel_reason':reason},
        )
    else:
        notify_admins(
            db,'orders','order_cancelled','order',order['id'],
            'Sipariş iptal edildi: {}'.format(order['order_no']),
            'Sipariş müşteri tarafından iptal edildi. Neden: {}'.format(reason),
            url_for('admin_order_detail',order_id=order['id']),
        )
    notify_order_customer(
        db,order,'order_cancelled',
        'Siparişiniz iptal edildi. Neden: {}'.format(reason),
    )
    return None

@app.route('/siparis/<order_no>')
def order_confirmation(order_no):
    db=get_db(); u=current_user(); o=db.execute('SELECT * FROM orders WHERE order_no=?',(order_no,)).fetchone()
    if not o:
        return redirect(url_for('index'))
    is_admin=bool(u and u['role']=='admin')
    if o['user_id'] is not None:
        authorized=bool(u and (o['user_id']==u['id'] or is_admin))
    else:
        authorized=is_admin or bool(
            session.get('cart_session') and session.get('cart_session')==o['cart_session_id']
        )
    if not authorized:
        return redirect(url_for('index'))
    items=db.execute('SELECT * FROM order_items WHERE order_id=?',(o['id'],)).fetchall()
    history=db.execute(
        'SELECT from_status,to_status,note,created_at FROM order_status_history '
        'WHERE order_id=? ORDER BY id',(o['id'],),
    ).fetchall()
    can_cancel=bool(
        not is_admin and o['status'] in CUSTOMER_ORDER_CANCELLABLE_STATUSES
        and (o['user_id']==(u['id'] if u else None) or (u is None and o['cart_session_id']==session.get('cart_session')))
    )
    return render_template(
        'order_confirmation.html',o=o,items=items,history=history,
        can_cancel_order=can_cancel,
    )

@app.route('/siparis/<order_no>/iptal',methods=['POST'])
def cancel_customer_order(order_no):
    db=get_db()
    u=current_user()
    reason=request.form.get('cancellation_reason','').strip()
    if not reason or len(reason)>1000:
        flash('Sipariş iptali için en fazla 1000 karakterlik bir neden girilmelidir.','error')
        return redirect(url_for('order_confirmation',order_no=order_no))
    try:
        db.execute('BEGIN IMMEDIATE')
        order=db.execute('SELECT * FROM orders WHERE order_no=?',(order_no,)).fetchone()
        if not order:
            abort(404)
        if order['user_id'] is not None:
            authorized=bool(u and order['user_id']==u['id'])
        else:
            authorized=bool(
                u is None and session.get('cart_session')
                and session.get('cart_session')==order['cart_session_id']
            )
        if not authorized:
            abort(404)
        if order['status'] in ORDER_TERMINAL_STATUSES:
            db.rollback()
            flash('İptal edilmiş sipariş yeniden değiştirilemez.','error')
            return redirect(url_for('order_confirmation',order_no=order_no))
        if order['status'] not in CUSTOMER_ORDER_CANCELLABLE_STATUSES:
            db.rollback()
            flash('Sipariş bu aşamada müşteri tarafından iptal edilemez.','error')
            return redirect(url_for('order_confirmation',order_no=order_no))
        error=cancel_order_record(
            db,order,reason,u['id'] if u else None,is_admin=False,
        )
        if error:
            db.rollback()
            flash(error,'error')
            return redirect(url_for('order_confirmation',order_no=order_no))
        db.commit()
    except Exception:
        db.rollback()
        raise
    flash('Sipariş iptal edildi.','success')
    return redirect(url_for('order_confirmation',order_no=order_no))

@app.route('/siparis-takip')
@login_required
def order_tracking():
    u=current_user(); orders=get_db().execute('SELECT * FROM orders WHERE user_id=? ORDER BY id DESC',(u['id'],)).fetchall()
    return render_template('order_tracking.html',orders=orders)

@app.route('/tamir-talebi',methods=['GET','POST'])
def repair_request():
    if request.method=='POST':
        fields={
            'name':request.form.get('name','').strip()[:120],
            'phone':request.form.get('phone','').strip()[:40],
            'brand':request.form.get('brand','').strip()[:100],
            'model':request.form.get('model','').strip()[:100],
            'model_year':request.form.get('model_year','').strip()[:20],
            'repair_type':request.form.get('repair_type','Far').strip()[:50],
            'issue':request.form.get('issue','').strip()[:4000],
            'preference':request.form.get('preference','Telefon').strip()[:40],
        }
        if not all(fields[key] for key in ('name','phone','brand','model','issue')):
            flash('Ad, telefon, araç bilgileri ve sorun açıklaması gereklidir.','error')
            return redirect(url_for('repair_request'))
        photo=''
        file=request.files.get('photo')
        if file and file.filename:
            photo=save_image_upload(file)
            if not photo:
                flash('Yalnızca geçerli, 5 MB altı PNG, JPEG veya WebP görseli yükleyebilirsiniz.', 'error')
                return redirect(url_for('repair_request'))
        db=get_db()
        token=secrets.token_urlsafe(32)
        ticket_no='TMR-'+uuid.uuid4().hex[:12].upper()
        u=current_user()
        try:
            db.execute('BEGIN IMMEDIATE')
            cursor=db.execute(
                'INSERT INTO repairs(name,phone,brand,model,model_year,repair_type,issue,preference,photo,user_id,ticket_no,tracking_hash,status,updated_at) '
                'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)',
                (
                    fields['name'],fields['phone'],fields['brand'],fields['model'],
                    fields['model_year'],fields['repair_type'],fields['issue'],fields['preference'],
                    photo,u['id'] if u else None,ticket_no,
                    hashlib.sha256(token.encode('utf-8')).hexdigest(),'Yeni Talep',
                ),
            )
            repair_id=cursor.lastrowid
            db.execute(
                'INSERT INTO repair_status_history(repair_id,actor_user_id,from_status,to_status,note) VALUES (?,?,?,?,?)',
                (repair_id,u['id'] if u else None,None,'Yeni Talep','Müşteri talebi oluşturdu'),
            )
            notify_admins(
                db,'repairs','repair_created','repair',repair_id,
                'Yeni tamir talebi: {}'.format(ticket_no),
                '{} yeni bir tamir talebi oluşturdu.'.format(fields['name']),
                url_for('admin_repair_detail',repair_id=repair_id),
            )
            if u:
                notify_repair_customer(
                    db,{'id':repair_id,'user_id':u['id'],'ticket_no':ticket_no},
                    'repair_created','Tamir talebiniz alındı.',
                )
            db.commit()
        except Exception:
            db.rollback()
            if photo:
                try:
                    os.remove(os.path.join(UPLOAD_DIR,photo))
                except FileNotFoundError:
                    pass
            raise
        flash('Tamir talebiniz oluşturuldu. Takip bağlantısını saklayın.','success')
        return redirect(url_for('repair_tracking',token=token))
    return render_template('repair.html')

@app.route('/tamir-takip/<token>')
def repair_tracking(token):
    if not token or len(token)>100:
        abort(404)
    tracking_hash=hashlib.sha256(token.encode('utf-8')).hexdigest()
    repair=get_db().execute(
        'SELECT id,ticket_no,status,created_at,updated_at,cancel_reason FROM repairs WHERE tracking_hash=?',
        (tracking_hash,),
    ).fetchone()
    if not repair:
        abort(404)
    history=get_db().execute(
        'SELECT from_status,to_status,created_at FROM repair_status_history '
        'WHERE repair_id=(SELECT id FROM repairs WHERE tracking_hash=?) ORDER BY id',
        (tracking_hash,),
    ).fetchall()
    return render_template(
        'repair_tracking.html',repair=repair,history=history,
        can_cancel_repair=repair['status'] in CUSTOMER_REPAIR_CANCELLABLE_STATUSES,
        cancel_url=url_for('cancel_repair_by_token',token=token),
    )

def cancel_customer_repair_record(db,repair,reason,actor_user_id):
    if repair['status'] in REPAIR_TERMINAL_STATUSES:
        return 'İptal edilmiş tamir talebi yeniden değiştirilemez.'
    if repair['status'] not in CUSTOMER_REPAIR_CANCELLABLE_STATUSES:
        return 'Tamir talebi bu aşamada müşteri tarafından iptal edilemez.'
    db.execute(
        "UPDATE repairs SET status='İptal Edildi',cancel_reason=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (reason,repair['id']),
    )
    db.execute(
        'INSERT INTO repair_status_history(repair_id,actor_user_id,from_status,to_status,note) VALUES (?,?,?,?,?)',
        (repair['id'],actor_user_id,repair['status'],'İptal Edildi',reason),
    )
    notify_admins(
        db,'repairs','repair_cancelled','repair',repair['id'],
        'Tamir talebi iptal edildi: {}'.format(repair['ticket_no'] or repair['id']),
        'Tamir talebi müşteri tarafından iptal edildi. Neden: {}'.format(reason),
        url_for('admin_repair_detail',repair_id=repair['id']),
    )
    notify_repair_customer(
        db,repair,'repair_cancelled',
        'Tamir talebiniz iptal edildi. Neden: {}'.format(reason),
    )
    return None

@app.route('/tamir-takip/<token>/iptal',methods=['POST'])
def cancel_repair_by_token(token):
    if not token or len(token)>100:
        abort(404)
    tracking_hash=hashlib.sha256(token.encode('utf-8')).hexdigest()
    reason=request.form.get('cancellation_reason','').strip()
    if not reason or len(reason)>1000:
        flash('Tamir talebi iptali için en fazla 1000 karakterlik bir neden girilmelidir.','error')
        return redirect(url_for('repair_tracking',token=token))
    db=get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        repair=db.execute(
            'SELECT * FROM repairs WHERE tracking_hash=?',(tracking_hash,),
        ).fetchone()
        if not repair:
            abort(404)
        error=cancel_customer_repair_record(db,repair,reason,None)
        if error:
            db.rollback()
            flash(error,'error')
            return redirect(url_for('repair_tracking',token=token))
        db.commit()
    except Exception:
        db.rollback()
        raise
    flash('Tamir talebi iptal edildi.','success')
    return redirect(url_for('repair_tracking',token=token))

@app.route('/hesabim/tamir/<int:repair_id>')
@login_required
def repair_account_detail(repair_id):
    u=current_user()
    db=get_db()
    repair=db.execute(
        'SELECT * FROM repairs WHERE id=? AND user_id=?',(repair_id,u['id']),
    ).fetchone()
    if not repair:
        abort(404)
    history=db.execute(
        'SELECT from_status,to_status,note,created_at FROM repair_status_history '
        'WHERE repair_id=? ORDER BY id',(repair_id,),
    ).fetchall()
    return render_template(
        'repair_account_detail.html',repair=repair,history=history,
        can_cancel_repair=repair['status'] in CUSTOMER_REPAIR_CANCELLABLE_STATUSES,
    )

@app.route('/hesabim/tamir/<int:repair_id>/iptal',methods=['POST'])
@login_required
def cancel_account_repair(repair_id):
    u=current_user()
    reason=request.form.get('cancellation_reason','').strip()
    if not reason or len(reason)>1000:
        flash('Tamir talebi iptali için en fazla 1000 karakterlik bir neden girilmelidir.','error')
        return redirect(url_for('repair_account_detail',repair_id=repair_id))
    db=get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        repair=db.execute(
            'SELECT * FROM repairs WHERE id=? AND user_id=?',(repair_id,u['id']),
        ).fetchone()
        if not repair:
            abort(404)
        error=cancel_customer_repair_record(db,repair,reason,u['id'])
        if error:
            db.rollback()
            flash(error,'error')
            return redirect(url_for('repair_account_detail',repair_id=repair_id))
        db.commit()
    except Exception:
        db.rollback()
        raise
    flash('Tamir talebi iptal edildi.','success')
    return redirect(url_for('repair_account_detail',repair_id=repair_id))

@app.route('/admin')
@admin_required
def admin():
    db=get_db()
    sales_filter="status!='İptal Edildi'"
    data={
        'sales_total':db.execute(
            'SELECT COALESCE(SUM(total),0) FROM orders WHERE '+sales_filter
        ).fetchone()[0],
        'sales_today':db.execute(
            "SELECT COALESCE(SUM(total),0) FROM orders WHERE "+sales_filter+
            " AND date(created_at,'localtime')=date('now','localtime')"
        ).fetchone()[0],
        'sales_month':db.execute(
            "SELECT COALESCE(SUM(total),0) FROM orders WHERE "+sales_filter+
            " AND strftime('%Y-%m',created_at,'localtime')=strftime('%Y-%m','now','localtime')"
        ).fetchone()[0],
        'orders':db.execute('SELECT COUNT(*) FROM orders').fetchone()[0],
        'pending':db.execute(
            "SELECT COUNT(*) FROM orders WHERE status IN ('Ödeme Bekleniyor','Ödeme Kontrol Ediliyor')"
        ).fetchone()[0],
        'preparing':db.execute("SELECT COUNT(*) FROM orders WHERE status='Hazırlanıyor'").fetchone()[0],
        'completed':db.execute("SELECT COUNT(*) FROM orders WHERE status='Tamamlandı'").fetchone()[0],
        'cancelled':db.execute("SELECT COUNT(*) FROM orders WHERE status='İptal Edildi'").fetchone()[0],
        'products':db.execute('SELECT COUNT(*) FROM products WHERE active=1').fetchone()[0],
        'lowstock':db.execute(
            'SELECT COUNT(*) FROM products WHERE active=1 AND stock>0 AND stock<=COALESCE(min_stock,0)'
        ).fetchone()[0],
        'outofstock':db.execute('SELECT COUNT(*) FROM products WHERE active=1 AND stock<=0').fetchone()[0],
        'customers':db.execute("SELECT COUNT(*) FROM users WHERE role='customer' AND active=1").fetchone()[0],
        'applications':db.execute("SELECT COUNT(*) FROM users WHERE dealer_status='pending'").fetchone()[0],
        'repairs':db.execute(
            "SELECT COUNT(*) FROM repairs WHERE status NOT IN ('Tamamlandı','İptal Edildi','İptal')"
        ).fetchone()[0],
    }

    daily_rows=db.execute(
        "SELECT strftime('%H',created_at,'localtime') period,COALESCE(SUM(total),0) amount "
        'FROM orders WHERE '+sales_filter+
        " AND date(created_at,'localtime')=date('now','localtime') GROUP BY period"
    ).fetchall()
    daily_map={int(row['period']):row['amount'] for row in daily_rows if row['period'] is not None}
    daily_sales=[{'label':'{:02d}:00'.format(hour),'value':daily_map.get(hour,0)} for hour in range(24)]

    today=datetime.now().astimezone().date()
    weekly_rows=db.execute(
        "SELECT date(created_at,'localtime') period,COALESCE(SUM(total),0) amount "
        'FROM orders WHERE '+sales_filter+
        " AND date(created_at,'localtime')>=date('now','localtime','-6 day') GROUP BY period"
    ).fetchall()
    weekly_map={row['period']:row['amount'] for row in weekly_rows}
    weekly_sales=[]
    for offset in range(6,-1,-1):
        day=today-timedelta(days=offset)
        key=day.isoformat()
        weekly_sales.append({'label':day.strftime('%d.%m'),'value':weekly_map.get(key,0)})

    monthly_rows=db.execute(
        "SELECT strftime('%Y-%m',created_at,'localtime') period,COALESCE(SUM(total),0) amount "
        'FROM orders WHERE '+sales_filter+
        " AND strftime('%Y-%m',created_at,'localtime')>=strftime('%Y-%m','now','localtime','-11 month') "
        'GROUP BY period'
    ).fetchall()
    monthly_map={row['period']:row['amount'] for row in monthly_rows}
    month_index=today.year*12+today.month-1
    monthly_sales=[]
    for offset in range(11,-1,-1):
        index=month_index-offset
        year,month=divmod(index,12)
        month+=1
        key='{:04d}-{:02d}'.format(year,month)
        monthly_sales.append({'label':key[5:]+'/'+key[2:4],'value':monthly_map.get(key,0)})

    status_counts={
        status:db.execute('SELECT COUNT(*) FROM orders WHERE status=?',(status,)).fetchone()[0]
        for status in ORDER_STATUSES
    }
    top_products=db.execute(
        'SELECT oi.name,SUM(oi.quantity) quantity,COALESCE(SUM(oi.quantity*oi.unit_price),0) revenue '
        'FROM order_items oi JOIN orders o ON o.id=oi.order_id '
        "WHERE o.status!='İptal Edildi' GROUP BY oi.product_id,oi.name "
        'ORDER BY quantity DESC,revenue DESC LIMIT 5'
    ).fetchall()
    top_categories=db.execute(
        'SELECT COALESCE(c.name,"Kategorisiz") name,SUM(oi.quantity) quantity '
        'FROM order_items oi JOIN orders o ON o.id=oi.order_id '
        'LEFT JOIN products p ON p.id=oi.product_id LEFT JOIN categories c ON c.id=p.category_id '
        "WHERE o.status!='İptal Edildi' GROUP BY c.id,c.name ORDER BY quantity DESC LIMIT 5"
    ).fetchall()
    recent_orders=db.execute(
        'SELECT o.*,COALESCE((SELECT SUM(quantity) FROM order_items i WHERE i.order_id=o.id),0) item_count '
        'FROM orders o ORDER BY o.id DESC LIMIT 8'
    ).fetchall()
    series={
        'daily':daily_sales,
        'weekly':weekly_sales,
        'monthly':monthly_sales,
    }
    maxima={key:max((point['value'] for point in points),default=0) for key,points in series.items()}
    return render_template(
        'admin/dashboard.html',data=data,series=series,maxima=maxima,
        status_counts=status_counts,top_products=top_products,
        top_categories=top_categories,recent_orders=recent_orders,
        now_label=datetime.now().astimezone().strftime('%A, %d.%m.%Y'),
    )

def product_form_data():
    name=request.form.get('name','').strip()
    code=request.form.get('code',request.form.get('sku','')).strip()
    stock_code=request.form.get('stock_code','').strip() or code
    if not name or len(name)>240 or not code or len(code)>100 or len(stock_code)>100:
        abort(400)
    barcode=request.form.get('barcode','').strip() or None
    if barcode and len(barcode)>100:
        abort(400)
    category_value=request.form.get('category_id',request.form.get('category','')).strip()
    category_id=None
    if category_value:
        try:
            category_id=int(category_value)
        except ValueError:
            abort(400)
        if not get_db().execute('SELECT id FROM categories WHERE id=?',(category_id,)).fetchone():
            abort(400)
    try:
        price=Decimal(request.form.get('price','0').strip() or '0')
        stock=int(request.form.get('stock','0').strip() or 0)
        min_stock=int(request.form.get('min_stock','2').strip() or 0)
    except (InvalidOperation,ValueError):
        abort(400)
    if not price.is_finite() or price<0 or price>Decimal('1000000000') or stock<0 or min_stock<0 or stock>1_000_000_000 or min_stock>1_000_000_000:
        abort(400)
    discount_value=request.form.get('dealer_discount','').strip()
    dealer_discount=None
    if discount_value:
        try:
            dealer_discount=Decimal(discount_value)
        except InvalidOperation:
            abort(400)
        if not dealer_discount.is_finite() or not Decimal('0')<=dealer_discount<=Decimal('100'):
            abort(400)
    active=request.form.get('active','1').strip().lower()
    if active not in {'1','0','active','inactive','on','off'}:
        abort(400)
    fields={
        'name':name,'code':code,'stock_code':stock_code,'barcode':barcode,
        'category_id':category_id,'brand':request.form.get('brand','').strip()[:120] or None,
        'description':request.form.get('description','').strip()[:12000] or None,
        'specs':request.form.get('specs','').strip()[:12000] or None,
        'price':float(price),'dealer_discount':float(dealer_discount) if dealer_discount is not None else None,
        'stock':stock,'min_stock':min_stock,'active':int(active in {'1','active','on'}),
        'is_featured':int(request.form.get('is_featured') in {'on','1','true'}),
        'is_new':int(request.form.get('is_new') in {'on','1','true'}),
        'warranty':request.form.get('warranty','').strip()[:300] or None,
    }
    return fields

def product_compatibility_form_data(product_id=None):
    columns={
        'compat_id':request.form.getlist('compat_id'),
        'vehicle_brand':request.form.getlist('compat_brand'),
        'vehicle_model':request.form.getlist('compat_model'),
        'body_code':request.form.getlist('compat_body'),
        'year_from':request.form.getlist('compat_year_from'),
        'year_to':request.form.getlist('compat_year_to'),
        'headlight_type':request.form.getlist('compat_headlight'),
        'bulb_type':request.form.getlist('compat_bulb'),
        'socket_type':request.form.getlist('compat_socket'),
        'vehicle_body_id':request.form.getlist('compat_vehicle_body_id'),
        'vehicle_brand_id':request.form.getlist('compat_vehicle_brand_id'),
        'vehicle_model_id':request.form.getlist('compat_vehicle_model_id'),
        'vehicle_year':request.form.getlist('compat_vehicle_year'),
    }
    row_count=max([len(values) for values in columns.values()] or [0])
    if row_count>100:
        abort(400)
    compatibility=[]
    seen_compatibility_ids=set()
    for index in range(row_count):
        row={key:(values[index].strip() if index<len(values) else '') for key,values in columns.items()}
        if not any(row.values()):
            continue
        existing_compatibility=None
        if row['compat_id']:
            try:
                compatibility_id=int(row['compat_id'])
            except ValueError:
                abort(400)
            if product_id is None or compatibility_id in seen_compatibility_ids:
                abort(400)
            seen_compatibility_ids.add(compatibility_id)
            existing_compatibility=get_db().execute(
                'SELECT verification_status FROM product_compatibility WHERE id=? AND product_id=?',
                (compatibility_id,product_id),
            ).fetchone()
            if not existing_compatibility:
                abort(400)
        vehicle_body_id=None
        catalog_selections=[
            row['vehicle_brand_id'],row['vehicle_model_id'],row['vehicle_year'],
        ]
        if row['vehicle_body_id']:
            try:
                vehicle_body_id=int(row['vehicle_body_id'])
            except ValueError:
                abort(400)
            catalog_body=get_db().execute(
                'SELECT vb.body_code,vb.production_year_from,vb.production_year_to,vm.name vehicle_model,'
                'vm.id vehicle_model_id,vbr.name vehicle_brand,vbr.id vehicle_brand_id FROM vehicle_bodies vb '
                'JOIN vehicle_models vm ON vm.id=vb.model_id '
                'JOIN vehicle_brands vbr ON vbr.id=vm.brand_id WHERE vb.id=?',
                (vehicle_body_id,),
            ).fetchone()
            if not catalog_body:
                abort(400)
            for key,expected in (
                ('vehicle_brand_id',catalog_body['vehicle_brand_id']),
                ('vehicle_model_id',catalog_body['vehicle_model_id']),
            ):
                if row[key]:
                    try:
                        if int(row[key])!=expected:
                            abort(400)
                    except ValueError:
                        abort(400)
            if row['vehicle_year']:
                try:
                    selected_year=int(row['vehicle_year'])
                except ValueError:
                    abort(400)
                if not catalog_body['production_year_from']<=selected_year<=(
                    catalog_body['production_year_to'] or datetime.now().year
                ):
                    abort(400)
            row['vehicle_brand']=catalog_body['vehicle_brand']
            row['vehicle_model']=catalog_body['vehicle_model']
            row['body_code']=catalog_body['body_code']
            row['year_from']=str(catalog_body['production_year_from'])
            row['year_to']=str(catalog_body['production_year_to'] or '')
        elif any(catalog_selections):
            abort(400)
        if not row['vehicle_brand'] or not row['vehicle_model']:
            abort(400)
        years={}
        for key in ('year_from','year_to'):
            value=row[key]
            if not value:
                years[key]=None
                continue
            try:
                years[key]=int(value)
            except ValueError:
                abort(400)
            if not 1900<=years[key]<=2200:
                abort(400)
        if years['year_from'] and years['year_to'] and years['year_from']>years['year_to']:
            abort(400)
        compatibility.append((
            row['vehicle_brand'][:100],row['vehicle_model'][:100],row['body_code'][:100] or None,
            years['year_from'],years['year_to'],row['headlight_type'][:100] or None,
            row['bulb_type'][:100] or None,row['socket_type'][:100] or None,vehicle_body_id,
            existing_compatibility['verification_status'] if existing_compatibility else (
                'unverified' if vehicle_body_id else 'verified'
            ),
        ))
    return compatibility

def product_sku_conflict(db,fields,exclude_id=None):
    identifiers=[value.strip().upper() for value in (fields['code'],fields['stock_code'],fields['barcode'] or '') if value.strip()]
    if not identifiers:
        return None
    placeholders=','.join('?' for _ in identifiers)
    predicates=[
        'UPPER(TRIM(COALESCE(code,\'\'))) IN ({})'.format(placeholders),
        'UPPER(TRIM(COALESCE(stock_code,\'\'))) IN ({})'.format(placeholders),
        'UPPER(TRIM(COALESCE(barcode,\'\'))) IN ({})'.format(placeholders),
    ]
    sql='SELECT id,name FROM products WHERE ({})'.format(' OR '.join(predicates))
    params=identifiers*3
    if exclude_id is not None:
        sql+=' AND id<>?'
        params.append(exclude_id)
    return db.execute(sql,params).fetchone()

def save_product_uploads():
    files=[
        file for file in request.files.getlist('images')+[request.files.get('image')]
        if file and file.filename
    ]
    if len(files)>MAX_PRODUCT_IMAGES:
        abort(400)
    saved=[]
    try:
        for file in files:
            filename=save_image_upload(file)
            if not filename:
                raise ValueError('Yüklenen dosyalardan biri geçerli bir görsel değil.')
            saved.append(filename)
    except ValueError:
        for filename in saved:
            try:
                os.remove(os.path.join(UPLOAD_DIR,filename))
            except FileNotFoundError:
                pass
        return None
    except OSError:
        for filename in saved:
            try:
                os.remove(os.path.join(UPLOAD_DIR,filename))
            except FileNotFoundError:
                pass
        raise
    return saved

def cleanup_product_uploads(filenames):
    for filename in filenames:
        try:
            os.remove(os.path.join(UPLOAD_DIR,filename))
        except FileNotFoundError:
            pass

def remove_product_image_file(filename):
    extension=os.path.splitext(filename)[1].lower().lstrip('.')
    if os.path.basename(filename)!=filename or extension not in ALLOWED_EXTENSIONS:
        return False
    try:
        os.remove(os.path.join(UPLOAD_DIR,filename))
    except FileNotFoundError:
        pass
    except OSError:
        return False
    return True

def add_product_compatibility(db,product_id,compatibility):
    db.executemany(
        'INSERT INTO product_compatibility(product_id,vehicle_brand,vehicle_model,body_code,year_from,year_to,headlight_type,bulb_type,socket_type,vehicle_body_id,verification_status) '
        'VALUES (?,?,?,?,?,?,?,?,?,?,?)',
        [(product_id,)+row for row in compatibility],
    )

def add_product_gallery_files(db,product_id,filenames):
    if not filenames:
        return
    product=db.execute('SELECT image FROM products WHERE id=?',(product_id,)).fetchone()
    current_count=product_gallery_count(db,product_id)
    if product['image'] in filenames:
        current_count-=1
    if current_count+len(filenames)>MAX_PRODUCT_IMAGES:
        abort(400)
    gallery_count=db.execute('SELECT COUNT(*) FROM product_images WHERE product_id=?',(product_id,)).fetchone()[0]
    legacy_present=False
    if product and product['image']:
        legacy_present=db.execute(
            'SELECT 1 FROM product_images WHERE product_id=? AND image_path=?',
            (product_id,product['image']),
        ).fetchone() is not None
        if not legacy_present and product['image'] not in filenames:
            db.execute(
                'INSERT INTO product_images(product_id,image_path,sort_order,is_primary) VALUES (?,?,0,1)',
                (product_id,product['image']),
            )
            gallery_count+=1
    next_order=db.execute(
        'SELECT COALESCE(MAX(sort_order),-1)+1 FROM product_images WHERE product_id=?',
        (product_id,),
    ).fetchone()[0]
    make_first_primary=gallery_count==0
    for offset,filename in enumerate(filenames):
        is_primary=int(make_first_primary and offset==0)
        db.execute(
            'INSERT INTO product_images(product_id,image_path,sort_order,is_primary) VALUES (?,?,?,?)',
            (product_id,filename,next_order+offset,is_primary),
        )
        if is_primary:
            db.execute('UPDATE products SET image=? WHERE id=?',(filename,product_id))

def product_gallery_count(db,product_id):
    product=db.execute('SELECT image FROM products WHERE id=?',(product_id,)).fetchone()
    count=db.execute('SELECT COUNT(*) FROM product_images WHERE product_id=?',(product_id,)).fetchone()[0]
    if product and product['image'] and not db.execute(
        'SELECT 1 FROM product_images WHERE product_id=? AND image_path=?',
        (product_id,product['image']),
    ).fetchone():
        count+=1
    return count

def render_product_form(product=None,compatibility=None,images=None):
    db=get_db()
    return render_template(
        'admin/product_form.html',product=product,categories=db.execute(
            'SELECT * FROM categories ORDER BY sort_order,name'
        ).fetchall(),compatibility=compatibility or [],images=images or [],
        vehicle_brands=db.execute('SELECT id,name FROM vehicle_brands ORDER BY name').fetchall(),
            bulb_types=VEHICLE_BULB_TYPES,
    )

@app.route('/admin/urun/yeni')
@admin_required
def new_product():
    return render_product_form()

@app.route('/admin/urunler',methods=['GET','POST'])
@admin_required
def admin_products():
    db=get_db()
    if request.method=='POST':
        fields=product_form_data()
        compatibility=product_compatibility_form_data()
        uploads=save_product_uploads()
        if uploads is None:
            flash('Yalnızca geçerli, 5 MB altı PNG, JPEG veya WebP görselleri yükleyebilirsiniz.','error')
            return redirect(url_for('admin_products'))
        try:
            db.execute('BEGIN IMMEDIATE')
            conflict=product_sku_conflict(db,fields)
            if conflict:
                db.rollback()
                cleanup_product_uploads(uploads)
                flash('SKU, stok kodu veya barkod başka bir üründe kullanılıyor.','error')
                return redirect(url_for('admin_products'))
            now=datetime.now().astimezone().isoformat(timespec='seconds')
            cursor=db.execute(
                'INSERT INTO products(name,code,stock_code,barcode,category_id,brand,description,specs,price,dealer_discount,stock,min_stock,active,is_featured,is_new,warranty,created_at,image) '
                'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (
                    fields['name'],fields['code'],fields['stock_code'],fields['barcode'],
                    fields['category_id'],fields['brand'],fields['description'],fields['specs'],
                    fields['price'],fields['dealer_discount'],fields['stock'],fields['min_stock'],
                    fields['active'],fields['is_featured'],fields['is_new'],fields['warranty'],
                    now,uploads[0] if uploads else None,
                ),
            )
            product_id=cursor.lastrowid
            add_product_gallery_files(db,product_id,uploads)
            add_product_compatibility(db,product_id,compatibility)
            if fields['stock']:
                record_stock_movement(
                    db,product_id,fields['name'],fields['stock_code'],
                    'new_product_entry',fields['stock'],0,fields['stock'],
                    actor_user_id=current_user()['id'],notes='Yeni ürün açılış stoğu',
                )
            record_admin_audit(
                db,'product_created','product',product_id,None,
                {key:fields[key] for key in fields if key!='stock'},
            )
            db.commit()
        except Exception:
            db.rollback()
            cleanup_product_uploads(uploads)
            raise
        flash('Ürün eklendi.','success')
    products=db.execute(
        'SELECT p.*,c.name category FROM products p LEFT JOIN categories c ON c.id=p.category_id '
        'ORDER BY p.id DESC'
    ).fetchall()
    categories=db.execute('SELECT * FROM categories ORDER BY sort_order,name').fetchall()
    return render_template('admin/products.html',products=products,categories=categories,stock_status=stock_status)

@app.route('/admin/urun/<int:product_id>/duzenle',methods=['GET','POST'])
@admin_required
def edit_product(product_id):
    db=get_db()
    product=db.execute('SELECT * FROM products WHERE id=?',(product_id,)).fetchone()
    if not product:
        abort(404)
    if request.method=='GET':
        compatibility=db.execute(
            'SELECT pc.*,vm.brand_id vehicle_brand_id,vb.model_id vehicle_model_id,'
            'vb.body_code catalog_body_code,vb.production_year_to catalog_year_to,'
            'vm.name vehicle_model_name,vbr.name vehicle_brand_name,'
            'vb.production_year_from catalog_year_selected '
            'FROM product_compatibility pc LEFT JOIN vehicle_bodies vb ON vb.id=pc.vehicle_body_id '
            'LEFT JOIN vehicle_models vm ON vm.id=vb.model_id '
            'LEFT JOIN vehicle_brands vbr ON vbr.id=vm.brand_id '
            'WHERE pc.product_id=? ORDER BY pc.id',(product_id,)
        ).fetchall()
        images=db.execute(
            'SELECT * FROM product_images WHERE product_id=? ORDER BY sort_order,id',(product_id,)
        ).fetchall()
        if not images and product['image']:
            images=[{'id':None,'image_path':product['image'],'is_primary':1,'sort_order':0}]
        return render_product_form(product,compatibility,images)

    fields=product_form_data()
    compatibility=product_compatibility_form_data(product_id)
    uploads=save_product_uploads()
    if uploads is None:
        flash('Yalnızca geçerli, 5 MB altı PNG, JPEG veya WebP görselleri yükleyebilirsiniz.','error')
        return redirect(url_for('edit_product',product_id=product_id))
    if product_gallery_count(db,product_id)+len(uploads)>MAX_PRODUCT_IMAGES:
        cleanup_product_uploads(uploads)
        flash('Bir üründe en fazla {} görsel bulunabilir.'.format(MAX_PRODUCT_IMAGES),'error')
        return redirect(url_for('edit_product',product_id=product_id))
    try:
        db.execute('BEGIN IMMEDIATE')
        product=db.execute('SELECT * FROM products WHERE id=?',(product_id,)).fetchone()
        if not product:
            abort(404)
        old_product={
            key:product[key] for key in (
                'name','code','stock_code','barcode','category_id','brand','description',
                'specs','price','dealer_discount','stock','min_stock','active',
                'is_featured','is_new','warranty',
            )
        }
        conflict=product_sku_conflict(db,fields,exclude_id=product_id)
        if conflict:
            db.rollback()
            cleanup_product_uploads(uploads)
            flash('SKU, stok kodu veya barkod başka bir üründe kullanılıyor.','error')
            return redirect(url_for('edit_product',product_id=product_id))
        db.execute(
            'UPDATE products SET name=?,code=?,stock_code=?,barcode=?,category_id=?,brand=?,description=?,specs=?,price=?,dealer_discount=?,stock=?,min_stock=?,active=?,is_featured=?,is_new=?,warranty=? WHERE id=?',
            (
                fields['name'],fields['code'],fields['stock_code'],fields['barcode'],
                fields['category_id'],fields['brand'],fields['description'],fields['specs'],
                fields['price'],fields['dealer_discount'],fields['stock'],fields['min_stock'],
                fields['active'],fields['is_featured'],fields['is_new'],fields['warranty'],product_id,
            ),
        )
        stock_delta=fields['stock']-product['stock']
        if stock_delta:
            record_stock_movement(
                db,product_id,fields['name'],fields['stock_code'],
                'manual_increase' if stock_delta>0 else 'manual_decrease',
                stock_delta,product['stock'],fields['stock'],
                actor_user_id=current_user()['id'],notes='Ürün düzenleme formundan stok değişikliği',
            )
        db.execute('DELETE FROM product_compatibility WHERE product_id=?',(product_id,))
        add_product_compatibility(db,product_id,compatibility)
        add_product_gallery_files(db,product_id,uploads)
        record_admin_audit(
            db,'product_updated','product',product_id,old_product,
            {key:fields[key] for key in fields},
        )
        db.commit()
    except Exception:
        db.rollback()
        cleanup_product_uploads(uploads)
        raise
    flash('Ürün bilgileri güncellendi.','success')
    return redirect(url_for('edit_product',product_id=product_id))

@app.route('/admin/urun/<int:product_id>/gorseller',methods=['POST'])
@admin_required
def add_product_images(product_id):
    db=get_db()
    product=db.execute('SELECT id FROM products WHERE id=?',(product_id,)).fetchone()
    if not product:
        abort(404)
    existing=product_gallery_count(db,product_id)
    incoming=[file for file in request.files.getlist('images') if file and file.filename]
    if existing+len(incoming)>MAX_PRODUCT_IMAGES:
        flash('Bir üründe en fazla {} görsel bulunabilir.'.format(MAX_PRODUCT_IMAGES),'error')
        return redirect(url_for('edit_product',product_id=product_id))
    uploads=save_product_uploads()
    if uploads is None:
        flash('Yalnızca geçerli, 5 MB altı PNG, JPEG veya WebP görselleri yükleyebilirsiniz.','error')
        return redirect(url_for('edit_product',product_id=product_id))
    try:
        db.execute('BEGIN IMMEDIATE')
        add_product_gallery_files(db,product_id,uploads)
        record_admin_audit(
            db,'product_images_added','product',product_id,None,
            {'images':uploads},
        )
        db.commit()
    except Exception:
        db.rollback()
        cleanup_product_uploads(uploads)
        raise
    flash('Ürün görselleri eklendi.','success')
    return redirect(url_for('edit_product',product_id=product_id))

@app.route('/admin/urun/<int:product_id>/gorsel/<int:image_id>/ana',methods=['POST'])
@admin_required
def set_primary_product_image(product_id,image_id):
    db=get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        image=db.execute(
            'SELECT image_path,is_primary FROM product_images WHERE id=? AND product_id=?',(image_id,product_id)
        ).fetchone()
        if not image:
            abort(404)
        old_image=db.execute('SELECT image FROM products WHERE id=?',(product_id,)).fetchone()
        db.execute('UPDATE product_images SET is_primary=0 WHERE product_id=?',(product_id,))
        db.execute('UPDATE product_images SET is_primary=1 WHERE id=?',(image_id,))
        db.execute('UPDATE products SET image=? WHERE id=?',(image['image_path'],product_id))
        record_admin_audit(
            db,'product_primary_image_changed','product',product_id,
            {'image':old_image['image']},
            {'image':image['image_path'],'image_id':image_id},
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    flash('Ana ürün fotoğrafı güncellendi.','success')
    return redirect(url_for('edit_product',product_id=product_id))

@app.route('/admin/urun/<int:product_id>/gorsel/<int:image_id>/sirala',methods=['POST'])
@admin_required
def reorder_product_image(product_id,image_id):
    direction=request.form.get('direction')
    if direction not in {'up','down'}:
        abort(400)
    db=get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        images=db.execute(
            'SELECT id,sort_order FROM product_images WHERE product_id=? ORDER BY sort_order,id',(product_id,)
        ).fetchall()
        index=next((i for i,row in enumerate(images) if row['id']==image_id),None)
        if index is None:
            abort(404)
        neighbor=index-1 if direction=='up' else index+1
        if 0<=neighbor<len(images):
            current,other=images[index],images[neighbor]
            old_order=[{'id':row['id'],'sort_order':row['sort_order']} for row in images]
            db.execute('UPDATE product_images SET sort_order=? WHERE id=?',(other['sort_order'],current['id']))
            db.execute('UPDATE product_images SET sort_order=? WHERE id=?',(current['sort_order'],other['id']))
            new_order=[
                {'id':row['id'],'sort_order':(
                    other['sort_order'] if row['id']==current['id'] else
                    current['sort_order'] if row['id']==other['id'] else row['sort_order']
                )}
                for row in images
            ]
            record_admin_audit(
                db,'product_images_reordered','product',product_id,old_order,new_order,
            )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return redirect(url_for('edit_product',product_id=product_id))

@app.route('/admin/urun/<int:product_id>/gorsel/<int:image_id>/sil',methods=['POST'])
@admin_required
def delete_product_image(product_id,image_id):
    db=get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        image=db.execute(
            'SELECT image_path FROM product_images WHERE id=? AND product_id=?',(image_id,product_id)
        ).fetchone()
        if not image:
            abort(404)
        old_primary=db.execute('SELECT image FROM products WHERE id=?',(product_id,)).fetchone()['image']
        db.execute('DELETE FROM product_images WHERE id=?',(image_id,))
        remaining=db.execute(
            'SELECT id,image_path FROM product_images WHERE product_id=? ORDER BY sort_order,id',(product_id,)
        ).fetchall()
        db.execute('UPDATE product_images SET is_primary=0 WHERE product_id=?',(product_id,))
        if remaining:
            db.execute('UPDATE product_images SET is_primary=1 WHERE id=?',(remaining[0]['id'],))
            primary_path=remaining[0]['image_path']
        else:
            primary_path=None
        db.execute('UPDATE products SET image=? WHERE id=?',(primary_path,product_id))
        record_admin_audit(
            db,'product_image_deleted','product',product_id,
            {'image':image['image_path'],'primary':old_primary},
            {'primary':primary_path},
        )
        referenced=db.execute(
            'SELECT 1 FROM products WHERE image=? UNION ALL '
            'SELECT 1 FROM product_images WHERE image_path=? LIMIT 1',
            (image['image_path'],image['image_path']),
        ).fetchone()
        db.commit()
    except Exception:
        db.rollback()
        raise
    if not referenced:
        if not remove_product_image_file(image['image_path']):
            flash('Görsel kaydı silindi ancak dosya diskte temizlenemedi.','error')
            return redirect(url_for('edit_product',product_id=product_id))
    flash('Ürün görseli silindi.','success')
    return redirect(url_for('edit_product',product_id=product_id))

@app.route('/admin/urun/<int:product_id>/eski-gorsel/sil',methods=['POST'])
@admin_required
def delete_legacy_product_image(product_id):
    db=get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        product=db.execute('SELECT image FROM products WHERE id=?',(product_id,)).fetchone()
        if not product:
            abort(404)
        old_image=product['image']
        db.execute('UPDATE products SET image=NULL WHERE id=?',(product_id,))
        record_admin_audit(
            db,'product_legacy_image_deleted','product',product_id,
            {'image':old_image},{'image':None},
        )
        referenced=old_image and db.execute(
            'SELECT 1 FROM products WHERE image=? UNION ALL '
            'SELECT 1 FROM product_images WHERE image_path=? LIMIT 1',(old_image,old_image)
        ).fetchone()
        db.commit()
    except Exception:
        db.rollback()
        raise
    if old_image and not referenced:
        if not remove_product_image_file(old_image):
            flash('Görsel kaydı silindi ancak dosya diskte temizlenemedi.','error')
            return redirect(url_for('edit_product',product_id=product_id))
    flash('Ana ürün fotoğrafı silindi.','success')
    return redirect(url_for('edit_product',product_id=product_id))

@app.route('/admin/kategoriler',methods=['GET','POST'])
@admin_required
def admin_categories():
    db=get_db()
    if request.method=='POST':
        action=request.form.get('action')
        try:
            db.execute('BEGIN IMMEDIATE')
            old_state=None
            new_state=None
            entity_id=None
            if action=='add':
                name=request.form.get('name','').strip()
                if not name or len(name)>120:
                    abort(400)
                try:
                    sort_order=int(request.form.get('sort_order') or 0)
                except ValueError:
                    abort(400)
                if not -1_000_000_000<=sort_order<=1_000_000_000:
                    abort(400)
                if db.execute('SELECT id FROM categories WHERE name=? COLLATE NOCASE',(name,)).fetchone():
                    db.rollback()
                    flash('Bu kategori zaten mevcut.','error')
                    return redirect(url_for('admin_categories'))
                cursor=db.execute('INSERT INTO categories(name,sort_order) VALUES (?,?)',(name,sort_order))
                entity_id=cursor.lastrowid
                new_state={'name':name,'sort_order':sort_order}
                flash('Kategori eklendi.','success')
            elif action=='update':
                try:
                    category_id=int(request.form.get('category_id',''))
                except ValueError:
                    abort(400)
                name=request.form.get('name','').strip()
                if not name or len(name)>120:
                    abort(400)
                duplicate=db.execute(
                    'SELECT id FROM categories WHERE name=? COLLATE NOCASE AND id<>?',
                    (name,category_id),
                ).fetchone()
                if duplicate:
                    db.rollback()
                    flash('Bu kategori adı başka bir kategoride kullanılıyor.','error')
                    return redirect(url_for('admin_categories'))
                previous=db.execute(
                    'SELECT name,sort_order FROM categories WHERE id=?',(category_id,)
                ).fetchone()
                if not previous:
                    abort(404)
                cursor=db.execute('UPDATE categories SET name=? WHERE id=?',(name,category_id))
                if cursor.rowcount==0:
                    abort(404)
                entity_id=category_id
                old_state=dict(previous)
                new_state={'name':name,'sort_order':previous['sort_order']}
                flash('Kategori adı güncellendi.','success')
            elif action=='reorder':
                ids=request.form.getlist('category_id')
                orders=request.form.getlist('sort_order')
                if len(ids)!=len(orders) or len(ids)>1000:
                    abort(400)
                if len(set(ids))!=len(ids):
                    abort(400)
                old_state=[]
                new_state=[]
                for category_id_value,order_value in zip(ids,orders):
                    try:
                        category_id=int(category_id_value)
                        sort_order=int(order_value)
                    except ValueError:
                        abort(400)
                    if not -1_000_000_000<=sort_order<=1_000_000_000:
                        abort(400)
                    previous=db.execute(
                        'SELECT name,sort_order FROM categories WHERE id=?',(category_id,)
                    ).fetchone()
                    if not previous:
                        abort(404)
                    old_state.append({'id':category_id,'name':previous['name'],'sort_order':previous['sort_order']})
                    new_state.append({'id':category_id,'name':previous['name'],'sort_order':sort_order})
                    cursor=db.execute('UPDATE categories SET sort_order=? WHERE id=?',(sort_order,category_id))
                    if cursor.rowcount==0:
                        abort(404)
            elif action=='add_standard':
                next_order=db.execute('SELECT COALESCE(MAX(sort_order),0)+10 FROM categories').fetchone()[0]
                existing_names={
                    row['name'].strip().casefold()
                    for row in db.execute('SELECT name FROM categories')
                }
                old_names=set(existing_names)
                for category_name in STANDARD_CATEGORIES:
                    if category_name.casefold() not in existing_names:
                        db.execute(
                            'INSERT INTO categories(name,sort_order) VALUES (?,?)',
                            (category_name,next_order),
                        )
                        existing_names.add(category_name.casefold())
                        next_order+=10
                new_names={
                    row['name'] for row in db.execute('SELECT name FROM categories')
                }
                old_state=sorted(old_names)
                new_state=sorted(new_names)
                flash('Eksik standart kategoriler eklendi; mevcut kategoriler korundu.','success')
            else:
                abort(400)
            record_admin_audit(
                db,'category_'+action,'category',entity_id,old_state,new_state,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        return redirect(url_for('admin_categories'))
    categories=db.execute('SELECT * FROM categories ORDER BY sort_order,name').fetchall()
    return render_template(
        'admin/categories.html',categories=categories,standard_categories=STANDARD_CATEGORIES,
    )

def _column_index(reference):
    letters=''.join(character for character in reference if character.isalpha()).upper()
    value=0
    for character in letters:
        value=value*26+ord(character)-ord('A')+1
    return value-1

def _xlsx_sheet_rows(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries=archive.infolist()
        if len(entries)>1000 or sum(entry.file_size for entry in entries)>20*1024*1024:
            raise ValueError('Excel dosyası izin verilen açılmış boyutu aşıyor.')
        names=set(archive.namelist())
        if 'xl/workbook.xml' not in names or 'xl/_rels/workbook.xml.rels' not in names:
            raise ValueError('Geçerli bir .xlsx çalışma kitabı bulunamadı.')
        ns={'m':'http://schemas.openxmlformats.org/spreadsheetml/2006/main','r':'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
        workbook=ET.fromstring(archive.read('xl/workbook.xml'))
        sheet=workbook.find('m:sheets/m:sheet',ns)
        if sheet is None:
            raise ValueError('Excel çalışma sayfası bulunamadı.')
        relation_id=sheet.attrib.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
        relationships=ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))
        relation=next((element for element in relationships if element.attrib.get('Id')==relation_id),None)
        if relation is None:
            raise ValueError('Excel çalışma sayfası yolu geçersiz.')
        target=relation.attrib.get('Target','')
        sheet_path=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('xl',target))
        if sheet_path not in names or not sheet_path.startswith('xl/'):
            raise ValueError('Excel çalışma sayfası yolu geçersiz.')
        shared_strings=[]
        if 'xl/sharedStrings.xml' in names:
            shared=ET.fromstring(archive.read('xl/sharedStrings.xml'))
            shared_strings=[
                ''.join(text.text or '' for text in item.findall('.//m:t',ns))
                for item in shared.findall('m:si',ns)
            ]
        root=ET.fromstring(archive.read(sheet_path))
        rows=[]
        for row in root.findall('.//m:sheetData/m:row',ns):
            cells={}
            for cell in row.findall('m:c',ns):
                index=_column_index(cell.attrib.get('r',''))
                cell_type=cell.attrib.get('t')
                if cell_type=='inlineStr':
                    value=''.join(text.text or '' for text in cell.findall('.//m:t',ns))
                else:
                    value_node=cell.find('m:v',ns)
                    value=value_node.text if value_node is not None else ''
                    if cell_type=='s' and value:
                        value=shared_strings[int(value)]
                    elif cell_type=='b':
                        value='TRUE' if value=='1' else 'FALSE'
                cells[index]=value
            if cells:
                row_size=max(cells)+1
                rows.append([cells.get(index,'') for index in range(row_size)])
        return rows

def _xlsx_workbook_bytes(rows):
    def column_name(index):
        result=''
        number=index+1
        while number:
            number,remainder=divmod(number-1,26)
            result=chr(65+remainder)+result
        return result
    xml_rows=[]
    for row_index,row in enumerate(rows,1):
        cells=[]
        for column_index,value in enumerate(row):
            cell_ref='{}{}'.format(column_name(column_index),row_index)
            cells.append(
                '<c r="{}" t="inlineStr"><is><t xml:space="preserve">{}</t></is></c>'.format(
                    cell_ref,escape(str(value if value is not None else ''))
                )
            )
        xml_rows.append('<row r="{}">{}</row>'.format(row_index,''.join(cells)))
    content_types=(
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>'
    )
    root_rels=(
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    workbook=(
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Ürünler" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    workbook_rels=(
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '</Relationships>'
    )
    worksheet=(
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData>{}</sheetData></worksheet>'.format(''.join(xml_rows))
    )
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml',content_types)
        archive.writestr('_rels/.rels',root_rels)
        archive.writestr('xl/workbook.xml',workbook)
        archive.writestr('xl/_rels/workbook.xml.rels',workbook_rels)
        archive.writestr('xl/worksheets/sheet1.xml',worksheet)
    return output.getvalue()

def read_product_import_records(filename,data):
    extension=os.path.splitext(filename.lower())[1]
    if extension=='.csv':
        text=data.decode('utf-8-sig')
        reader=csv.reader(io.StringIO(text))
        rows=list(reader)
    elif extension=='.xlsx':
        rows=_xlsx_sheet_rows(data)
    else:
        raise ValueError('CSV veya .xlsx dosyası yükleyin.')
    if not rows:
        raise ValueError('Aktarım dosyası boş.')
    headers=[str(value or '').strip().lower() for value in rows[0]]
    aliases={'code':'sku','stock code':'stock_code','stok kodu':'stock_code','ürün adı':'name','kategori':'category'}
    headers=[aliases.get(header,header) for header in headers]
    if 'name' not in headers or 'sku' not in headers:
        raise ValueError('Dosyada en az name ve sku sütunları bulunmalı.')
    records=[]
    for row_number,row in enumerate(rows[1:],2):
        if not any(str(value or '').strip() for value in row):
            continue
        if len(records)>=MAX_IMPORT_ROWS:
            raise ValueError('Tek seferde en fazla {} ürün aktarılabilir.'.format(MAX_IMPORT_ROWS))
        record={
            headers[index]:str(row[index] or '').strip()
            for index in range(min(len(headers),len(row)))
            if headers[index]
        }
        record['row_number']=row_number
        records.append(record)
    return records

def validate_product_import_records(records,db):
    categories={
        row['name'].strip().casefold():row['id']
        for row in db.execute('SELECT id,name FROM categories')
    }
    seen_identifiers=set()
    preview=[]
    for record in records:
        issues=[]
        name=record.get('name','').strip()
        sku=record.get('sku','').strip()
        stock_code=record.get('stock_code','').strip() or sku
        if not name or len(name)>240:
            issues.append('Ürün adı boş veya çok uzun.')
        if not sku or len(sku)>100:
            issues.append('SKU boş veya çok uzun.')
        if stock_code and len(stock_code)>100:
            issues.append('Stok kodu 100 karakteri aşamaz.')
        barcode=record.get('barcode','').strip() or None
        identifiers={value.strip().upper() for value in (sku,stock_code,barcode or '') if value.strip()}
        if identifiers & seen_identifiers:
            issues.append('Dosyada SKU, stok kodu veya barkod başka bir satırda kullanılmış.')
        seen_identifiers.update(identifiers)
        category_name=record.get('category','').strip()
        category_id=categories.get(category_name.casefold()) if category_name else None
        if category_name and category_id is None:
            issues.append('Kategori bulunamadı; aktarım öncesi kategoriyi oluşturun.')
        try:
            price=Decimal(record.get('price','0') or '0')
            stock=int(record.get('stock','0') or 0)
            min_stock=int(record.get('min_stock','2') or 0)
            dealer_discount=Decimal(record.get('dealer_discount','') or '0') if record.get('dealer_discount','').strip() else None
        except (InvalidOperation,ValueError):
            issues.append('Fiyat, stok, minimum stok veya bayi iskonto değeri geçersiz.')
            price=Decimal('0')
            stock=0
            min_stock=0
            dealer_discount=None
        if not price.is_finite() or price<0 or price>Decimal('1000000000'):
            issues.append('Fiyat 0 ile 1.000.000.000 arasında geçerli bir sayı olmalı.')
        if stock<0 or stock>1_000_000_000 or min_stock<0 or min_stock>1_000_000_000:
            issues.append('Stok değerleri 0 ile 1.000.000.000 arasında olmalı.')
        if dealer_discount is not None and (
            not dealer_discount.is_finite() or not Decimal('0')<=dealer_discount<=Decimal('100')
        ):
            issues.append('Bayi iskonto oranı 0 ile 100 arasında olmalı.')
        if barcode and len(barcode)>100:
            issues.append('Barkod 100 karakteri aşamaz.')
        existing_ids=[]
        if sku and stock_code:
            existing_ids=[row['id'] for row in db.execute(
                'SELECT id FROM products WHERE UPPER(TRIM(COALESCE(code,\'\'))) IN (?,?) '
                'OR UPPER(TRIM(COALESCE(stock_code,\'\'))) IN (?,?)',
                (sku.upper(),stock_code.upper(),sku.upper(),stock_code.upper()),
            )]
        existing_id=existing_ids[0] if len(set(existing_ids))==1 else None
        if len(set(existing_ids))>1:
            issues.append('SKU mevcut birden fazla ürünle eşleşiyor; otomatik güncelleme güvenli değil.')
        if barcode:
            barcode_matches=[row['id'] for row in db.execute(
                'SELECT id FROM products WHERE UPPER(TRIM(COALESCE(barcode,\'\')))=?',(barcode.upper(),)
            )]
            if any(match_id!=existing_id for match_id in barcode_matches):
                issues.append('Barkod farklı bir üründe kullanılıyor.')
        active_value=record.get('active','1').strip().lower() or '1'
        if active_value not in {'1','0','true','false','yes','no','active','inactive','on','off'}:
            issues.append('Ürün durumu 1/0, true/false veya active/inactive olmalı.')
        for field_name,max_length in (('brand',120),('description',12000),('specs',12000),('warranty',300)):
            if len(record.get(field_name,'').strip())>max_length:
                issues.append('{} alanı çok uzun.'.format(field_name))
        fields={
            'name':name,'code':sku,'stock_code':stock_code,'barcode':barcode,
            'category_id':category_id,'brand':record.get('brand','').strip() or None,
            'description':record.get('description','').strip() or None,
            'specs':record.get('specs','').strip() or None,
            'price':float(price),'dealer_discount':float(dealer_discount) if dealer_discount is not None else None,
            'stock':stock,'min_stock':min_stock,
            'active':int(active_value not in {'0','false','no','inactive','off'}),
            'is_featured':int(record.get('featured','0').strip().lower() in {'1','true','yes','on'}),
            'is_new':int(record.get('is_new','0').strip().lower() in {'1','true','yes','on'}),
            'warranty':record.get('warranty','').strip() or None,
        }
        preview.append({
            'row_number':record['row_number'],'fields':fields,'issues':issues,
            'existing_id':existing_id,
        })
    return preview

@app.route('/admin/urun-ice-aktar/sablon.csv')
@admin_required
def product_import_csv_template():
    output=io.StringIO(newline='')
    csv.writer(output).writerow(PRODUCT_IMPORT_FIELDS)
    response=app.response_class(output.getvalue(),mimetype='text/csv; charset=utf-8')
    response.headers['Content-Disposition']='attachment; filename=batman-far-stop-urun-sablonu.csv'
    return response

@app.route('/admin/urun-ice-aktar/sablon.xlsx')
@admin_required
def product_import_xlsx_template():
    data=_xlsx_workbook_bytes([PRODUCT_IMPORT_FIELDS])
    response=app.response_class(
        data,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response.headers['Content-Disposition']='attachment; filename=batman-far-stop-urun-sablonu.xlsx'
    return response

@app.route('/admin/urun-ice-aktar/preview',methods=['POST'])
@admin_required
def preview_product_import():
    uploaded=request.files.get('file')
    if not uploaded or not uploaded.filename:
        flash('Önizleme için CSV veya .xlsx dosyası seçin.','error')
        return redirect(url_for('admin_products'))
    data=uploaded.stream.read(MAX_UPLOAD_BYTES+1)
    if len(data)>MAX_UPLOAD_BYTES:
        abort(413)
    try:
        records=read_product_import_records(uploaded.filename,data)
    except (ValueError,UnicodeDecodeError,zipfile.BadZipFile,KeyError,ET.ParseError,RuntimeError,EOFError,zlib.error,NotImplementedError) as error:
        flash(str(error),'error')
        return redirect(url_for('admin_products'))
    db=get_db()
    preview=validate_product_import_records(records,db)
    batch_id=secrets.token_urlsafe(24)
    db.execute(
        'INSERT INTO product_import_batches(id,admin_user_id,preview_json) VALUES (?,?,?)',
        (batch_id,current_user()['id'],json.dumps(preview,ensure_ascii=False)),
    )
    db.commit()
    return render_template(
        'admin/product_import_preview.html',batch_id=batch_id,preview=preview,
        categories=db.execute('SELECT id,name FROM categories').fetchall(),
        valid_count=sum(not row['issues'] for row in preview),
        error_count=sum(bool(row['issues']) for row in preview),
        existing_count=sum(bool(row['existing_id']) and not row['issues'] for row in preview),
    )

@app.route('/admin/urun-ice-aktar/<batch_id>/apply',methods=['POST'])
@admin_required
def apply_product_import(batch_id):
    db=get_db()
    batch=db.execute(
        'SELECT * FROM product_import_batches WHERE id=? AND admin_user_id=?',
        (batch_id,current_user()['id']),
    ).fetchone()
    if not batch:
        abort(404)
    if batch['imported_at']:
        abort(409)
    update_existing=request.form.get('update_existing')=='on'
    preview=json.loads(batch['preview_json'])
    result={'created':0,'updated':0,'skipped':0}
    try:
        db.execute('BEGIN IMMEDIATE')
        for entry in preview:
            fields=entry['fields']
            if entry['issues']:
                result['skipped']+=1
                continue
            if entry['existing_id'] and not update_existing:
                entry['issues'].append('Mevcut ürün değiştirilmedi; kontrollü güncelleme seçeneği işaretlenmedi.')
                result['skipped']+=1
                continue
            existing=db.execute(
                'SELECT * FROM products WHERE UPPER(TRIM(COALESCE(code,\'\'))) IN (?,?) '
                'OR UPPER(TRIM(COALESCE(stock_code,\'\'))) IN (?,?)',
                (
                    fields['code'].upper(),fields['stock_code'].upper(),
                    fields['code'].upper(),fields['stock_code'].upper(),
                ),
            ).fetchall()
            if len(existing)>1 or (existing and not update_existing):
                entry['issues'].append('SKU önizlemeden sonra çakıştı; bu satır içe aktarılmadı.')
                result['skipped']+=1
                continue
            if existing:
                product=existing[0]
                if entry['existing_id'] and product['id']!=entry['existing_id']:
                    entry['issues'].append('Mevcut SKU eşleşmesi değişti; satır içe aktarılmadı.')
                    result['skipped']+=1
                    continue
                conflict=product_sku_conflict(db,fields,exclude_id=product['id'])
                if conflict:
                    entry['issues'].append('SKU veya barkod başka bir ürünle çakışıyor.')
                    result['skipped']+=1
                    continue
                db.execute(
                    'UPDATE products SET name=?,code=?,stock_code=?,barcode=?,category_id=?,brand=?,description=?,specs=?,price=?,dealer_discount=?,stock=?,min_stock=?,active=?,is_featured=?,is_new=?,warranty=? WHERE id=?',
                    (
                        fields['name'],fields['code'],fields['stock_code'],fields['barcode'],
                        fields['category_id'],fields['brand'],fields['description'],fields['specs'],
                        fields['price'],fields['dealer_discount'],fields['stock'],fields['min_stock'],
                        fields['active'],fields['is_featured'],fields['is_new'],fields['warranty'],product['id'],
                    ),
                )
                stock_delta=fields['stock']-product['stock']
                if stock_delta:
                    record_stock_movement(
                        db,product['id'],fields['name'],fields['stock_code'],
                        'manual_increase' if stock_delta>0 else 'manual_decrease',
                        stock_delta,product['stock'],fields['stock'],
                        actor_user_id=current_user()['id'],notes='CSV/Excel ürün içe aktarma güncellemesi',
                    )
                result['updated']+=1
            else:
                conflict=product_sku_conflict(db,fields)
                if conflict:
                    entry['issues'].append('SKU veya barkod başka bir ürünle çakışıyor.')
                    result['skipped']+=1
                    continue
                now=datetime.now().astimezone().isoformat(timespec='seconds')
                cursor=db.execute(
                    'INSERT INTO products(name,code,stock_code,barcode,category_id,brand,description,specs,price,dealer_discount,stock,min_stock,active,is_featured,is_new,warranty,created_at) '
                    'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        fields['name'],fields['code'],fields['stock_code'],fields['barcode'],
                        fields['category_id'],fields['brand'],fields['description'],fields['specs'],
                        fields['price'],fields['dealer_discount'],fields['stock'],fields['min_stock'],
                        fields['active'],fields['is_featured'],fields['is_new'],fields['warranty'],now,
                    ),
                )
                if fields['stock']:
                    record_stock_movement(
                        db,cursor.lastrowid,fields['name'],fields['stock_code'],
                        'new_product_entry',fields['stock'],0,fields['stock'],
                        actor_user_id=current_user()['id'],notes='CSV/Excel ürün içe aktarma ilk stok',
                    )
                result['created']+=1
        db.execute(
            'UPDATE product_import_batches SET preview_json=?,imported_at=CURRENT_TIMESTAMP WHERE id=?',
            (json.dumps(preview,ensure_ascii=False),batch_id),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return render_template(
        'admin/product_import_preview.html',batch_id=batch_id,preview=preview,
        categories=db.execute('SELECT id,name FROM categories').fetchall(),
        valid_count=sum(not row['issues'] for row in preview),
        error_count=sum(bool(row['issues']) for row in preview),
        existing_count=sum(bool(row['existing_id']) and not row['issues'] for row in preview),
        result=result,imported=True,
    )

@app.route('/admin/urun/<int:product_id>/stok',methods=['POST'])
@admin_required
def adjust_product_stock(product_id):
    try:
        quantity=int(request.form.get('quantity','0'))
    except ValueError:
        abort(400)
    adjustment=request.form.get('adjustment')
    if quantity<=0 or quantity>1_000_000_000 or adjustment not in {'increase','decrease'}:
        abort(400)
    db=get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        product=db.execute('SELECT * FROM products WHERE id=?',(product_id,)).fetchone()
        if not product:
            abort(404)
        delta=quantity if adjustment=='increase' else -quantity
        stock_after=product['stock']+delta
        if stock_after<0:
            db.rollback()
            flash('Stok azaltımı mevcut stoktan fazla olamaz.','error')
            return redirect(url_for('admin_products'))
        db.execute('UPDATE products SET stock=? WHERE id=?',(stock_after,product_id))
        record_stock_movement(
            db,product_id,product['name'],product['stock_code'] or product['code'],
            'manual_increase' if delta>0 else 'manual_decrease',delta,
            product['stock'],stock_after,actor_user_id=current_user()['id'],
            notes=request.form.get('notes','').strip() or None,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    flash('Stok güncellendi.','success')
    return redirect(url_for('admin_products'))

@app.route('/admin/urun/<int:product_id>/stok-ayarlari',methods=['POST'])
@admin_required
def update_stock_settings(product_id):
    try:
        minimum_stock=int(request.form.get('min_stock','0'))
    except ValueError:
        abort(400)
    if minimum_stock<0:
        abort(400)
    stock_code=request.form.get('stock_code','').strip()
    cursor=get_db().execute(
        'UPDATE products SET min_stock=?,stock_code=? WHERE id=?',
        (minimum_stock,stock_code or None,product_id),
    )
    if cursor.rowcount==0:
        abort(404)
    get_db().commit()
    flash('Stok kodu ve minimum stok seviyesi kaydedildi.','success')
    return redirect(url_for('admin_products'))

@app.route('/admin/urun/<int:product_id>/sil',methods=['POST'])
@admin_required
def delete_product(product_id):
    db=get_db()
    product=db.execute('SELECT name,active FROM products WHERE id=?',(product_id,)).fetchone()
    if not product:
        abort(404)
    db.execute('BEGIN IMMEDIATE')
    db.execute('UPDATE products SET active=0 WHERE id=?',(product_id,))
    record_admin_audit(
        db,'product_deactivated','product',product_id,
        {'name':product['name'],'active':product['active']},{'active':0},
    )
    db.commit()
    flash('Ürün satışa kapatıldı; sipariş ve stok geçmişi korundu.','success')
    return redirect(url_for('admin_products'))

@app.route('/admin/urun/<int:product_id>/satisa-ac',methods=['POST'])
@admin_required
def activate_product(product_id):
    db=get_db()
    product=db.execute('SELECT active,name FROM products WHERE id=?',(product_id,)).fetchone()
    if not product:
        abort(404)
    db.execute('UPDATE products SET active=1 WHERE id=?',(product_id,))
    record_admin_audit(
        db,'product_activated','product',product_id,
        {'active':product['active']},{'active':1,'name':product['name']},
    )
    db.commit()
    flash('Ürün satışa açıldı.','success')
    return redirect(url_for('admin_products'))

@app.route('/admin/urun/<int:product_id>/kopyala',methods=['POST'])
@admin_required
def duplicate_product(product_id):
    db=get_db()
    copied_files=[]
    try:
        db.execute('BEGIN IMMEDIATE')
        source=db.execute('SELECT * FROM products WHERE id=?',(product_id,)).fetchone()
        if not source:
            abort(404)
        image_map={}
        image_paths=[]
        if source['image']:
            image_paths.append(source['image'])
        image_rows=db.execute(
            'SELECT * FROM product_images WHERE product_id=? ORDER BY sort_order,id',
            (product_id,),
        ).fetchall()
        image_paths.extend(row['image_path'] for row in image_rows)
        for path in dict.fromkeys(image_paths):
            if not path or os.path.basename(path)!=path:
                continue
            source_path=os.path.join(UPLOAD_DIR,path)
            if not os.path.isfile(source_path):
                continue
            extension=os.path.splitext(path)[1].lower().lstrip('.')
            if extension not in ALLOWED_EXTENSIONS:
                continue
            new_name=uuid.uuid4().hex+'.'+extension
            with open(source_path,'rb') as original:
                contents=original.read(MAX_UPLOAD_BYTES+1)
            if len(contents)>MAX_UPLOAD_BYTES:
                raise ValueError('Product image exceeds the configured maximum size.')
            with open(os.path.join(UPLOAD_DIR,new_name),'xb') as destination:
                destination.write(contents)
            copied_files.append(new_name)
            image_map[path]=new_name
        image=image_map.get(source['image']) if source['image'] else None
        cursor=db.execute(
            'INSERT INTO products(name,code,category_id,brand,model,description,specs,price,stock,image,active,barcode,dealer_discount,is_featured,is_new,warranty,created_at,min_stock,stock_code) '
            'VALUES (?,?,?,?,?,?,?,?,?, ?,0,NULL,?,0,0,?,?,?,NULL)',
            (
                source['name']+' (Kopya)',None,source['category_id'],source['brand'],
                source['model'],source['description'],source['specs'],source['price'],0,image,
                source['dealer_discount'],source['warranty'],datetime.now().astimezone().isoformat(timespec='seconds'),
                source['min_stock'],
            ),
        )
        new_id=cursor.lastrowid
        for row in image_rows:
            new_path=image_map.get(row['image_path'])
            if new_path:
                db.execute(
                    'INSERT INTO product_images(product_id,image_path,sort_order,is_primary) VALUES (?,?,?,?)',
                    (new_id,new_path,row['sort_order'],row['is_primary']),
                )
        db.execute(
            'INSERT INTO product_compatibility(product_id,vehicle_brand,vehicle_model,body_code,year_from,year_to,headlight_type,bulb_type,socket_type,vehicle_body_id,verification_status) '
            'SELECT ?,vehicle_brand,vehicle_model,body_code,year_from,year_to,headlight_type,bulb_type,socket_type,vehicle_body_id,verification_status '
            'FROM product_compatibility WHERE product_id=?',
            (new_id,product_id),
        )
        record_admin_audit(
            db,'product_duplicated','product',new_id,
            {'source_product_id':product_id},
            {'name':source['name']+' (Kopya)','active':0,'stock':0},
        )
        db.commit()
    except Exception:
        db.rollback()
        for filename in copied_files:
            try:
                os.remove(os.path.join(UPLOAD_DIR,filename))
            except FileNotFoundError:
                pass
        raise
    flash('Ürün pasif kopya olarak oluşturuldu. SKU ve stok bilgilerini düzenleyip satışa açabilirsiniz.','success')
    return redirect(url_for('edit_product',product_id=new_id))

def vehicle_catalog_name(field,max_length=100):
    value=request.form.get(field,'').strip()
    if not value or len(value)>max_length:
        abort(400)
    return value

def vehicle_catalog_key(value):
    return unicodedata.normalize('NFKC',value).casefold()

def vehicle_catalog_id(field):
    try:
        value=int(request.form.get(field,''))
    except ValueError:
        abort(400)
    if value<1:
        abort(400)
    return value

def vehicle_catalog_period():
    try:
        year_from=int(request.form.get('production_year_from',''))
        year_to_value=request.form.get('production_year_to','').strip()
        year_to=int(year_to_value) if year_to_value else None
    except ValueError:
        abort(400)
    if not 1900<=year_from<=2200 or (
        year_to is not None and (not 1900<=year_to<=2200 or year_to<year_from)
    ):
        abort(400)
    return year_from,year_to

def vehicle_body_period_conflict(db,model_id,body_code_key,year_from,year_to,exclude_id=None):
    sql=(
        'SELECT id FROM vehicle_bodies WHERE model_id=? AND body_code_key=? '
        'AND production_year_from<=? AND COALESCE(production_year_to,2200)>=?'
    )
    params=[model_id,body_code_key,year_to or 2200,year_from]
    if exclude_id is not None:
        sql+=' AND id<>?'
        params.append(exclude_id)
    return db.execute(sql,params).fetchone() is not None

def sync_vehicle_compatibility_snapshots(db,body_ids):
    for body_id in body_ids:
        db.execute(
            'UPDATE product_compatibility SET '
            'vehicle_brand=(SELECT vbr.name FROM vehicle_bodies vb JOIN vehicle_models vm ON vm.id=vb.model_id '
            'JOIN vehicle_brands vbr ON vbr.id=vm.brand_id WHERE vb.id=?),'
            'vehicle_model=(SELECT vm.name FROM vehicle_bodies vb JOIN vehicle_models vm ON vm.id=vb.model_id WHERE vb.id=?),'
            'body_code=(SELECT body_code FROM vehicle_bodies WHERE id=?),'
            'year_from=(SELECT production_year_from FROM vehicle_bodies WHERE id=?),'
            'year_to=(SELECT production_year_to FROM vehicle_bodies WHERE id=?) '
            'WHERE vehicle_body_id=?',
            (body_id,body_id,body_id,body_id,body_id,body_id),
        )

@app.route('/admin/araclar',methods=['GET','POST'])
@admin_required
def admin_vehicles():
    db=get_db()
    if request.method=='POST':
        action=request.form.get('action','')
        if action not in {
            'add_brand','update_brand','delete_brand',
            'add_model','update_model','delete_model',
            'add_body','update_body','delete_body',
        }:
            abort(400)
        success_message='Araç kataloğu kaydedildi.'
        db.execute('BEGIN IMMEDIATE')
        try:
            if action=='add_brand':
                name=vehicle_catalog_name('name')
                cursor=db.execute(
                    'INSERT INTO vehicle_brands(name,name_key) VALUES (?,?)',
                    (name,vehicle_catalog_key(name)),
                )
                record_admin_audit(db,'vehicle_brand_created','vehicle_brand',cursor.lastrowid,None,{'name':name})
                success_message='Araç markası eklendi.'
            elif action=='update_brand':
                brand_id=vehicle_catalog_id('brand_id')
                old=db.execute('SELECT * FROM vehicle_brands WHERE id=?',(brand_id,)).fetchone()
                if not old:
                    abort(404)
                name=vehicle_catalog_name('name')
                db.execute(
                    'UPDATE vehicle_brands SET name=?,name_key=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',
                    (name,vehicle_catalog_key(name),brand_id),
                )
                body_ids=[row['id'] for row in db.execute(
                    'SELECT vb.id FROM vehicle_bodies vb JOIN vehicle_models vm ON vm.id=vb.model_id '
                    'WHERE vm.brand_id=?',(brand_id,)
                )]
                sync_vehicle_compatibility_snapshots(db,body_ids)
                invalidate_vehicle_light_approvals(db,body_ids)
                record_admin_audit(db,'vehicle_brand_updated','vehicle_brand',brand_id,dict(old),{'name':name})
                success_message='Araç markası güncellendi.'
            elif action=='delete_brand':
                brand_id=vehicle_catalog_id('brand_id')
                old=db.execute('SELECT * FROM vehicle_brands WHERE id=?',(brand_id,)).fetchone()
                if not old:
                    abort(404)
                if db.execute('SELECT 1 FROM vehicle_models WHERE brand_id=? LIMIT 1',(brand_id,)).fetchone():
                    db.rollback()
                    flash('Bu markaya bağlı modeller var; önce modelleri güvenli biçimde kaldırın.','error')
                    return redirect(url_for('admin_vehicles'))
                db.execute('DELETE FROM vehicle_brands WHERE id=?',(brand_id,))
                record_admin_audit(db,'vehicle_brand_deleted','vehicle_brand',brand_id,dict(old),None)
                success_message='Araç markası silindi.'
            elif action=='add_model':
                brand_id=vehicle_catalog_id('brand_id')
                brand=db.execute('SELECT id FROM vehicle_brands WHERE id=?',(brand_id,)).fetchone()
                if not brand:
                    abort(400)
                name=vehicle_catalog_name('name')
                cursor=db.execute(
                    'INSERT INTO vehicle_models(brand_id,name,name_key) VALUES (?,?,?)',
                    (brand_id,name,vehicle_catalog_key(name)),
                )
                record_admin_audit(
                    db,'vehicle_model_created','vehicle_model',cursor.lastrowid,None,
                    {'brand_id':brand_id,'name':name},
                )
                success_message='Araç modeli eklendi.'
            elif action=='update_model':
                model_id=vehicle_catalog_id('model_id')
                old=db.execute(
                    'SELECT vm.*,vbr.name brand_name FROM vehicle_models vm '
                    'JOIN vehicle_brands vbr ON vbr.id=vm.brand_id WHERE vm.id=?',(model_id,)
                ).fetchone()
                if not old:
                    abort(404)
                brand_id=vehicle_catalog_id('brand_id')
                brand=db.execute('SELECT id FROM vehicle_brands WHERE id=?',(brand_id,)).fetchone()
                if not brand:
                    abort(400)
                name=vehicle_catalog_name('name')
                db.execute(
                    'UPDATE vehicle_models SET brand_id=?,name=?,name_key=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',
                    (brand_id,name,vehicle_catalog_key(name),model_id),
                )
                body_ids=[row['id'] for row in db.execute(
                    'SELECT id FROM vehicle_bodies WHERE model_id=?',(model_id,)
                )]
                sync_vehicle_compatibility_snapshots(db,body_ids)
                invalidate_vehicle_light_approvals(db,body_ids)
                record_admin_audit(
                    db,'vehicle_model_updated','vehicle_model',model_id,dict(old),
                    {'brand_id':brand_id,'name':name},
                )
                success_message='Araç modeli güncellendi.'
            elif action=='delete_model':
                model_id=vehicle_catalog_id('model_id')
                old=db.execute('SELECT * FROM vehicle_models WHERE id=?',(model_id,)).fetchone()
                if not old:
                    abort(404)
                if db.execute('SELECT 1 FROM vehicle_bodies WHERE model_id=? LIMIT 1',(model_id,)).fetchone():
                    db.rollback()
                    flash('Bu modele bağlı kasa kayıtları var; önce kasaları güvenli biçimde kaldırın.','error')
                    return redirect(url_for('admin_vehicles'))
                db.execute('DELETE FROM vehicle_models WHERE id=?',(model_id,))
                record_admin_audit(db,'vehicle_model_deleted','vehicle_model',model_id,dict(old),None)
                success_message='Araç modeli silindi.'
            elif action=='add_body':
                model_id=vehicle_catalog_id('model_id')
                model=db.execute('SELECT id FROM vehicle_models WHERE id=?',(model_id,)).fetchone()
                if not model:
                    abort(400)
                body_code=vehicle_catalog_name('body_code')
                body_code_key=vehicle_catalog_key(body_code)
                year_from,year_to=vehicle_catalog_period()
                if vehicle_body_period_conflict(db,model_id,body_code_key,year_from,year_to):
                    db.rollback()
                    flash('Aynı kasa kodu için üretim dönemi çakışıyor.','error')
                    return redirect(url_for('admin_vehicles'))
                cursor=db.execute(
                    'INSERT INTO vehicle_bodies(model_id,body_code,body_code_key,production_year_from,production_year_to) '
                    'VALUES (?,?,?,?,?)',
                    (model_id,body_code,body_code_key,year_from,year_to),
                )
                record_admin_audit(
                    db,'vehicle_body_created','vehicle_body',cursor.lastrowid,None,
                    {'model_id':model_id,'body_code':body_code,'production_year_from':year_from,'production_year_to':year_to},
                )
                success_message='Kasa ve üretim dönemi eklendi.'
            elif action=='update_body':
                body_id=vehicle_catalog_id('body_id')
                old=db.execute(
                    'SELECT vb.*,vm.name model_name,vbr.name brand_name FROM vehicle_bodies vb '
                    'JOIN vehicle_models vm ON vm.id=vb.model_id '
                    'JOIN vehicle_brands vbr ON vbr.id=vm.brand_id WHERE vb.id=?',(body_id,)
                ).fetchone()
                if not old:
                    abort(404)
                model_id=vehicle_catalog_id('model_id')
                model=db.execute('SELECT id FROM vehicle_models WHERE id=?',(model_id,)).fetchone()
                if not model:
                    abort(400)
                body_code=vehicle_catalog_name('body_code')
                body_code_key=vehicle_catalog_key(body_code)
                year_from,year_to=vehicle_catalog_period()
                if vehicle_body_period_conflict(db,model_id,body_code_key,year_from,year_to,body_id):
                    db.rollback()
                    flash('Aynı kasa kodu için üretim dönemi çakışıyor.','error')
                    return redirect(url_for('admin_vehicles'))
                db.execute(
                    'UPDATE vehicle_bodies SET model_id=?,body_code=?,body_code_key=?,production_year_from=?,'
                    'production_year_to=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',
                    (model_id,body_code,body_code_key,year_from,year_to,body_id),
                )
                sync_vehicle_compatibility_snapshots(db,[body_id])
                invalidate_vehicle_light_approvals(db,[body_id])
                record_admin_audit(
                    db,'vehicle_body_updated','vehicle_body',body_id,dict(old),
                    {'model_id':model_id,'body_code':body_code,'production_year_from':year_from,'production_year_to':year_to},
                )
                success_message='Kasa ve üretim dönemi güncellendi.'
            else:
                body_id=vehicle_catalog_id('body_id')
                old=db.execute('SELECT * FROM vehicle_bodies WHERE id=?',(body_id,)).fetchone()
                if not old:
                    abort(404)
                if (
                    db.execute(
                        'SELECT 1 FROM product_compatibility WHERE vehicle_body_id=? LIMIT 1',(body_id,)
                    ).fetchone()
                    or db.execute(
                        'SELECT 1 FROM vehicle_light_configurations WHERE vehicle_body_id=? LIMIT 1',
                        (body_id,),
                    ).fetchone()
                ):
                    db.rollback()
                    flash('Bu kasaya bağlı ürün veya aydınlatma uyumlulukları var; kayıtları korumak için silinemez.','error')
                    return redirect(url_for('admin_vehicles'))
                db.execute('DELETE FROM vehicle_bodies WHERE id=?',(body_id,))
                record_admin_audit(db,'vehicle_body_deleted','vehicle_body',body_id,dict(old),None)
                success_message='Kasa kaydı silindi.'
            db.commit()
        except sqlite3.IntegrityError:
            db.rollback()
            flash('Aynı ad veya üretim başlangıç yılı için kayıt zaten var.','error')
            return redirect(url_for('admin_vehicles'))
        except Exception:
            db.rollback()
            raise
        flash(success_message,'success')
        return redirect(url_for('admin_vehicles'))

    brands=db.execute(
        'SELECT vb.*,COUNT(vm.id) model_count FROM vehicle_brands vb '
        'LEFT JOIN vehicle_models vm ON vm.brand_id=vb.id GROUP BY vb.id ORDER BY vb.name'
    ).fetchall()
    models=db.execute(
        'SELECT vm.*,vbr.name brand_name,COUNT(vb.id) body_count FROM vehicle_models vm '
        'JOIN vehicle_brands vbr ON vbr.id=vm.brand_id '
        'LEFT JOIN vehicle_bodies vb ON vb.model_id=vm.id '
        'GROUP BY vm.id ORDER BY vbr.name,vm.name'
    ).fetchall()
    bodies=db.execute(
        'SELECT vb.*,vm.name model_name,vbr.name brand_name FROM vehicle_bodies vb '
        'JOIN vehicle_models vm ON vm.id=vb.model_id '
        'JOIN vehicle_brands vbr ON vbr.id=vm.brand_id '
        'ORDER BY vbr.name,vm.name,vb.production_year_from,vb.body_code'
    ).fetchall()
    return render_template(
        'admin/vehicles.html',brands=brands,models=models,bodies=bodies,
    )

@app.route('/admin/araclar/api/marka/<int:brand_id>/modeller')
@admin_required
def vehicle_models_for_brand(brand_id):
    db=get_db()
    if not db.execute('SELECT 1 FROM vehicle_brands WHERE id=?',(brand_id,)).fetchone():
        abort(404)
    models=db.execute(
        'SELECT id,brand_id,name FROM vehicle_models WHERE brand_id=? ORDER BY name',
        (brand_id,),
    ).fetchall()
    return jsonify(models=[dict(model) for model in models])

@app.route('/admin/araclar/api/model/<int:model_id>/donemler')
@admin_required
def vehicle_periods_for_model(model_id):
    db=get_db()
    if not db.execute('SELECT 1 FROM vehicle_models WHERE id=?',(model_id,)).fetchone():
        abort(404)
    periods=db.execute(
        'SELECT production_year_from year_from,production_year_to year_to '
        'FROM vehicle_bodies WHERE model_id=? ORDER BY production_year_from,body_code',
        (model_id,),
    ).fetchall()
    return jsonify(periods=[dict(period) for period in periods])

@app.route('/admin/araclar/api/model/<int:model_id>/kasalar')
@admin_required
def vehicle_bodies_for_model_year(model_id):
    try:
        year=int(request.args.get('year',''))
    except ValueError:
        abort(400)
    if not 1900<=year<=2200:
        abort(400)
    db=get_db()
    if not db.execute('SELECT 1 FROM vehicle_models WHERE id=?',(model_id,)).fetchone():
        abort(404)
    bodies=db.execute(
        'SELECT vb.id,vb.body_code,vb.production_year_from year_from,vb.production_year_to year_to,'
        'vm.name vehicle_model,vbr.name vehicle_brand '
        'FROM vehicle_bodies vb JOIN vehicle_models vm ON vm.id=vb.model_id '
        'JOIN vehicle_brands vbr ON vbr.id=vm.brand_id '
        'WHERE vb.model_id=? AND vb.production_year_from<=? '
        'AND (vb.production_year_to IS NULL OR vb.production_year_to>=?) '
        'ORDER BY vb.body_code',
        (model_id,year,year),
    ).fetchall()
    return jsonify(bodies=[dict(body) for body in bodies])

def vehicle_light_source(source_name,source_url,allow_missing=False,allow_partial=False):
    source_name=(source_name or '').strip()
    source_url=(source_url or '').strip()
    if not source_name and not source_url and allow_missing:
        return None,None
    if len(source_name)>200 or len(source_url)>2000 or any(
        char.isspace() or ord(char)<32 for char in source_url
    ):
        abort(400)
    if source_url:
        try:
            parsed=urlparse(source_url)
        except ValueError:
            abort(400)
        if (
            parsed.scheme!='https' or not parsed.hostname
            or parsed.username or parsed.password
        ):
            abort(400)
    if not source_name or not source_url:
        if allow_partial:
            return source_name or None,source_url or None
        abort(400)
    return source_name,source_url

def invalidate_vehicle_light_configuration(db,configuration_id):
    old=db.execute(
        'SELECT * FROM vehicle_light_configurations WHERE id=?',(configuration_id,)
    ).fetchone()
    if not old or (
        old['verification_status']=='unverified' and not old['verified_at']
        and not old['approved_at'] and not old['approved_by']
    ):
        return
    db.execute(
        "UPDATE vehicle_light_configurations SET verification_status='unverified',"
        'verified_at=NULL,approved_at=NULL,approved_by=NULL,updated_at=CURRENT_TIMESTAMP '
        'WHERE id=?',(configuration_id,),
    )
    record_admin_audit(
        db,'vehicle_lighting_invalidated','vehicle_light_configuration',configuration_id,
        dict(old),{'verification_status':'unverified','reason':'Aydınlatma verisi değiştirildi.'},
    )

def invalidate_vehicle_light_approvals(db,body_ids):
    for row in db.execute(
        'SELECT id FROM vehicle_light_configurations WHERE vehicle_body_id IN ({})'.format(
            ','.join('?' for _ in body_ids)
        ),body_ids,
    ).fetchall() if body_ids else []:
        invalidate_vehicle_light_configuration(db,row['id'])

def vehicle_lighting_config_id(body_id):
    configuration_id=vehicle_catalog_id('configuration_id')
    if not get_db().execute(
        'SELECT 1 FROM vehicle_light_configurations WHERE id=? AND vehicle_body_id=?',
        (configuration_id,body_id),
    ).fetchone():
        abort(404)
    return configuration_id

@app.route('/admin/araclar/<int:body_id>/aydinlatma',methods=['GET','POST'])
@admin_required
def admin_vehicle_lighting(body_id):
    db=get_db()
    body=db.execute(
        'SELECT vb.*,vm.name model_name,vbr.name brand_name FROM vehicle_bodies vb '
        'JOIN vehicle_models vm ON vm.id=vb.model_id '
        'JOIN vehicle_brands vbr ON vbr.id=vm.brand_id WHERE vb.id=?',(body_id,)
    ).fetchone()
    if not body:
        abort(404)
    if request.method=='POST':
        action=request.form.get('action','')
        if action not in {
            'add_configuration','update_configuration','add_bulb','remove_bulb',
            'verify_configuration','approve_configuration','reject_configuration',
        }:
            abort(400)
        success_message='Aydınlatma kaydı güncellendi.'
        db.execute('BEGIN IMMEDIATE')
        try:
            if action=='add_configuration':
                name=vehicle_catalog_name('configuration_name',120)
                technology=request.form.get('headlight_technology','')
                optics=request.form.get('headlight_optics','')
                equipment_type=request.form.get('equipment_type','')
                if (
                    technology not in VEHICLE_LIGHT_TECHNOLOGIES
                    or optics not in VEHICLE_LIGHT_OPTICS
                    or equipment_type not in {'factory','optional'}
                ):
                    abort(400)
                source_name,source_url=vehicle_light_source(
                    request.form.get('source_name'),request.form.get('source_url'),
                    allow_missing=True,allow_partial=True,
                )
                notes=request.form.get('notes','').strip()
                if len(notes)>2000:
                    abort(400)
                cursor=db.execute(
                    'INSERT INTO vehicle_light_configurations('
                    'vehicle_body_id,configuration_name,configuration_key,headlight_technology,'
                    'headlight_optics,equipment_type,source_name,source_url,notes) VALUES (?,?,?,?,?,?,?,?,?)',
                    (
                        body_id,name,vehicle_catalog_key(name),technology,optics,equipment_type,
                        source_name,source_url,notes or None,
                    ),
                )
                record_admin_audit(
                    db,'vehicle_lighting_created','vehicle_light_configuration',cursor.lastrowid,None,
                    {
                        'vehicle_body_id':body_id,'configuration_name':name,
                        'headlight_technology':technology,'headlight_optics':optics,
                        'equipment_type':equipment_type,
                        'source_name':source_name,'source_url':source_url,'notes':notes or None,
                    },
                )
                success_message='Aydınlatma donanımı doğrulanmamış olarak eklendi.'
            elif action=='update_configuration':
                configuration_id=vehicle_lighting_config_id(body_id)
                old=db.execute(
                    'SELECT * FROM vehicle_light_configurations WHERE id=?',(configuration_id,)
                ).fetchone()
                name=vehicle_catalog_name('configuration_name',120)
                technology=request.form.get('headlight_technology','')
                optics=request.form.get('headlight_optics','')
                equipment_type=request.form.get('equipment_type','')
                if (
                    technology not in VEHICLE_LIGHT_TECHNOLOGIES
                    or optics not in VEHICLE_LIGHT_OPTICS
                    or equipment_type not in {'factory','optional'}
                ):
                    abort(400)
                source_name,source_url=vehicle_light_source(
                    request.form.get('source_name'),request.form.get('source_url'),
                    allow_missing=True,allow_partial=True,
                )
                notes=request.form.get('notes','').strip()
                if len(notes)>2000:
                    abort(400)
                db.execute(
                    "UPDATE vehicle_light_configurations SET configuration_name=?,configuration_key=?,"
                    "headlight_technology=?,headlight_optics=?,equipment_type=?,source_name=?,source_url=?,notes=?,"
                    "verification_status='unverified',verified_at=NULL,approved_at=NULL,approved_by=NULL,"
                    'updated_at=CURRENT_TIMESTAMP WHERE id=?',
                    (
                        name,vehicle_catalog_key(name),technology,optics,equipment_type,
                        source_name,source_url,notes or None,configuration_id,
                    ),
                )
                record_admin_audit(
                    db,'vehicle_lighting_updated','vehicle_light_configuration',configuration_id,
                    dict(old),{
                        'vehicle_body_id':body_id,'configuration_name':name,
                        'headlight_technology':technology,'headlight_optics':optics,
                        'equipment_type':equipment_type,
                        'source_name':source_name,'source_url':source_url,'notes':notes or None,
                        'verification_status':'unverified',
                    },
                )
                success_message='Kayıt güncellendi; doğrulama ve yönetici onayı kaldırıldı.'
            elif action=='add_bulb':
                configuration_id=vehicle_lighting_config_id(body_id)
                position=request.form.get('position','')
                bulb_type=request.form.get('bulb_type','').strip()
                socket_type=request.form.get('socket_type','').strip()
                if position not in VEHICLE_LIGHT_POSITIONS or not bulb_type or len(bulb_type)>100 or len(socket_type)>100:
                    abort(400)
                cursor=db.execute(
                    'INSERT INTO vehicle_light_bulbs(configuration_id,position,bulb_type,socket_type) '
                    'VALUES (?,?,?,?)',
                    (configuration_id,position,bulb_type,socket_type or None),
                )
                invalidate_vehicle_light_configuration(db,configuration_id)
                record_admin_audit(
                    db,'vehicle_lighting_bulb_created','vehicle_light_bulb',cursor.lastrowid,None,
                    {
                        'configuration_id':configuration_id,'position':position,
                        'bulb_type':bulb_type,'socket_type':socket_type or None,
                    },
                )
                success_message='Lamba konumu eklendi. Kayıt yeniden doğrulanmalı.'
            elif action=='remove_bulb':
                bulb_id=vehicle_catalog_id('bulb_id')
                bulb=db.execute(
                    'SELECT vlb.* FROM vehicle_light_bulbs vlb '
                    'JOIN vehicle_light_configurations vlc ON vlc.id=vlb.configuration_id '
                    'WHERE vlb.id=? AND vlc.vehicle_body_id=?',(bulb_id,body_id)
                ).fetchone()
                if not bulb:
                    abort(404)
                db.execute('DELETE FROM vehicle_light_bulbs WHERE id=?',(bulb_id,))
                invalidate_vehicle_light_configuration(db,bulb['configuration_id'])
                record_admin_audit(
                    db,'vehicle_lighting_bulb_deleted','vehicle_light_bulb',bulb_id,dict(bulb),None,
                )
                success_message='Lamba konumu kaldırıldı. Kayıt yeniden doğrulanmalı.'
            elif action=='verify_configuration':
                configuration_id=vehicle_lighting_config_id(body_id)
                config=db.execute(
                    'SELECT * FROM vehicle_light_configurations WHERE id=?',(configuration_id,)
                ).fetchone()
                vehicle_light_source(config['source_name'],config['source_url'])
                try:
                    verified_at=date.fromisoformat(request.form.get('verified_at','').strip())
                except ValueError:
                    abort(400)
                if verified_at>date.today() or not db.execute(
                    'SELECT 1 FROM vehicle_light_bulbs WHERE configuration_id=? LIMIT 1',
                    (configuration_id,),
                ).fetchone():
                    abort(400)
                db.execute(
                    "UPDATE vehicle_light_configurations SET verification_status='verified',"
                    'verified_at=?,approved_at=NULL,approved_by=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?',
                    (verified_at.isoformat(),configuration_id),
                )
                record_admin_audit(
                    db,'vehicle_lighting_verified','vehicle_light_configuration',configuration_id,
                    dict(config),{'verification_status':'verified','verified_at':verified_at.isoformat()},
                )
                success_message='Kaynakla doğrulandı; müşterilere gösterilmesi için yönetici onayı gerekiyor.'
            elif action=='approve_configuration':
                actor=current_user()
                if actor['role']!='admin' or actor['admin_role']!='super_admin':
                    abort(403)
                configuration_id=vehicle_lighting_config_id(body_id)
                config=db.execute(
                    'SELECT * FROM vehicle_light_configurations WHERE id=?',(configuration_id,)
                ).fetchone()
                vehicle_light_source(config['source_name'],config['source_url'])
                if (
                    config['verification_status']!='verified' or not config['verified_at']
                    or not db.execute(
                        'SELECT 1 FROM vehicle_light_bulbs WHERE configuration_id=? LIMIT 1',
                        (configuration_id,),
                    ).fetchone()
                ):
                    abort(400)
                db.execute(
                    'UPDATE vehicle_light_configurations SET approved_at=CURRENT_TIMESTAMP,'
                    'approved_by=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',
                    (actor['id'],configuration_id),
                )
                record_admin_audit(
                    db,'vehicle_lighting_approved','vehicle_light_configuration',configuration_id,
                    {'verification_status':'verified','approved_at':config['approved_at']},
                    {'verification_status':'verified','approved_by':actor['id']},
                )
                success_message='Yönetici onayı verildi; doğrulanmış kayıt müşterilere açıldı.'
            else:
                actor=current_user()
                if actor['role']!='admin' or actor['admin_role']!='super_admin':
                    abort(403)
                configuration_id=vehicle_lighting_config_id(body_id)
                config=db.execute(
                    'SELECT * FROM vehicle_light_configurations WHERE id=?',(configuration_id,)
                ).fetchone()
                reason=request.form.get('reason','').strip()
                if not reason or len(reason)>1000:
                    abort(400)
                db.execute(
                    "UPDATE vehicle_light_configurations SET verification_status='rejected',"
                    'approved_at=NULL,approved_by=NULL,notes=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',
                    (reason,configuration_id),
                )
                record_admin_audit(
                    db,'vehicle_lighting_rejected','vehicle_light_configuration',configuration_id,
                    dict(config),{'verification_status':'rejected','reason':reason},
                )
                success_message='Kayıt reddedildi ve müşteri kataloğundan kaldırıldı.'
            db.commit()
        except sqlite3.IntegrityError:
            db.rollback()
            flash('Bu konum veya yapılandırma adı zaten kayıtlı.','error')
            return redirect(url_for('admin_vehicle_lighting',body_id=body_id))
        except Exception:
            db.rollback()
            raise
        flash(success_message,'success')
        return redirect(url_for('admin_vehicle_lighting',body_id=body_id))

    configurations=db.execute(
        'SELECT * FROM vehicle_light_configurations WHERE vehicle_body_id=? '
        'ORDER BY configuration_name,id',(body_id,)
    ).fetchall()
    bulbs_by_configuration={}
    for config in configurations:
        bulbs_by_configuration[config['id']]=db.execute(
            'SELECT * FROM vehicle_light_bulbs WHERE configuration_id=? '
            'ORDER BY position',(config['id'],)
        ).fetchall()
    return render_template(
        'admin/vehicle_lighting.html',body=body,configurations=configurations,
        bulbs_by_configuration=bulbs_by_configuration,
        light_technologies=VEHICLE_LIGHT_TECHNOLOGIES,
        bulb_types=VEHICLE_BULB_TYPES,
        light_optics=VEHICLE_LIGHT_OPTICS,
        light_positions=VEHICLE_LIGHT_POSITIONS,
        current_date=date.today().isoformat(),
    )

def vehicle_fitment_submission_form_data():
    brand_name=request.form.get('brand_name','').strip()
    model_name=request.form.get('model_name','').strip()
    body_code=request.form.get('body_code','').strip()
    configuration_name=request.form.get('configuration_name','').strip()
    technology=request.form.get('headlight_technology','')
    optics=request.form.get('headlight_optics','')
    equipment_type=request.form.get('equipment_type','')
    try:
        production_year=int(request.form.get('production_year',''))
    except ValueError:
        abort(400)
    if (
        not brand_name or len(brand_name)>100
        or not model_name or len(model_name)>100
        or not body_code or len(body_code)>100
        or not configuration_name or len(configuration_name)>120
        or not 1900<=production_year<=2200
        or technology not in VEHICLE_LIGHT_TECHNOLOGIES
        or optics not in VEHICLE_LIGHT_OPTICS
        or equipment_type not in VEHICLE_SUBMISSION_EQUIPMENT_TYPES
    ):
        abort(400)
    source_name,source_url=vehicle_light_source(
        request.form.get('source_name'),request.form.get('source_url'),
        allow_missing=True,allow_partial=True,
    )
    notes=request.form.get('notes','').strip()
    if len(notes)>2000:
        abort(400)
    positions=request.form.getlist('lamp_position')
    bulb_types=request.form.getlist('lamp_type')
    socket_types=request.form.getlist('lamp_socket')
    row_count=max(len(positions),len(bulb_types),len(socket_types))
    if row_count>len(VEHICLE_LIGHT_POSITIONS):
        abort(400)
    lamps=[]
    seen_positions=set()
    for index in range(row_count):
        position=positions[index].strip() if index<len(positions) else ''
        bulb_type=bulb_types[index].strip() if index<len(bulb_types) else ''
        socket_type=socket_types[index].strip() if index<len(socket_types) else ''
        if not position and not bulb_type and not socket_type:
            continue
        if (
            position not in VEHICLE_LIGHT_POSITIONS or not bulb_type
            or len(bulb_type)>100 or len(socket_type)>100
            or position in seen_positions
        ):
            abort(400)
        seen_positions.add(position)
        lamps.append({
            'position':position,'bulb_type':bulb_type,'socket_type':socket_type or None,
        })
    if not lamps:
        abort(400)
    return {
        'brand_name':brand_name,'model_name':model_name,
        'production_year':production_year,'body_code':body_code,
        'configuration_name':configuration_name,'headlight_technology':technology,
        'headlight_optics':optics,'equipment_type':equipment_type,
        'source_name':source_name,'source_url':source_url,
        'notes':notes or None,'lamps':lamps,
    }

def matching_vehicle_bodies(db,submission):
    return db.execute(
        'SELECT vb.id,vb.body_code,vb.production_year_from,vb.production_year_to,'
        'vm.name model_name,vbr.name brand_name FROM vehicle_bodies vb '
        'JOIN vehicle_models vm ON vm.id=vb.model_id '
        'JOIN vehicle_brands vbr ON vbr.id=vm.brand_id '
        'WHERE vbr.name_key=? AND vm.name_key=? AND vb.body_code_key=? '
        'AND vb.production_year_from<=? '
        'AND (vb.production_year_to IS NULL OR vb.production_year_to>=?)',
        (
            vehicle_catalog_key(submission['brand_name']),
            vehicle_catalog_key(submission['model_name']),
            vehicle_catalog_key(submission['body_code']),
            submission['production_year'],submission['production_year'],
        ),
    ).fetchall()

@app.route('/arac-aydinlatma',methods=['GET','POST'])
def vehicle_lighting_catalog():
    if request.method=='POST':
        submission=vehicle_fitment_submission_form_data()
        db=get_db()
        user=current_user()
        db.execute('BEGIN IMMEDIATE')
        try:
            cursor=db.execute(
                'INSERT INTO vehicle_fitment_submissions('
                'submitter_user_id,brand_name,model_name,production_year,body_code,'
                'configuration_name,headlight_technology,headlight_optics,equipment_type,'
                'source_name,source_url,notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                (
                    user['id'] if user else None,submission['brand_name'],submission['model_name'],
                    submission['production_year'],submission['body_code'],
                    submission['configuration_name'],submission['headlight_technology'],
                    submission['headlight_optics'],submission['equipment_type'],
                    submission['source_name'],submission['source_url'],submission['notes'],
                ),
            )
            submission_id=cursor.lastrowid
            db.executemany(
                'INSERT INTO vehicle_fitment_submission_lamps('
                'submission_id,position,bulb_type,socket_type) VALUES (?,?,?,?)',
                [
                    (submission_id,lamp['position'],lamp['bulb_type'],lamp['socket_type'])
                    for lamp in submission['lamps']
                ],
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        flash(
            'Araç öneriniz #{} numarasıyla incelemeye alındı. Bilgi onaylanana kadar katalogda gösterilmez.'.format(submission_id),
            'success',
        )
        return redirect(url_for('vehicle_lighting_catalog')+'#vehicle-fitment-suggestion')

    brands=get_db().execute(
        'SELECT DISTINCT vbr.id,vbr.name FROM vehicle_brands vbr '
        'JOIN vehicle_models vm ON vm.brand_id=vbr.id '
        'JOIN vehicle_bodies vb ON vb.model_id=vm.id ORDER BY vbr.name'
    ).fetchall()
    return render_template(
        'vehicle_lighting.html',vehicle_brands=brands,
        light_positions=VEHICLE_LIGHT_POSITIONS,
        light_technologies=VEHICLE_LIGHT_TECHNOLOGIES,
        bulb_types=VEHICLE_BULB_TYPES,
        light_optics=VEHICLE_LIGHT_OPTICS,
        equipment_types=VEHICLE_SUBMISSION_EQUIPMENT_TYPES,
    )

@app.route('/admin/araclar/oneri',methods=['GET','POST'])
@admin_required
def admin_vehicle_fitment_submissions():
    db=get_db()
    if request.method=='POST':
        action=request.form.get('action','')
        if action not in {'save','convert','reject'}:
            abort(400)
        submission_id=vehicle_catalog_id('submission_id')
        db.execute('BEGIN IMMEDIATE')
        try:
            old=db.execute(
                'SELECT * FROM vehicle_fitment_submissions WHERE id=?',(submission_id,)
            ).fetchone()
            if not old:
                abort(404)
            if old['status']!='pending':
                abort(409)
            if action=='reject':
                reason=request.form.get('rejection_reason','').strip()
                if not reason or len(reason)>1000:
                    abort(400)
                actor=current_user()
                db.execute(
                    "UPDATE vehicle_fitment_submissions SET status='rejected',reviewed_by=?,"
                    'reviewed_at=CURRENT_TIMESTAMP,rejection_reason=?,updated_at=CURRENT_TIMESTAMP '
                    'WHERE id=?',
                    (actor['id'],reason,submission_id),
                )
                record_admin_audit(
                    db,'vehicle_fitment_submission_rejected','vehicle_fitment_submission',
                    submission_id,dict(old),{'status':'rejected','rejection_reason':reason},
                )
                success_message='Araç önerisi reddedildi; kayıt geçmişte korundu.'
            else:
                submission=vehicle_fitment_submission_form_data()
                db.execute(
                    'UPDATE vehicle_fitment_submissions SET brand_name=?,model_name=?,'
                    'production_year=?,body_code=?,configuration_name=?,headlight_technology=?,'
                    'headlight_optics=?,equipment_type=?,source_name=?,source_url=?,notes=?,'
                    'updated_at=CURRENT_TIMESTAMP WHERE id=?',
                    (
                        submission['brand_name'],submission['model_name'],
                        submission['production_year'],submission['body_code'],
                        submission['configuration_name'],submission['headlight_technology'],
                        submission['headlight_optics'],submission['equipment_type'],
                        submission['source_name'],submission['source_url'],submission['notes'],
                        submission_id,
                    ),
                )
                db.execute(
                    'DELETE FROM vehicle_fitment_submission_lamps WHERE submission_id=?',
                    (submission_id,),
                )
                db.executemany(
                    'INSERT INTO vehicle_fitment_submission_lamps('
                    'submission_id,position,bulb_type,socket_type) VALUES (?,?,?,?)',
                    [
                        (submission_id,lamp['position'],lamp['bulb_type'],lamp['socket_type'])
                        for lamp in submission['lamps']
                    ],
                )
                if action=='save':
                    record_admin_audit(
                        db,'vehicle_fitment_submission_updated','vehicle_fitment_submission',
                        submission_id,dict(old),submission,
                    )
                    success_message='Öneri düzenlendi ve inceleme bekliyor.'
                else:
                    if submission['equipment_type'] not in {'factory','optional'}:
                        db.rollback()
                        flash('Kataloğa taslak aktarmadan önce donanımın fabrika çıkışı mı opsiyonel mi olduğunu seçin.','error')
                        return redirect(url_for('admin_vehicle_fitment_submissions'))
                    matching_bodies=matching_vehicle_bodies(db,submission)
                    if not matching_bodies:
                        db.rollback()
                        flash('Bu marka, model, yıl ve kasa kataloğa tam eşleşmiyor. Önce araç kataloğunu düzenleyin.','error')
                        return redirect(url_for('admin_vehicle_fitment_submissions'))
                    if len(matching_bodies)>1:
                        db.rollback()
                        flash('Birden fazla katalog kasası eşleşti. Kayıtları ayırmadan önce araç kataloğunu düzenleyin.','error')
                        return redirect(url_for('admin_vehicle_fitment_submissions'))
                    body_id=matching_bodies[0]['id']
                    config_cursor=db.execute(
                        'INSERT INTO vehicle_light_configurations('
                        'vehicle_body_id,configuration_name,configuration_key,headlight_technology,'
                        'headlight_optics,equipment_type,source_name,source_url,notes) '
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (
                            body_id,submission['configuration_name'],
                            vehicle_catalog_key(submission['configuration_name']),
                            submission['headlight_technology'],submission['headlight_optics'],
                            submission['equipment_type'],submission['source_name'],
                            submission['source_url'],submission['notes'],
                        ),
                    )
                    configuration_id=config_cursor.lastrowid
                    db.executemany(
                        'INSERT INTO vehicle_light_bulbs('
                        'configuration_id,position,bulb_type,socket_type) VALUES (?,?,?,?)',
                        [
                            (configuration_id,lamp['position'],lamp['bulb_type'],lamp['socket_type'])
                            for lamp in submission['lamps']
                        ],
                    )
                    actor=current_user()
                    db.execute(
                        "UPDATE vehicle_fitment_submissions SET status='converted',reviewed_by=?,"
                        'reviewed_at=CURRENT_TIMESTAMP,resulting_configuration_id=?,'
                        'updated_at=CURRENT_TIMESTAMP WHERE id=?',
                        (actor['id'],configuration_id,submission_id),
                    )
                    record_admin_audit(
                        db,'vehicle_lighting_draft_from_submission','vehicle_light_configuration',
                        configuration_id,None,{
                            'vehicle_body_id':body_id,
                            'configuration_name':submission['configuration_name'],
                            'verification_status':'unverified',
                            'submission_id':submission_id,
                        },
                    )
                    record_admin_audit(
                        db,'vehicle_fitment_submission_converted','vehicle_fitment_submission',
                        submission_id,dict(old),{
                            'status':'converted','resulting_configuration_id':configuration_id,
                        },
                    )
                    success_message='Öneri katalogda doğrulanmamış taslak oldu. Kaynak doğrulaması ve süper yönetici onayı olmadan yayımlanmaz.'
            db.commit()
        except sqlite3.IntegrityError:
            db.rollback()
            flash('Kayıt çakışması var. Marka/model/kasa veya donanım adı tekrarını kontrol edin.','error')
            return redirect(url_for('admin_vehicle_fitment_submissions'))
        except Exception:
            db.rollback()
            raise
        flash(success_message,'success')
        return redirect(url_for('admin_vehicle_fitment_submissions'))

    status=request.args.get('status','pending')
    if status not in {'pending','converted','rejected','all'}:
        abort(400)
    sql=(
        'SELECT vfs.*,vlc.vehicle_body_id resulting_body_id FROM vehicle_fitment_submissions vfs '
        'LEFT JOIN vehicle_light_configurations vlc ON vlc.id=vfs.resulting_configuration_id'
    )
    params=[]
    if status!='all':
        sql+=' WHERE vfs.status=?'
        params.append(status)
    submissions=db.execute(
        sql+' ORDER BY CASE vfs.status WHEN \'pending\' THEN 0 ELSE 1 END,vfs.created_at DESC,vfs.id DESC',
        params,
    ).fetchall()
    lamps_by_submission={}
    matching_by_submission={}
    for submission in submissions:
        lamps_by_submission[submission['id']]=db.execute(
            'SELECT * FROM vehicle_fitment_submission_lamps WHERE submission_id=? ORDER BY position',
            (submission['id'],),
        ).fetchall()
        if submission['status']=='pending':
            matching_by_submission[submission['id']]=matching_vehicle_bodies(db,submission)
    return render_template(
        'admin/vehicle_fitment_submissions.html',submissions=submissions,
        lamps_by_submission=lamps_by_submission,
        matching_by_submission=matching_by_submission,
        statuses={'pending':'İncelemede','converted':'Doğrulanmamış taslağa aktarıldı','rejected':'Reddedildi'},
        selected_status=status,light_positions=VEHICLE_LIGHT_POSITIONS,
        light_technologies=VEHICLE_LIGHT_TECHNOLOGIES,
        bulb_types=VEHICLE_BULB_TYPES,
        light_optics=VEHICLE_LIGHT_OPTICS,
        equipment_types=VEHICLE_SUBMISSION_EQUIPMENT_TYPES,
    )

@app.route('/api/arac-aydinlatma/marka/<int:brand_id>/modeller')
def public_vehicle_models(brand_id):
    models=get_db().execute(
        'SELECT vm.id,vm.name FROM vehicle_models vm '
        'JOIN vehicle_bodies vb ON vb.model_id=vm.id '
        'WHERE vm.brand_id=? GROUP BY vm.id ORDER BY vm.name',(brand_id,)
    ).fetchall()
    return jsonify(models=[dict(row) for row in models])

@app.route('/api/arac-aydinlatma/model/<int:model_id>/donemler')
def public_vehicle_periods(model_id):
    periods=get_db().execute(
        'SELECT production_year_from year_from,production_year_to year_to '
        'FROM vehicle_bodies WHERE model_id=? ORDER BY production_year_from,body_code',
        (model_id,),
    ).fetchall()
    return jsonify(periods=[dict(row) for row in periods])

@app.route('/api/arac-aydinlatma/model/<int:model_id>/kasalar')
def public_vehicle_bodies(model_id):
    try:
        year=int(request.args.get('year',''))
    except ValueError:
        abort(400)
    if not 1900<=year<=2200:
        abort(400)
    db=get_db()
    bodies=db.execute(
        'SELECT id,body_code,production_year_from year_from,production_year_to year_to '
        'FROM vehicle_bodies WHERE model_id=? AND production_year_from<=? '
        'AND (production_year_to IS NULL OR production_year_to>=?) ORDER BY body_code',
        (model_id,year,year),
    ).fetchall()
    return jsonify(bodies=[dict(row) for row in bodies])

@app.route('/api/arac-aydinlatma/kasa/<int:body_id>')
def public_vehicle_lighting(body_id):
    if not get_db().execute('SELECT 1 FROM vehicle_bodies WHERE id=?',(body_id,)).fetchone():
        abort(404)
    configurations=get_db().execute(
        "SELECT id,configuration_name,headlight_technology,headlight_optics,equipment_type,source_name,"
        'source_url,verified_at FROM vehicle_light_configurations '
        "WHERE vehicle_body_id=? AND verification_status='verified' AND approved_at IS NOT NULL "
        'AND approved_by IS NOT NULL '
        'ORDER BY equipment_type,configuration_name',
        (body_id,),
    ).fetchall()
    result=[]
    for config in configurations:
        item=dict(config)
        item['headlight_optics_label']=VEHICLE_LIGHT_OPTICS[item['headlight_optics']]
        item['lamps']=[
            {
                'position':bulb['position'],
                'position_label':VEHICLE_LIGHT_POSITIONS[bulb['position']],
                'bulb_type':bulb['bulb_type'],
                'socket_type':bulb['socket_type'],
            }
            for bulb in get_db().execute(
                'SELECT position,bulb_type,socket_type FROM vehicle_light_bulbs '
                'WHERE configuration_id=? ORDER BY position',(config['id'],)
            )
        ]
        result.append(item)
    return jsonify(configurations=result)

@app.route('/admin/siparisler')
@admin_required
def admin_orders():
    db=get_db()
    selected_status=request.args.get('status','')
    if selected_status and selected_status not in ORDER_STATUSES:
        abort(400)
    payment_status=request.args.get('payment_status','')
    if payment_status and payment_status not in PAYMENT_STATUS_LABELS:
        abort(400)
    buyer_type=request.args.get('buyer_type','')
    if buyer_type and buyer_type not in {'customer','dealer'}:
        abort(400)
    search=request.args.get('q','').strip()[:100]
    date_from=request.args.get('date_from','').strip()
    date_to=request.args.get('date_to','').strip()
    for selected_date in (date_from,date_to):
        if selected_date:
            try:
                datetime.strptime(selected_date,'%Y-%m-%d')
            except ValueError:
                abort(400)
    clauses=[]
    params=[]
    if selected_status:
        clauses.append('o.status=?')
        params.append(selected_status)
    if payment_status:
        clauses.append('o.payment_status=?')
        params.append(payment_status)
    if buyer_type:
        clauses.append('o.buyer_type=?')
        params.append(buyer_type)
    if date_from:
        clauses.append("date(o.created_at,'localtime')>=?")
        params.append(date_from)
    if date_to:
        clauses.append("date(o.created_at,'localtime')<=?")
        params.append(date_to)
    if search:
        clauses.append('(o.order_no LIKE ? OR o.name LIKE ? OR o.phone LIKE ?)')
        pattern='%'+search+'%'
        params.extend([pattern,pattern,pattern])
    where=' WHERE '+' AND '.join(clauses) if clauses else ''
    page_value=request.args.get('page','1')
    try:
        page=max(1,int(page_value))
    except ValueError:
        abort(400)
    per_page=100
    filtered_count=db.execute('SELECT COUNT(*) FROM orders o'+where,params).fetchone()[0]
    pages=max(1,(filtered_count+per_page-1)//per_page)
    page=min(page,pages)
    orders=db.execute(
        'SELECT o.*,COALESCE((SELECT SUM(i.quantity) FROM order_items i WHERE i.order_id=o.id),0) item_count '
        'FROM orders o'+where+' ORDER BY o.id DESC LIMIT ? OFFSET ?',
        params+[per_page,(page-1)*per_page],
    ).fetchall()
    counts={
        status:db.execute('SELECT COUNT(*) FROM orders WHERE status=?',(status,)).fetchone()[0]
        for status in ORDER_STATUSES
    }
    return render_template(
        'admin/orders.html',orders=orders,statuses=ORDER_STATUSES,
        counts=counts,selected_status=selected_status,payment_status=payment_status,
        buyer_type=buyer_type,search=search,date_from=date_from,date_to=date_to,
        page=page,pages=pages,filtered_count=filtered_count,
        payment_statuses=PAYMENT_STATUS_LABELS,
        total_count=db.execute('SELECT COUNT(*) FROM orders').fetchone()[0],
    )

@app.route('/admin/siparis/<int:order_id>')
@admin_required
def admin_order_detail(order_id):
    db=get_db()
    order=db.execute(
        'SELECT o.*,u.email customer_email,u.company customer_company '
        'FROM orders o LEFT JOIN users u ON u.id=o.user_id WHERE o.id=?',
        (order_id,),
    ).fetchone()
    if not order:
        abort(404)
    items=db.execute('SELECT * FROM order_items WHERE order_id=? ORDER BY id',(order_id,)).fetchall()
    history=db.execute(
        'SELECT h.*,u.name actor_name FROM order_status_history h '
        'LEFT JOIN users u ON u.id=h.actor_user_id WHERE h.order_id=? ORDER BY h.id',
        (order_id,),
    ).fetchall()
    return render_template(
        'admin/order_detail.html',order=order,items=items,history=history,
        statuses=ORDER_STATUSES,
    )

@app.route('/admin/siparis/<int:order_id>/yazdir')
@admin_required
def print_admin_order(order_id):
    db=get_db()
    order=db.execute(
        'SELECT o.*,u.email customer_email,u.company customer_company '
        'FROM orders o LEFT JOIN users u ON u.id=o.user_id WHERE o.id=?',
        (order_id,),
    ).fetchone()
    if not order:
        abort(404)
    items=db.execute('SELECT * FROM order_items WHERE order_id=? ORDER BY id',(order_id,)).fetchall()
    return render_template('admin/order_print.html',order=order,items=items)

@app.route('/admin/siparis/<int:order_id>/durum',methods=['POST'])
@admin_required
def update_order_status(order_id):
    target=request.form.get('status','')
    if target not in ORDER_STATUSES:
        abort(400)
    db=get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        order=db.execute('SELECT * FROM orders WHERE id=?',(order_id,)).fetchone()
        if not order:
            abort(404)
        current=order['status']
        if current in ORDER_TERMINAL_STATUSES:
            db.rollback()
            flash('İptal edilmiş sipariş terminal durumdadır ve değiştirilemez.','error')
            return redirect(url_for('admin_order_detail',order_id=order_id))
        if target==current:
            db.commit()
            return redirect(url_for('admin_order_detail',order_id=order_id))
        allowed_transitions=STATUS_TRANSITIONS.get(current,set())
        if target not in allowed_transitions:
            db.rollback()
            flash('Bu sipariş durumu geçişine izin verilmiyor.','error')
            return redirect(url_for('admin_order_detail',order_id=order_id))

        if target=='İptal Edildi':
            reason=request.form.get('cancellation_reason','').strip()
            if not reason:
                reason=request.form.get('note','').strip()
            if not reason or len(reason)>1000:
                db.rollback()
                flash('Sipariş iptali için en fazla 1000 karakterlik bir neden girilmelidir.','error')
                return redirect(url_for('admin_order_detail',order_id=order_id))
            requires_confirmation=(
                order['payment_status']=='approved'
                or current in {'Ödeme Onaylandı','Hazırlanıyor','Kargoya Verildi'}
            )
            if requires_confirmation and request.form.get('admin_cancel_confirm')!='on':
                db.rollback()
                flash('Ödeme alınmış veya kargolanmış sipariş iptali yönetici onayı gerektirir.','error')
                return redirect(url_for('admin_order_detail',order_id=order_id))
            error=cancel_order_record(
                db,order,reason,current_user()['id'],is_admin=True,
            )
            if error:
                db.rollback()
                flash(error,'error')
                return redirect(url_for('admin_order_detail',order_id=order_id))
        else:
            note=request.form.get('note','').strip()[:2000]
            payment_status=order['payment_status']
            if target=='Ödeme Bekleniyor':
                payment_status='pending'
            elif target=='Ödeme Kontrol Ediliyor':
                payment_status='checking'
            elif target=='Ödeme Onaylandı':
                payment_status='approved'
            db.execute(
                'UPDATE orders SET status=?,payment_status=? WHERE id=?',
                (target,payment_status,order_id),
            )
            db.execute(
                'INSERT INTO order_status_history(order_id,actor_user_id,from_status,to_status,note) VALUES (?,?,?,?,?)',
                (order_id,current_user()['id'],current,target,note or None),
            )
            record_admin_audit(
                db,'order_status_changed','order',order_id,
                {'status':current,'payment_status':order['payment_status'],'stock_state':order['stock_state']},
                {'status':target,'payment_status':payment_status,'stock_state':order['stock_state'],'note':note or None},
            )
            notify_order_customer(
                db,order,'order_status_changed',
                'Sipariş durumunuz "{}" olarak güncellendi.'.format(target),
            )
        db.commit()
    except Exception:
        db.rollback()
        raise
    flash('Sipariş durumu güncellendi.','success')
    return redirect(url_for('admin_order_detail',order_id=order_id))

@app.route('/admin/stok-hareketleri')
@admin_required
def admin_stock_movements():
    rows=get_db().execute(
        'SELECT sm.*,u.name actor_name FROM stock_movements sm '
        'LEFT JOIN users u ON u.id=sm.actor_user_id ORDER BY sm.id DESC LIMIT 500'
    ).fetchall()
    return render_template(
        'admin/stock_movements.html',rows=rows,
        movement_labels=STOCK_MOVEMENT_LABELS,
    )

@app.route('/admin/bayiler')
@admin_required
def admin_dealers():
    search=request.args.get('q','').strip()[:100]
    status=request.args.get('status','')
    if status and status not in {'pending','approved','rejected','active','inactive'}:
        abort(400)
    clauses=["(u.role='dealer' OR u.dealer_status!='none')"]
    params=[]
    if search:
        clauses.append('(u.name LIKE ? OR u.company LIKE ? OR u.email LIKE ? OR u.phone LIKE ?)')
        pattern='%'+search+'%'
        params.extend([pattern,pattern,pattern,pattern])
    if status=='active':
        clauses.append('u.active=1')
    elif status=='inactive':
        clauses.append('u.active=0')
    elif status:
        clauses.append('u.dealer_status=?')
        params.append(status)
    users=get_db().execute(
        'SELECT u.*,COUNT(o.id) order_count,'
        "COALESCE(SUM(CASE WHEN o.status!='İptal Edildi' THEN o.total ELSE 0 END),0) purchase_total "
        'FROM users u LEFT JOIN orders o ON o.user_id=u.id WHERE '+
        ' AND '.join(clauses)+' GROUP BY u.id ORDER BY u.id DESC LIMIT 500',
        params,
    ).fetchall()
    return render_template('admin/dealers.html',users=users,search=search,status=status)

@app.route('/admin/ara')
@admin_required
def admin_search():
    query=request.args.get('q','').strip()[:100]
    products=[]
    orders=[]
    customers=[]
    if query:
        pattern='%'+query+'%'
        permissions=admin_permissions_for(current_user())
        if 'products' in permissions:
            products=get_db().execute(
                'SELECT id,name,code,stock_code FROM products WHERE name LIKE ? OR code LIKE ? OR stock_code LIKE ? OR barcode LIKE ? ORDER BY id DESC LIMIT 10',
                (pattern,pattern,pattern,pattern),
            ).fetchall()
        if 'orders' in permissions:
            orders=get_db().execute(
                'SELECT id,order_no,name,phone,status,total FROM orders WHERE order_no LIKE ? OR name LIKE ? OR phone LIKE ? ORDER BY id DESC LIMIT 10',
                (pattern,pattern,pattern),
            ).fetchall()
        if 'customers' in permissions:
            customers=get_db().execute(
                "SELECT id,name,email,phone,role FROM users WHERE role IN ('customer','dealer') AND (name LIKE ? OR email LIKE ? OR phone LIKE ? OR company LIKE ?) ORDER BY id DESC LIMIT 10",
                (pattern,pattern,pattern,pattern),
            ).fetchall()
    return render_template('admin/search.html',query=query,products=products,orders=orders,customers=customers)

@app.route('/admin/musteriler')
@admin_required
def admin_customers():
    db=get_db()
    search=request.args.get('q','').strip()[:100]
    customer_type=request.args.get('type','')
    if customer_type and customer_type not in {'customer','dealer'}:
        abort(400)
    clauses=["u.role IN ('customer','dealer')"]
    params=[]
    if customer_type:
        clauses.append('u.role=?')
        params.append(customer_type)
    if search:
        clauses.append('(u.name LIKE ? OR u.email LIKE ? OR u.phone LIKE ? OR u.company LIKE ?)')
        pattern='%'+search+'%'
        params.extend([pattern,pattern,pattern,pattern])
    where=' WHERE '+' AND '.join(clauses)
    rows=db.execute(
        'SELECT u.*,COUNT(o.id) order_count,'
        "COALESCE(SUM(CASE WHEN o.status!='İptal Edildi' THEN o.total ELSE 0 END),0) purchase_total "
        'FROM users u LEFT JOIN orders o ON o.user_id=u.id'+where+
        ' GROUP BY u.id ORDER BY u.id DESC LIMIT 500',
        params,
    ).fetchall()
    return render_template('admin/customers.html',customers=rows,search=search,customer_type=customer_type)

@app.route('/admin/musteri/<int:user_id>')
@admin_required
def admin_customer_detail(user_id):
    db=get_db()
    customer=db.execute(
        "SELECT * FROM users WHERE id=? AND role IN ('customer','dealer')",
        (user_id,),
    ).fetchone()
    if not customer:
        abort(404)
    orders=db.execute('SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 200',(user_id,)).fetchall()
    totals=db.execute(
        "SELECT COUNT(*) count,COALESCE(SUM(CASE WHEN status!='İptal Edildi' THEN total ELSE 0 END),0) amount "
        'FROM orders WHERE user_id=?',(user_id,),
    ).fetchone()
    return render_template('admin/customer_detail.html',customer=customer,orders=orders,totals=totals)

@app.route('/admin/bayi/<int:user_id>')
@admin_required
def admin_dealer_detail(user_id):
    db=get_db()
    customer=db.execute(
        "SELECT * FROM users WHERE id=? AND (role='dealer' OR dealer_status!='none')",
        (user_id,),
    ).fetchone()
    if not customer:
        abort(404)
    orders=db.execute('SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 200',(user_id,)).fetchall()
    totals=db.execute(
        "SELECT COUNT(*) count,COALESCE(SUM(CASE WHEN status!='İptal Edildi' THEN total ELSE 0 END),0) amount "
        'FROM orders WHERE user_id=?',(user_id,),
    ).fetchone()
    return render_template(
        'admin/customer_detail.html',customer=customer,orders=orders,
        totals=totals,dealer_detail=True,
    )

@app.route('/admin/musteri/<int:user_id>/aktiflik',methods=['POST'])
@admin_required
def toggle_customer_active(user_id):
    db=get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        customer=db.execute(
            "SELECT id,active FROM users WHERE id=? AND role IN ('customer','dealer')",
            (user_id,),
        ).fetchone()
        if not customer:
            abort(404)
        if customer['id']==current_user()['id']:
            abort(400)
        active=0 if customer['active'] else 1
        db.execute('UPDATE users SET active=? WHERE id=?',(active,user_id))
        record_admin_audit(
            db,'account_status_changed','user',user_id,
            {'active':customer['active']},{'active':active},
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    flash('Hesap durumu güncellendi.','success')
    return redirect(request.referrer or url_for('admin_customers'))

@app.route('/admin/bayi/<int:user_id>/<action>',methods=['POST'])
@admin_required
def dealer_action(user_id,action):
    if action not in {'approve','reject','toggle','discount'}:
        abort(404)
    db=get_db()
    db.execute('BEGIN IMMEDIATE')
    user=db.execute(
        "SELECT * FROM users WHERE id=? AND (role='dealer' OR dealer_status!='none')",
        (user_id,),
    ).fetchone()
    if not user:
        abort(404)
    old={
        'role':user['role'],'dealer_status':user['dealer_status'],
        'active':user['active'],'dealer_discount':user['dealer_discount'],
    }
    if action=='approve': db.execute("UPDATE users SET role='dealer',dealer_status='approved' WHERE id=?",(user_id,))
    elif action=='reject': db.execute("UPDATE users SET role='customer',dealer_status='rejected' WHERE id=?",(user_id))
    elif action=='toggle':
        u=db.execute('SELECT active FROM users WHERE id=?',(user_id,)).fetchone(); db.execute('UPDATE users SET active=? WHERE id=?',(0 if u['active'] else 1,user_id))
    elif action=='discount':
        try:
            discount=float(request.form.get('discount',''))
        except ValueError:
            abort(400)
        if not DEALER_DISCOUNT_MIN<=discount<=DEALER_DISCOUNT_MAX:
            abort(400)
        db.execute('UPDATE users SET dealer_discount=? WHERE id=?',(discount,user_id))
    updated=db.execute(
        'SELECT role,dealer_status,active,dealer_discount FROM users WHERE id=?',(user_id,)
    ).fetchone()
    record_admin_audit(db,'dealer_'+action,'user',user_id,old,dict(updated))
    db.commit(); return redirect(url_for('admin_dealers'))

@app.route('/admin/talepler')
@admin_required
def admin_repairs():
    db=get_db()
    status=request.args.get('status','')
    search=request.args.get('q','').strip()[:100]
    if status and status not in REPAIR_STATUSES and status not in {'Yeni','İletişime Geçildi','Onaylandı','İptal'}:
        abort(400)
    clauses=[]; params=[]
    if status:
        clauses.append('r.status=?'); params.append(status)
    if search:
        clauses.append('(r.ticket_no LIKE ? OR r.name LIKE ? OR r.phone LIKE ? OR r.brand LIKE ? OR r.model LIKE ?)')
        params.extend(['%{}%'.format(search)]*5)
    sql='SELECT r.* FROM repairs r'
    if clauses:
        sql+=' WHERE '+' AND '.join(clauses)
    rows=db.execute(sql+' ORDER BY r.id DESC',params).fetchall()
    return render_template('admin/repairs.html',rows=rows,statuses=REPAIR_STATUSES,status=status,search=search)

@app.route('/admin/talep/<int:repair_id>/durum',methods=['POST'])
@admin_required
def update_repair_status(repair_id):
    status=request.form.get('status','')
    if status not in REPAIR_STATUSES:
        abort(400)
    db=get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        repair=db.execute('SELECT * FROM repairs WHERE id=?',(repair_id,)).fetchone()
        if not repair:
            abort(404)
        if repair['status'] in REPAIR_TERMINAL_STATUSES:
            db.rollback()
            flash('İptal edilmiş tamir talebi terminal durumdadır ve değiştirilemez.','error')
            return redirect(url_for('admin_repair_detail',repair_id=repair_id))
        if status==repair['status']:
            db.commit()
            return redirect(url_for('admin_repair_detail',repair_id=repair_id))
        note=request.form.get('note','').strip()[:2000]
        reason=''
        if status=='İptal Edildi':
            reason=request.form.get('cancellation_reason','').strip() or note
            if not reason or len(reason)>1000:
                db.rollback()
                flash('Tamir talebi iptali için en fazla 1000 karakterlik bir neden girilmelidir.','error')
                return redirect(url_for('admin_repair_detail',repair_id=repair_id))
            note=reason
        old={
            'status':repair['status'],'admin_notes':repair['admin_notes'],
            'cancel_reason':repair['cancel_reason'],
        }
        notes=repair['admin_notes'] or ''
        if note:
            notes=(notes+'\n' if notes else '')+note
        db.execute(
            'UPDATE repairs SET status=?,admin_notes=?,cancel_reason=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',
            (status,notes,reason or repair['cancel_reason'],repair_id),
        )
        actor=current_user()
        db.execute(
            'INSERT INTO repair_status_history(repair_id,actor_user_id,from_status,to_status,note) VALUES (?,?,?,?,?)',
            (repair_id,actor['id'],repair['status'],status,note or None),
        )
        record_admin_audit(
            db,'repair_status_changed','repair',repair_id,old,
            {'status':status,'admin_notes':notes,'cancel_reason':reason or repair['cancel_reason']},
        )
        notify_repair_customer(
            db,repair,'repair_status_changed',
            'Tamir talebinizin durumu "{}" olarak güncellendi.'.format(status)
            +(' Neden: {}'.format(reason) if reason else ''),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return redirect(url_for('admin_repair_detail',repair_id=repair_id))

@app.route('/admin/talep/<int:repair_id>')
@admin_required
def admin_repair_detail(repair_id):
    db=get_db()
    repair=db.execute('SELECT * FROM repairs WHERE id=?',(repair_id,)).fetchone()
    if not repair:
        abort(404)
    history=db.execute(
        'SELECT h.*,u.name actor_name FROM repair_status_history h '
        'LEFT JOIN users u ON u.id=h.actor_user_id WHERE h.repair_id=? ORDER BY h.id',
        (repair_id,),
    ).fetchall()
    whatsapp='https://wa.me/{}'.format(re.sub(r'\D','',repair['phone'] or ''))
    return render_template(
        'admin/repair_detail.html',repair=repair,history=history,
        statuses=REPAIR_STATUSES,whatsapp_url=whatsapp,
    )

@app.route('/admin/staff')
@super_admin_required
def admin_staff():
    db=get_db()
    staff=db.execute(
        "SELECT u.id,u.name,u.email,u.active,u.admin_role,u.created_at,r.role_name "
        "FROM users u LEFT JOIN admin_roles r ON r.role_key=u.admin_role "
        "WHERE u.role IN ('admin','staff') ORDER BY u.id"
    ).fetchall()
    roles=db.execute('SELECT * FROM admin_roles ORDER BY is_system DESC,role_name').fetchall()
    role_permissions={
        role['role_key']:json.loads(role['permissions_json'])
        for role in roles
    }
    return render_template(
        'admin/staff.html',staff=staff,roles=roles,
        permissions=ADMIN_PERMISSION_KEYS,role_permissions=role_permissions,
    )

@app.route('/admin/staff/create',methods=['POST'])
@super_admin_required
def create_admin_staff():
    name=request.form.get('name','').strip()[:120]
    email=request.form.get('email','').strip().lower()[:254]
    password=request.form.get('password','')
    role_key=request.form.get('admin_role','')
    if not name or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email) or len(password)<12:
        abort(400)
    db=get_db()
    if not db.execute('SELECT 1 FROM admin_roles WHERE role_key=?',(role_key,)).fetchone():
        abort(400)
    try:
        db.execute('BEGIN IMMEDIATE')
        cursor=db.execute(
            "INSERT INTO users(name,email,password,role,active,admin_role,created_at) VALUES (?,?,?,'staff',1,?,CURRENT_TIMESTAMP)",
            (name,email,generate_password_hash(password),role_key),
        )
        record_admin_audit(
            db,'staff_created','user',cursor.lastrowid,None,
            {'name':name,'email':email,'admin_role':role_key},
        )
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        flash('Bu e-posta adresi zaten kullanılıyor.','error')
        return redirect(url_for('admin_staff'))
    except Exception:
        db.rollback()
        raise
    flash('Personel hesabı oluşturuldu.','success')
    return redirect(url_for('admin_staff'))

@app.route('/admin/staff/<int:user_id>/aktiflik',methods=['POST'])
@super_admin_required
def toggle_staff_active(user_id):
    if current_user()['id']==user_id:
        abort(400)
    db=get_db()
    target=db.execute(
        "SELECT id,role,admin_role,active FROM users WHERE id=? AND role IN ('admin','staff')",
        (user_id,),
    ).fetchone()
    if not target or (target['role']=='admin' and target['admin_role']=='super_admin'):
        abort(404)
    active=0 if target['active'] else 1
    db.execute('UPDATE users SET active=? WHERE id=?',(active,user_id))
    record_admin_audit(
        db,'staff_account_status_changed','user',user_id,
        {'active':target['active']},{'active':active},
    )
    db.commit()
    return redirect(url_for('admin_staff'))

@app.route('/admin/staff/<int:user_id>/rol',methods=['POST'])
@super_admin_required
def assign_staff_role(user_id):
    if current_user()['id']==user_id:
        abort(400)
    role_key=request.form.get('admin_role','')
    db=get_db()
    target=db.execute(
        "SELECT id,role,admin_role FROM users WHERE id=? AND role IN ('admin','staff')",
        (user_id,),
    ).fetchone()
    if not target or (target['role']=='admin' and target['admin_role']=='super_admin'):
        abort(404)
    role=db.execute('SELECT role_key FROM admin_roles WHERE role_key=?',(role_key,)).fetchone()
    if not role:
        abort(400)
    db.execute('UPDATE users SET admin_role=? WHERE id=?',(role_key,user_id))
    record_admin_audit(
        db,'staff_role_changed','user',user_id,
        {'admin_role':target['admin_role']},{'admin_role':role_key},
    )
    db.commit()
    return redirect(url_for('admin_staff'))

@app.route('/admin/staff/<int:user_id>/sifre',methods=['POST'])
@super_admin_required
def reset_staff_password(user_id):
    password=request.form.get('password','')
    if len(password)<12:
        abort(400)
    db=get_db()
    target=db.execute(
        "SELECT id,role,admin_role FROM users WHERE id=? AND role IN ('admin','staff')",
        (user_id,),
    ).fetchone()
    if not target or (target['role']=='admin' and target['admin_role']=='super_admin'):
        abort(404)
    db.execute('UPDATE users SET password=? WHERE id=?',(generate_password_hash(password),user_id))
    record_admin_audit(db,'staff_password_reset','user',user_id,None,{'password':'[hash updated]'})
    db.commit()
    flash('Hesap parolası güncellendi.','success')
    return redirect(url_for('admin_staff'))

@app.route('/admin/roles/create',methods=['POST'])
@super_admin_required
def create_admin_role():
    name=request.form.get('role_name','').strip()[:80]
    raw_key=request.form.get('role_key','').strip().lower()
    role_key=re.sub(r'[^a-z0-9_-]+','_',raw_key).strip('_-')[:40]
    permissions=sorted(set(request.form.getlist('permissions')).intersection(ADMIN_PERMISSION_KEYS))
    if not name or not role_key or role_key=='super_admin':
        abort(400)
    db=get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        db.execute(
            'INSERT INTO admin_roles(role_key,role_name,permissions_json,is_system) VALUES (?,?,?,0)',
            (role_key,name,json.dumps(permissions)),
        )
        record_admin_audit(
            db,'admin_role_created','admin_role',role_key,None,
            {'role_name':name,'permissions':permissions},
        )
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        flash('Rol anahtarı veya adı zaten kullanılıyor.','error')
        return redirect(url_for('admin_staff'))
    except Exception:
        db.rollback()
        raise
    return redirect(url_for('admin_staff'))

@app.route('/admin/roles/<role_key>',methods=['POST'])
@super_admin_required
def update_admin_role(role_key):
    if role_key=='super_admin':
        abort(400)
    db=get_db()
    role=db.execute('SELECT * FROM admin_roles WHERE role_key=?',(role_key,)).fetchone()
    if not role:
        abort(404)
    name=request.form.get('role_name','').strip()[:80]
    permissions=sorted(set(request.form.getlist('permissions')).intersection(ADMIN_PERMISSION_KEYS))
    if not name:
        abort(400)
    old={'role_name':role['role_name'],'permissions':json.loads(role['permissions_json'])}
    new={'role_name':name,'permissions':permissions}
    try:
        db.execute('BEGIN IMMEDIATE')
        db.execute(
            'UPDATE admin_roles SET role_name=?,permissions_json=? WHERE role_key=?',
            (name,json.dumps(permissions),role_key),
        )
        record_admin_audit(db,'admin_role_updated','admin_role',role_key,old,new)
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        flash('Bu rol adı zaten kullanılıyor.','error')
        return redirect(url_for('admin_staff'))
    except Exception:
        db.rollback()
        raise
    return redirect(url_for('admin_staff'))

@app.route('/admin/audit')
@super_admin_required
def admin_audit():
    db=get_db()
    action=request.args.get('action','').strip()[:100]
    params=[]
    sql='SELECT * FROM admin_audit_logs'
    if action:
        sql+=' WHERE action LIKE ?'; params.append('%{}%'.format(action))
    rows=db.execute(sql+' ORDER BY id DESC LIMIT 200',params).fetchall()
    return render_template('admin/audit.html',rows=rows,action=action)

@app.route('/admin/ayarlar',methods=['GET','POST'])
@admin_required
def admin_settings():
    db=get_db()
    if request.method=='POST':
        allowed={
            'business_name':120,'email':254,'phone1':40,'phone2':40,'whatsapp':20,
            'address':1000,'map_url':500,'hours':300,'instagram':300,'facebook':300,
            'tiktok':300,'youtube':300,'banner_title':300,'banner_description':1500,
            'banner_button_text':80,'banner_button_url':500,'featured_categories':500,
            'campaign_title':160,'campaign_description':1000,'bank_name':120,
            'account_name':160,'iban':64,'transfer_note':1000,'shipping_text':2000,
            'warranty_text':5000,'privacy_text':10000,'terms_text':10000,
        }
        updates={
            key:request.form.get(key,'').strip()[:limit]
            for key,limit in allowed.items() if key in request.form
        }
        for key in ('map_url','instagram','facebook','tiktok','youtube'):
            value=updates.get(key)
            if value and not re.fullmatch(r'https://[^\s]+',value,re.IGNORECASE):
                abort(400)
        button_url=updates.get('banner_button_url')
        if button_url and not (
            (button_url.startswith('/') and not button_url.startswith('//'))
            or re.fullmatch(r'https://[^\s]+',button_url,re.IGNORECASE)
        ):
            abort(400)
        whatsapp=updates.get('whatsapp')
        if whatsapp and not whatsapp.isdigit():
            abort(400)
        uploaded={}
        for form_key,setting_key in (('logo_upload','logo'),('banner_upload','banner_image')):
            image=request.files.get(form_key)
            if image and image.filename:
                filename=save_image_upload(image)
                if not filename:
                    for saved_filename in uploaded.values():
                        try:
                            os.remove(os.path.join(UPLOAD_DIR,saved_filename))
                        except FileNotFoundError:
                            pass
                    flash('Logo ve banner için geçerli PNG, JPEG veya WebP görseli yükleyin.','error')
                    return redirect(url_for('admin_settings'))
                uploaded[setting_key]=filename
        updates.update(uploaded)
        old={key:settings().get(key,'') for key in updates}
        try:
            db.execute('BEGIN IMMEDIATE')
            db.executemany(
                'INSERT INTO settings(key,value) VALUES (?,?) '
                'ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                list(updates.items()),
            )
            record_admin_audit(db,'site_settings_updated','settings','site',old,updates)
            db.commit()
        except Exception:
            db.rollback()
            for filename in uploaded.values():
                try:
                    os.remove(os.path.join(UPLOAD_DIR,filename))
                except FileNotFoundError:
                    pass
            raise
        flash('Site ayarları kaydedildi.','success')
        return redirect(url_for('admin_settings'))
    s=settings(); return render_template('admin/settings.html',s=s)

@app.route('/static/uploads/<path:filename>')
def uploaded_file(filename):
    repair_upload=get_db().execute(
        'SELECT 1 FROM repairs WHERE photo=? LIMIT 1',(filename,)
    ).fetchone()
    if repair_upload:
        u=current_user()
        if not u or 'repairs' not in admin_permissions_for(u):
            abort(403)
    extension = filename.rsplit('.', 1)[-1].lower()
    mime_types = {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'webp': 'image/webp'}
    if extension not in mime_types:
        abort(404)
    response = send_from_directory(UPLOAD_DIR, filename, mimetype=mime_types[extension])
    response.headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response

@app.route('/api/health')
def health(): return jsonify({'status':'ok','database':os.path.exists(DB_PATH)})

if __name__=='__main__':
    app.run(host='127.0.0.1',port=5000,debug=False)
