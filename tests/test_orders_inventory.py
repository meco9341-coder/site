import os
import re
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

os.environ['SECRET_KEY'] = 'test-secret-key-with-at-least-32-characters'
os.environ['ADMIN_PASSWORD'] = 'TestAdminPassword!2026'
os.environ['APP_ENV'] = 'test'

from werkzeug.security import generate_password_hash
from app import app as flask_app, get_db, init_db


class OrderInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, 'orders.sqlite3')
        self.upload_dir = os.path.join(self.temp_dir.name, 'uploads')
        os.makedirs(self.upload_dir)
        self.db_patch = patch('app.DB_PATH', self.db_path)
        self.upload_patch = patch('app.UPLOAD_DIR', self.upload_dir)
        self.db_patch.start()
        self.upload_patch.start()
        self.old_testing = flask_app.config.get('TESTING')
        flask_app.config['TESTING'] = False
        with flask_app.app_context():
            init_db()

    def tearDown(self):
        flask_app.config['TESTING'] = self.old_testing
        self.db_patch.stop()
        self.upload_patch.stop()
        self.temp_dir.cleanup()

    def create_user(self, email, dealer=False, discount=20):
        with flask_app.app_context():
            db=get_db()
            cursor=db.execute(
                'INSERT INTO users(name,email,password,role,dealer_status,dealer_discount) VALUES (?,?,?,?,?,?)',
                (
                    email,email,generate_password_hash('CustomerPassword!2026'),
                    'dealer' if dealer else 'customer','approved' if dealer else 'none',discount,
                ),
            )
            db.commit()
            return cursor.lastrowid

    def create_product(self, stock=5, price=100, code='SKU-100', name='Test lamp', min_stock=2):
        with flask_app.app_context():
            cursor=get_db().execute(
                'INSERT INTO products(name,code,stock_code,price,stock,min_stock,active) VALUES (?,?,?,?,?,?,1)',
                (name,code,code,price,stock,min_stock),
            )
            get_db().commit()
            return cursor.lastrowid

    def login(self, client, email, password='CustomerPassword!2026'):
        page=client.get('/login')
        token=self.csrf_token(page)
        return client.post('/login',data={
            'email':email,'password':password,'csrf_token':token,
        })

    def login_admin(self, client):
        response=self.login(client,'admin@batmanfarstop.local','TestAdminPassword!2026')
        self.assertEqual(response.status_code,302)

    def csrf_token(self, response):
        match=re.search(rb'name="csrf-token" content="([^"]+)"',response.data)
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def checkout_data(self, client):
        page=client.get('/cart')
        key=re.search(rb'name="idempotency_key" value="([^"]+)"',page.data)
        self.assertIsNotNone(key)
        return {
            'name':'Test customer',
            'phone':'05000000000',
            'city':'Batman',
            'address':'Test address',
            'csrf_token':self.csrf_token(page),
            'idempotency_key':key.group(1).decode(),
        }

    def put_in_cart(self, client, product_id, quantity=1):
        client.get('/cart')
        with client.session_transaction() as browser_session:
            user_id=browser_session.get('user_id')
            cart_session=browser_session['cart_session']
        with flask_app.app_context():
            if user_id:
                get_db().execute(
                    'INSERT INTO cart_items(user_id,product_id,quantity) VALUES (?,?,?)',
                    (user_id,product_id,quantity),
                )
            else:
                get_db().execute(
                    'INSERT INTO cart_items(session_id,product_id,quantity) VALUES (?,?,?)',
                    (cart_session,product_id,quantity),
                )
            get_db().commit()

    def create_order(self, client):
        payload=self.checkout_data(client)
        response=client.post('/siparis/olustur',data=payload)
        return response,payload

    def admin_status(self, client, order_id, status, **fields):
        page=client.get('/admin/siparis/{}'.format(order_id))
        payload={'status':status,'csrf_token':self.csrf_token(page)}
        payload.update(fields)
        return client.post('/admin/siparis/{}/durum'.format(order_id),data=payload)

    def database_rows(self, sql, params=()):
        with flask_app.app_context():
            return get_db().execute(sql,params).fetchall()

    def test_order_and_admin_pages_render_payment_and_inventory_labels(self):
        product_id=self.create_product()
        client=flask_app.test_client()
        self.put_in_cart(client,product_id)
        response,_=self.create_order(client)
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            order=get_db().execute('SELECT id,order_no FROM orders').fetchone()
        confirmation=client.get('/siparis/{}'.format(order['order_no']))
        self.assertEqual(confirmation.status_code,200)
        self.assertIn('Ödeme Bekleniyor'.encode(),confirmation.data)

        admin=flask_app.test_client()
        self.login_admin(admin)
        listing=admin.get('/admin/siparisler')
        detail=admin.get('/admin/siparis/{}'.format(order['id']))
        self.assertEqual(listing.status_code,200)
        self.assertEqual(detail.status_code,200)
        self.assertIn('Ödeme Bekleniyor'.encode(),listing.data)
        self.assertIn('Stok düşüldü'.encode(),detail.data)

    def test_admin_can_reactivate_a_sales_closed_product(self):
        product_id=self.create_product()
        with flask_app.app_context():
            get_db().execute('UPDATE products SET active=0 WHERE id=?',(product_id,))
            get_db().commit()
        admin=flask_app.test_client()
        self.login_admin(admin)
        page=admin.get('/admin/urunler')
        response=admin.post(
            '/admin/urun/{}/satisa-ac'.format(product_id),
            data={'csrf_token':self.csrf_token(page)},
        )
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            self.assertEqual(
                get_db().execute('SELECT active FROM products WHERE id=?',(product_id,)).fetchone()[0],
                1,
            )

    def test_normal_customer_order_deducts_stock_and_uses_server_price(self):
        customer_id=self.create_user('customer@example.test')
        product_id=self.create_product(stock=4,price=75)
        client=flask_app.test_client()
        self.login(client,'customer@example.test')
        self.put_in_cart(client,product_id,2)
        response,_=self.create_order(client)
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            db=get_db()
            order=db.execute('SELECT * FROM orders').fetchone()
            item=db.execute('SELECT * FROM order_items').fetchone()
            product=db.execute('SELECT stock FROM products WHERE id=?',(product_id,)).fetchone()
            self.assertEqual(order['user_id'],customer_id)
            self.assertEqual(order['status'],'Ödeme Bekleniyor')
            self.assertEqual(order['payment_status'],'pending')
            self.assertEqual(order['subtotal'],150)
            self.assertEqual(order['total'],150)
            self.assertEqual(item['unit_price'],75)
            self.assertEqual(product['stock'],2)

    def test_approved_dealer_receives_twenty_percent_discount(self):
        self.create_user('dealer@example.test',dealer=True,discount=20)
        product_id=self.create_product(stock=4,price=100)
        client=flask_app.test_client()
        self.login(client,'dealer@example.test')
        self.put_in_cart(client,product_id,2)
        response,_=self.create_order(client)
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            order=get_db().execute('SELECT subtotal,discount_total,total FROM orders').fetchone()
            item=get_db().execute('SELECT unit_price,list_unit_price,discount_percent FROM order_items').fetchone()
            self.assertEqual(tuple(order),(200,40,160))
            self.assertEqual(tuple(item),(80,100,20))

    def test_insufficient_stock_creates_no_order_and_does_not_change_stock(self):
        product_id=self.create_product(stock=1)
        client=flask_app.test_client()
        self.put_in_cart(client,product_id,2)
        response,_=self.create_order(client)
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT COUNT(*) FROM orders').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT stock FROM products WHERE id=?',(product_id,)).fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM stock_movements').fetchone()[0],0)

    def test_same_idempotency_key_returns_one_order_and_one_stock_deduction(self):
        product_id=self.create_product(stock=3)
        client=flask_app.test_client()
        self.put_in_cart(client,product_id)
        first,payload=self.create_order(client)
        second=client.post('/siparis/olustur',data=payload)
        self.assertEqual(first.status_code,302)
        self.assertEqual(second.status_code,302)
        self.assertEqual(first.headers['Location'],second.headers['Location'])
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT COUNT(*) FROM orders').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT stock FROM products WHERE id=?',(product_id,)).fetchone()[0],2)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM stock_movements WHERE movement_type='order_deduction'"
            ).fetchone()[0],1)

    def test_two_customers_cannot_buy_the_same_last_unit(self):
        product_id=self.create_product(stock=1)
        clients=[]
        for _ in range(2):
            client=flask_app.test_client()
            self.put_in_cart(client,product_id)
            clients.append((client,self.checkout_data(client)))
        barrier=threading.Barrier(2)

        def submit(entry):
            client,payload=entry
            barrier.wait()
            return client.post('/siparis/olustur',data=payload).status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses=list(executor.map(submit,clients))
        self.assertEqual(statuses,[302,302])
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT COUNT(*) FROM orders').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT stock FROM products WHERE id=?',(product_id,)).fetchone()[0],0)
            self.assertGreaterEqual(db.execute('SELECT stock FROM products WHERE id=?',(product_id,)).fetchone()[0],0)

    def test_cancelled_order_returns_stock(self):
        product_id=self.create_product(stock=2)
        client=flask_app.test_client()
        self.put_in_cart(client,product_id)
        self.create_order(client)
        admin=flask_app.test_client()
        self.login_admin(admin)
        with flask_app.app_context():
            order_id=get_db().execute('SELECT id FROM orders').fetchone()[0]
        response=self.admin_status(admin,order_id,'İptal Edildi',note='Test iptali')
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT stock FROM products WHERE id=?',(product_id,)).fetchone()[0],2)
            movement=db.execute(
                "SELECT quantity_delta,movement_type FROM stock_movements WHERE order_id=? AND movement_type='order_return'",
                (order_id,),
            ).fetchone()
            self.assertEqual(tuple(movement),(1,'order_return'))

    def test_repeated_cancellation_does_not_return_stock_twice(self):
        product_id=self.create_product(stock=2)
        client=flask_app.test_client()
        self.put_in_cart(client,product_id)
        self.create_order(client)
        admin=flask_app.test_client()
        self.login_admin(admin)
        with flask_app.app_context():
            order_id=get_db().execute('SELECT id FROM orders').fetchone()[0]
        self.admin_status(admin,order_id,'İptal Edildi')
        with flask_app.app_context():
            self.assertEqual(get_db().execute(
                'SELECT status FROM orders WHERE id=?',(order_id,),
            ).fetchone()[0],'Ödeme Bekleniyor')
        self.admin_status(admin,order_id,'İptal Edildi',note='Müşteri talebi')
        self.admin_status(admin,order_id,'İptal Edildi',note='Tekrar deneme')
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT stock FROM products WHERE id=?',(product_id,)).fetchone()[0],2)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM stock_movements WHERE order_id=? AND movement_type='order_return'",
                (order_id,),
            ).fetchone()[0],1)

    def test_legacy_order_cancellation_does_not_add_stock_that_was_never_deducted(self):
        product_id=self.create_product(stock=3)
        with flask_app.app_context():
            db=get_db()
            cursor=db.execute(
                'INSERT INTO orders(order_no,name,phone,city,address,subtotal,total,status) '
                'VALUES (?,?,?,?,?,?,?,?)',
                ('LEGACY-ORDER','Legacy customer','05000000000','Batman','Legacy address',100,100,'Ödeme Bekleniyor'),
            )
            order_id=cursor.lastrowid
            db.execute(
                'INSERT INTO order_items(order_id,product_id,quantity,unit_price,name) VALUES (?,?,?,?,?)',
                (order_id,product_id,1,100,'Legacy lamp'),
            )
            db.commit()
        admin=flask_app.test_client()
        self.login_admin(admin)
        self.admin_status(admin,order_id,'İptal Edildi',note='Eski sipariş iptali')
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT stock FROM products WHERE id=?',(product_id,)).fetchone()[0],3)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM stock_movements WHERE order_id=? AND movement_type='order_return'",
                (order_id,),
            ).fetchone()[0],0)

    def test_legacy_paid_order_cancellation_requires_admin_confirmation(self):
        with flask_app.app_context():
            db=get_db()
            cursor=db.execute(
                'INSERT INTO orders(order_no,name,phone,city,address,subtotal,total,status,payment_status,stock_state) '
                'VALUES (?,?,?,?,?,?,?,?,?,?)',
                (
                    'LEGACY-PAID','Legacy customer','05000000000','Batman','Legacy address',
                    100,100,'Ödeme Onaylandı','approved','legacy',
                ),
            )
            order_id=cursor.lastrowid
            db.commit()
        admin=flask_app.test_client()
        self.login_admin(admin)
        self.admin_status(admin,order_id,'İptal Edildi')
        with flask_app.app_context():
            order=get_db().execute('SELECT status,stock_state FROM orders WHERE id=?',(order_id,)).fetchone()
            self.assertEqual(tuple(order),('Ödeme Onaylandı','legacy'))
        self.admin_status(
            admin,order_id,'İptal Edildi',
            admin_cancel_confirm='on',note='Yönetici iptal onayı',
        )
        with flask_app.app_context():
            order=get_db().execute('SELECT status,stock_state FROM orders WHERE id=?',(order_id,)).fetchone()
            self.assertEqual(tuple(order),('İptal Edildi','legacy'))

    def test_customer_can_cancel_owned_unpaid_order_and_get_persistent_notifications(self):
        customer_id=self.create_user('cancel-customer@example.test')
        product_id=self.create_product(stock=3)
        customer=flask_app.test_client()
        self.login(customer,'cancel-customer@example.test')
        self.put_in_cart(customer,product_id)
        self.create_order(customer)
        with flask_app.app_context():
            db=get_db()
            order=db.execute('SELECT id,order_no FROM orders').fetchone()
            order_id=order['id']
            order_no=order['order_no']

        confirmation=customer.get('/siparis/{}'.format(order_no))
        response=customer.post('/siparis/{}/iptal'.format(order_no),data={
            'csrf_token':self.csrf_token(confirmation),
            'cancellation_reason':'Yanlış ürünü seçtim.',
        })
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            db=get_db()
            cancelled=db.execute(
                'SELECT status,cancel_reason,stock_state FROM orders WHERE id=?',(order_id,),
            ).fetchone()
            self.assertEqual(tuple(cancelled),('İptal Edildi','Yanlış ürünü seçtim.','returned'))
            self.assertEqual(db.execute(
                'SELECT stock FROM products WHERE id=?',(product_id,),
            ).fetchone()[0],3)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id=? AND event_type IN ('order_created','order_cancelled')",
                (customer_id,),
            ).fetchone()[0],2)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id=(SELECT id FROM users WHERE email='admin@batmanfarstop.local') "
                "AND event_type IN ('order_created','order_cancelled')",
            ).fetchone()[0],2)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE orders SET status='Hazırlanıyor' WHERE id=?",(order_id,))
            db.rollback()
            for statement in (
                "INSERT INTO order_items(order_id,quantity,unit_price,name) VALUES (?,1,1,'Extra')",
                'UPDATE order_items SET quantity=quantity+1 WHERE order_id=?',
                'DELETE FROM order_items WHERE order_id=?',
                "UPDATE order_status_history SET note='changed' WHERE order_id=?",
                'DELETE FROM order_status_history WHERE order_id=?',
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement,(order_id,))
            db.rollback()
            history_count=db.execute(
                'SELECT COUNT(*) FROM order_status_history WHERE order_id=?',(order_id,),
            ).fetchone()[0]

        admin=flask_app.test_client()
        self.login_admin(admin)
        self.admin_status(admin,order_id,'Hazırlanıyor')
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute(
                'SELECT status FROM orders WHERE id=?',(order_id,),
            ).fetchone()[0],'İptal Edildi')
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM order_status_history WHERE order_id=?',(order_id,),
            ).fetchone()[0],history_count)

        listing=customer.get('/bildirimler')
        self.assertEqual(listing.status_code,200)
        summary=customer.get('/api/bildirimler/ozet').get_json()
        self.assertEqual(summary['unread_count'],2)
        self.assertIn(order_no,summary['latest_notification']['title'])
        notification_id=self.database_rows(
            "SELECT id FROM notifications WHERE user_id=? AND event_type='order_created' ORDER BY id DESC",
            (customer_id,),
        )[0]['id']
        marked=customer.post('/bildirimler/{}'.format(notification_id),data={
            'csrf_token':self.csrf_token(listing),'action':'read',
        })
        self.assertEqual(marked.status_code,302)
        with flask_app.app_context():
            self.assertIsNotNone(get_db().execute(
                'SELECT read_at FROM notifications WHERE id=?',(notification_id,),
            ).fetchone()['read_at'])

    def test_old_order_price_is_unchanged_after_product_price_change(self):
        product_id=self.create_product(stock=2,price=45.67)
        client=flask_app.test_client()
        self.put_in_cart(client,product_id)
        self.create_order(client)
        with flask_app.app_context():
            get_db().execute('UPDATE products SET price=999.99 WHERE id=?',(product_id,))
            get_db().commit()
            item=get_db().execute('SELECT unit_price,list_unit_price FROM order_items').fetchone()
            order=get_db().execute('SELECT total FROM orders').fetchone()
            self.assertEqual(tuple(item),(45.67,45.67))
            self.assertEqual(order['total'],45.67)

    def test_order_item_snapshots_name_code_quantity_and_discount(self):
        self.create_user('snapshot-dealer@example.test',dealer=True,discount=20)
        product_id=self.create_product(stock=5,price=39.99,code='SNAP-1',name='Original lamp')
        client=flask_app.test_client()
        self.login(client,'snapshot-dealer@example.test')
        self.put_in_cart(client,product_id,3)
        self.create_order(client)
        with flask_app.app_context():
            get_db().execute(
                'UPDATE products SET name=?,code=?,stock_code=?,price=? WHERE id=?',
                ('Changed lamp','NEW-CODE','NEW-STOCK-CODE',120,product_id),
            )
            get_db().commit()
            item=get_db().execute('SELECT * FROM order_items').fetchone()
            self.assertEqual(item['name'],'Original lamp')
            self.assertEqual(item['product_code'],'SNAP-1')
            self.assertEqual(item['quantity'],3)
            self.assertEqual(item['list_unit_price'],39.99)
            self.assertEqual(item['discount_percent'],20)
            self.assertEqual(item['unit_price'],31.99)

    def test_database_failure_rolls_back_order_stock_and_ledger(self):
        product_id=self.create_product(stock=3)
        client=flask_app.test_client()
        self.put_in_cart(client,product_id)
        with flask_app.app_context():
            get_db().execute('''
                CREATE TRIGGER reject_test_order_item
                BEFORE INSERT ON order_items
                BEGIN
                    SELECT RAISE(ABORT, 'intentional rollback test');
                END
            ''')
            get_db().commit()
        with self.assertLogs('app',level='ERROR'):
            response,_=self.create_order(client)
        self.assertEqual(response.status_code,500)
        self.assertNotIn(b'intentional rollback test',response.data)
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT COUNT(*) FROM orders').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT stock FROM products WHERE id=?',(product_id,)).fetchone()[0],3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM stock_movements').fetchone()[0],0)

    def test_payment_approval_is_separate_and_later_cancellation_needs_admin_confirmation(self):
        product_id=self.create_product(stock=2)
        client=flask_app.test_client()
        self.put_in_cart(client,product_id)
        self.create_order(client)
        admin=flask_app.test_client()
        self.login_admin(admin)
        with flask_app.app_context():
            order_id=get_db().execute('SELECT id FROM orders').fetchone()[0]
        self.admin_status(admin,order_id,'Hazırlanıyor')
        with flask_app.app_context():
            order=get_db().execute('SELECT status,payment_status FROM orders WHERE id=?',(order_id,)).fetchone()
            self.assertEqual(tuple(order),('Ödeme Bekleniyor','pending'))
        self.admin_status(admin,order_id,'Ödeme Kontrol Ediliyor')
        self.admin_status(admin,order_id,'Ödeme Onaylandı')
        with flask_app.app_context():
            order=get_db().execute('SELECT status,payment_status FROM orders WHERE id=?',(order_id,)).fetchone()
            self.assertEqual(tuple(order),('Ödeme Onaylandı','approved'))
        rejected=self.admin_status(admin,order_id,'İptal Edildi',note='İade kontrolü')
        self.assertEqual(rejected.status_code,302)
        self.admin_status(
            admin,order_id,'Hazırlanıyor',
        )
        self.admin_status(admin,order_id,'Kargoya Verildi')
        self.admin_status(
            admin,order_id,'İptal Edildi',
            note='Yönetici onaylı iptal',admin_cancel_confirm='on',
        )
        with flask_app.app_context():
            db=get_db()
            order=db.execute('SELECT status,payment_status FROM orders WHERE id=?',(order_id,)).fetchone()
            self.assertEqual(tuple(order),('İptal Edildi','refund_required'))
            self.assertEqual(db.execute('SELECT stock FROM products WHERE id=?',(product_id,)).fetchone()[0],2)

    def test_admin_manual_stock_adjustments_are_audited(self):
        product_id=self.create_product(stock=5)
        admin=flask_app.test_client()
        self.login_admin(admin)
        page=admin.get('/admin/urunler')
        token=self.csrf_token(page)
        for adjustment,quantity in (('increase','3'),('decrease','2')):
            response=admin.post('/admin/urun/{}/stok'.format(product_id),data={
                'adjustment':adjustment,'quantity':quantity,'notes':'Test hareketi','csrf_token':token,
            })
            self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT stock FROM products WHERE id=?',(product_id,)).fetchone()[0],6)
            movements=db.execute(
                "SELECT movement_type,quantity_delta FROM stock_movements WHERE product_id=? ORDER BY id",
                (product_id,),
            ).fetchall()
            self.assertEqual([tuple(row) for row in movements],[('manual_increase',3),('manual_decrease',-2)])
        history=admin.get('/admin/stok-hareketleri')
        self.assertEqual(history.status_code,200)
        self.assertIn('Manuel stok artırma'.encode(),history.data)

    def test_migration_preserves_legacy_orders_and_stock(self):
        legacy_path=os.path.join(self.temp_dir.name,'legacy.sqlite3')
        legacy=sqlite3.connect(legacy_path)
        legacy.executescript('''
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL, role TEXT DEFAULT 'customer', active INTEGER DEFAULT 1,
                phone TEXT, company TEXT, city TEXT, tax_number TEXT, tax_office TEXT, address TEXT,
                dealer_status TEXT DEFAULT 'none', dealer_discount REAL DEFAULT 20
            );
            CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL);
            CREATE TABLE products (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, code TEXT, category_id INTEGER,
                brand TEXT, model TEXT, description TEXT, specs TEXT, price REAL DEFAULT 0,
                stock INTEGER DEFAULT 0, image TEXT, active INTEGER DEFAULT 1,
                FOREIGN KEY(category_id) REFERENCES categories(id)
            );
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT, order_no TEXT UNIQUE NOT NULL, user_id INTEGER,
                name TEXT, phone TEXT, city TEXT, address TEXT, subtotal REAL, total REAL,
                status TEXT DEFAULT 'Ödeme Bekleniyor', created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, product_id INTEGER,
                quantity INTEGER, unit_price REAL, name TEXT
            );
            INSERT INTO users(name,email,password,role) VALUES
                ('Legacy admin','admin@batmanfarstop.local','hash','admin');
            INSERT INTO categories(name) VALUES ('Legacy category');
            INSERT INTO products(name,code,category_id,price,stock,active)
                VALUES ('Legacy lamp','OLD-1',1,55,7,1);
            INSERT INTO orders(order_no,name,phone,city,address,subtotal,total,status)
                VALUES ('LEGACY-1','Legacy buyer','05000000000','Batman','Old address',55,55,'Ödeme Bekleniyor');
            INSERT INTO order_items(order_id,product_id,quantity,unit_price,name)
                VALUES (1,1,1,55,'Legacy lamp');
        ''')
        legacy.commit()
        legacy.close()
        with patch('app.DB_PATH',legacy_path):
            with flask_app.app_context():
                init_db()
                db=get_db()
                product=db.execute('SELECT name,code,stock,min_stock,stock_code FROM products WHERE id=1').fetchone()
                order=db.execute('SELECT order_no,status,stock_state,payment_status FROM orders WHERE id=1').fetchone()
                item=db.execute('SELECT name,product_code,unit_price,list_unit_price,discount_percent FROM order_items WHERE id=1').fetchone()
                self.assertEqual(tuple(product),('Legacy lamp','OLD-1',7,2,'OLD-1'))
                self.assertEqual(tuple(order),('LEGACY-1','Ödeme Bekleniyor','legacy','pending'))
                self.assertEqual(tuple(item),('Legacy lamp','OLD-1',55,55,0))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM stock_movements').fetchone()[0],1)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM order_status_history').fetchone()[0],1)
                self.assertEqual(list(db.execute('PRAGMA foreign_key_check')),[])


if __name__ == '__main__':
    unittest.main()
