import io
import os
import re
import struct
import tempfile
import unittest
import zlib
from unittest.mock import patch
from werkzeug.datastructures import FileStorage

os.environ['SECRET_KEY'] = 'test-secret-key-with-at-least-32-characters'
os.environ['ADMIN_PASSWORD'] = 'TestAdminPassword!2026'
os.environ['APP_ENV'] = 'test'

from werkzeug.security import check_password_hash, generate_password_hash
from app import (
    app as flask_app,
    get_db,
    init_db,
    validate_production_admin,
    LOGIN_ATTEMPTS,
    LOGIN_ATTEMPTS_LOCK,
    MAX_UPLOAD_BYTES,
    validate_image_upload,
)


def make_png():
    def chunk(kind, payload):
        body = kind + payload
        return struct.pack('>I', len(payload)) + body + struct.pack('>I', zlib.crc32(body) & 0xffffffff)

    header = struct.pack('>IIBBBBB', 1, 1, 8, 6, 0, 0, 0)
    pixels = zlib.compress(b'\x00\xff\x00\x00\xff')
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', pixels) + chunk(b'IEND', b'')


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, 'test.sqlite3')
        self.upload_dir = os.path.join(self.temp_dir.name, 'uploads')
        os.makedirs(self.upload_dir)
        self.db_patch = patch('app.DB_PATH', self.db_path)
        self.upload_patch = patch('app.UPLOAD_DIR', self.upload_dir)
        self.db_patch.start()
        self.upload_patch.start()
        with LOGIN_ATTEMPTS_LOCK:
            LOGIN_ATTEMPTS.clear()
        self.old_testing = flask_app.config.get('TESTING')
        flask_app.config['TESTING'] = False
        self.client = flask_app.test_client()
        with flask_app.app_context():
            init_db()

    def tearDown(self):
        flask_app.config['TESTING'] = self.old_testing
        self.db_patch.stop()
        self.upload_patch.stop()
        self.temp_dir.cleanup()

    def csrf_token(self, response):
        match = re.search(rb'name="csrf-token" content="([^"]+)"', response.data)
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def login(self, email, password):
        page = self.client.get('/login')
        return self.client.post('/login', data={
            'email': email,
            'password': password,
            'csrf_token': self.csrf_token(page),
        }, follow_redirects=True)

    def create_user(self, email, role='customer'):
        with flask_app.app_context():
            cursor = get_db().execute(
                'INSERT INTO users(name,email,password,role) VALUES (?,?,?,?)',
                (email, email, generate_password_hash('UserPassword!2026'), role),
            )
            get_db().commit()
            return cursor.lastrowid

    def create_product(self, active=1):
        with flask_app.app_context():
            cursor = get_db().execute(
                'INSERT INTO products(name,category_id,price,stock,active) VALUES (?,?,?,?,?)',
                ('Temporary test item', 1, 100, 5, active),
            )
            get_db().commit()
            return cursor.lastrowid

    def test_admin_login_and_protected_dashboard(self):
        page = self.client.get('/login')
        response = self.client.post('/login', data={
            'email': 'admin@batmanfarstop.local',
            'password': 'TestAdminPassword!2026',
            'csrf_token': self.csrf_token(page),
        })
        self.assertEqual(response.status_code, 302)
        cookie = response.headers.get('Set-Cookie', '')
        self.assertIn('HttpOnly', cookie)
        self.assertIn('SameSite=Lax', cookie)
        dashboard = self.client.get('/admin')
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn('Genel Bakış'.encode('utf-8'), dashboard.data)
        self.assertTrue(flask_app.config['SESSION_COOKIE_HTTPONLY'])
        self.assertEqual(flask_app.config['SESSION_COOKIE_SAMESITE'], 'Lax')

    def test_production_rejects_default_admin_password(self):
        with flask_app.app_context():
            get_db().execute(
                'INSERT INTO users(name,email,password,role) VALUES (?,?,?,?)',
                ('Weak admin', 'weak-admin@example.test', generate_password_hash('Admin123!'), 'admin'),
            )
            get_db().commit()
        with patch('app.IS_PRODUCTION', True):
            with self.assertRaises(RuntimeError):
                validate_production_admin()

    def test_local_start_rejects_default_admin_password(self):
        with flask_app.app_context():
            get_db().execute(
                'INSERT INTO users(name,email,password,role) VALUES (?,?,?,?)',
                ('Weak local admin', 'weak-local-admin@example.test', generate_password_hash('Admin123!'), 'admin'),
            )
            get_db().commit()
            before_count = get_db().execute('SELECT COUNT(*) FROM users').fetchone()[0]
            with patch('app.APP_ENV', 'local'):
                with self.assertRaisesRegex(RuntimeError, 'default administrator password'):
                    init_db()
            after_count = get_db().execute('SELECT COUNT(*) FROM users').fetchone()[0]
            self.assertEqual(after_count, before_count)

    def test_local_database_initialization_uses_application_schema_without_sample_data(self):
        import sqlite3
        import local_server

        database_path = os.path.join(self.temp_dir.name, 'new-local.sqlite3')
        with patch.object(local_server, 'prepare_env'), patch.object(
            local_server, 'prompt_admin_password', return_value='StrongInitialPassword!2026'
        ):
            self.assertEqual(local_server.initialize_database(database_path), 0)

        connection = sqlite3.connect(database_path)
        try:
            self.assertEqual(connection.execute('PRAGMA user_version').fetchone()[0], 9)
            self.assertEqual(connection.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(list(connection.execute('PRAGMA foreign_key_check')), [])
            self.assertTrue(connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vehicle_light_configurations'"
            ).fetchone())
            self.assertTrue(connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vehicle_light_bulbs'"
            ).fetchone())
            self.assertTrue(connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vehicle_fitment_submissions'"
            ).fetchone())
            self.assertTrue(connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vehicle_fitment_submission_lamps'"
            ).fetchone())
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM categories').fetchone()[0], 13)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM products').fetchone()[0], 0)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM orders').fetchone()[0], 0)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM repairs').fetchone()[0], 0)
            admin = connection.execute(
                'SELECT email,password FROM users WHERE role=?', ('admin',)
            ).fetchone()
            self.assertEqual(admin[0], 'admin@batmanfarstop.local')
            self.assertTrue(check_password_hash(admin[1], 'StrongInitialPassword!2026'))
            self.assertGreater(
                connection.execute('SELECT COUNT(*) FROM settings').fetchone()[0], 0
            )
        finally:
            connection.close()

    def test_local_database_initialization_refuses_existing_database_unchanged(self):
        import local_server

        database_path = os.path.join(self.temp_dir.name, 'existing.sqlite3')
        original_contents = b'existing database must remain untouched'
        with open(database_path, 'wb') as database_file:
            database_file.write(original_contents)

        with patch.object(local_server, 'prepare_env') as prepare_env, patch.object(
            local_server, 'prompt_admin_password'
        ) as prompt_password:
            with self.assertRaisesRegex(RuntimeError, 'already exists'):
                local_server.initialize_database(database_path)

        prepare_env.assert_not_called()
        prompt_password.assert_not_called()
        with open(database_path, 'rb') as database_file:
            self.assertEqual(database_file.read(), original_contents)

    def test_initial_admin_password_prompt_rejects_weak_default_and_mismatch(self):
        import local_server

        for password_pair in (
            ('short', 'short'),
            ('Admin123!', 'Admin123!'),
            ('StrongInitialPassword!2026', 'DifferentPassword!2026'),
        ):
            with self.subTest(password_pair=password_pair), patch(
                'local_server.getpass.getpass', side_effect=password_pair
            ):
                with self.assertRaises(RuntimeError):
                    local_server.prompt_admin_password()

    def test_anonymous_user_cannot_open_admin_page(self):
        response=self.client.get('/admin')
        self.assertEqual(response.status_code,302)
        self.assertEqual(response.headers['Location'],'/login?next=/admin')

    def test_authenticated_customer_still_cannot_open_admin_page(self):
        self.create_user('regular@example.test')
        self.login('regular@example.test','UserPassword!2026')
        self.assertEqual(self.client.get('/admin').status_code,403)

    def test_direct_admin_url_returns_to_dashboard_after_admin_login(self):
        protected=self.client.get('/admin')
        login_page=self.client.get(protected.headers['Location'])
        response=self.client.post('/login',data={
            'email':'admin@batmanfarstop.local',
            'password':'TestAdminPassword!2026',
            'next':'/admin',
            'csrf_token':self.csrf_token(login_page),
        })
        self.assertEqual(response.status_code,302)
        self.assertEqual(response.headers['Location'],'/admin')
        self.assertEqual(self.client.get(response.headers['Location']).status_code,200)

    def test_admin_login_rejects_external_redirect_destination(self):
        page=self.client.get('/login?next=%2F%2Fexample.test')
        response=self.client.post('/login?next=%2F%2Fexample.test',data={
            'email':'admin@batmanfarstop.local',
            'password':'TestAdminPassword!2026',
            'next':'//example.test',
            'csrf_token':self.csrf_token(page),
        })
        self.assertEqual(response.status_code,302)
        self.assertEqual(response.headers['Location'],'/admin')

    def test_post_without_csrf_token_is_rejected(self):
        self.assertEqual(self.client.post('/cart/add/1').status_code, 400)

    def test_login_attempts_are_rate_limited(self):
        page = self.client.get('/login')
        token = self.csrf_token(page)
        for _ in range(5):
            response = self.client.post('/login', data={
                'email': 'nobody@example.test',
                'password': 'wrong',
                'csrf_token': token,
            })
            self.assertEqual(response.status_code, 200)
        limited = self.client.post('/login', data={
            'email': 'nobody@example.test',
            'password': 'wrong',
            'csrf_token': token,
        })
        self.assertEqual(limited.status_code, 429)

    def test_cart_update_and_remove_are_limited_to_owner(self):
        owner_id = self.create_user('owner@example.test')
        self.create_user('other@example.test')
        product_id = self.create_product()
        with flask_app.app_context():
            cursor = get_db().execute(
                'INSERT INTO cart_items(user_id,product_id,quantity) VALUES (?,?,?)',
                (owner_id, product_id, 1),
            )
            item_id = cursor.lastrowid
            get_db().commit()

        self.login('other@example.test', 'UserPassword!2026')
        page = self.client.get('/cart')
        token = self.csrf_token(page)
        self.assertEqual(self.client.post(
            '/cart/update/{}'.format(item_id),
            data={'quantity': '9', 'csrf_token': token},
        ).status_code, 404)
        self.assertEqual(self.client.post(
            '/cart/remove/{}'.format(item_id),
            data={'csrf_token': token},
        ).status_code, 404)
        with flask_app.app_context():
            row = get_db().execute('SELECT quantity FROM cart_items WHERE id=?', (item_id,)).fetchone()
            self.assertEqual(row['quantity'], 1)

    def test_inactive_product_cannot_be_added_or_ordered(self):
        product_id = self.create_product(active=0)
        self.assertEqual(self.client.get('/urun/{}'.format(product_id)).status_code, 302)
        page = self.client.get('/cart')
        token = self.csrf_token(page)
        self.assertEqual(self.client.post(
            '/cart/add/{}'.format(product_id),
            data={'csrf_token': token},
        ).status_code, 404)
        with self.client.session_transaction() as browser_session:
            cart_session = browser_session['cart_session']
        with flask_app.app_context():
            get_db().execute(
                'INSERT INTO cart_items(session_id,product_id,quantity) VALUES (?,?,?)',
                (cart_session, product_id, 1),
            )
            get_db().commit()
        page = self.client.get('/cart')
        token = self.csrf_token(page)
        idempotency_key = re.search(rb'name="idempotency_key" value="([^"]+)"', page.data)
        self.assertIsNotNone(idempotency_key)
        response = self.client.post('/siparis/olustur', data={
            'name': 'Temporary test',
            'phone': '000',
            'city': 'Test',
            'address': 'Test',
            'csrf_token': token,
            'idempotency_key': idempotency_key.group(1).decode(),
        })
        self.assertEqual(response.status_code, 302)
        with flask_app.app_context():
            self.assertEqual(get_db().execute('SELECT COUNT(*) FROM orders').fetchone()[0], 0)

    def test_upload_rejects_non_image_and_accepts_valid_png(self):
        self.login('admin@batmanfarstop.local', 'TestAdminPassword!2026')
        page = self.client.get('/admin/urunler')
        token = self.csrf_token(page)
        form = {
            'name': 'Temporary test item',
            'code': 'TEMP',
            'category': '1',
            'brand': 'Test',
            'model': 'Test',
            'description': 'Test',
            'specs': 'Test',
            'price': '100',
            'stock': '1',
            'csrf_token': token,
        }
        rejected = dict(form)
        rejected['image'] = (io.BytesIO(b'\x89PNG\r\n\x1a\n<script>alert(1)</script>'), 'fake.png')
        self.assertEqual(self.client.post(
            '/admin/urunler', data=rejected, content_type='multipart/form-data',
        ).status_code, 302)
        with flask_app.app_context():
            self.assertEqual(get_db().execute('SELECT COUNT(*) FROM products').fetchone()[0], 0)
        self.assertEqual(os.listdir(self.upload_dir), [])

        oversized = FileStorage(
            stream=io.BytesIO(b'\x89PNG\r\n\x1a\n' + b'x' * MAX_UPLOAD_BYTES),
            filename='oversized.png',
        )
        self.assertIsNone(validate_image_upload(oversized))

        page = self.client.get('/admin/urunler')
        accepted = dict(form)
        accepted['csrf_token'] = self.csrf_token(page)
        accepted['image'] = (io.BytesIO(make_png()), 'valid.png')
        self.assertEqual(self.client.post(
            '/admin/urunler', data=accepted, content_type='multipart/form-data',
        ).status_code, 200)
        with flask_app.app_context():
            self.assertEqual(get_db().execute('SELECT COUNT(*) FROM products').fetchone()[0], 1)
        self.assertEqual(len(os.listdir(self.upload_dir)), 1)
        filename = os.listdir(self.upload_dir)[0]
        served = self.client.get('/static/uploads/{}'.format(filename))
        self.assertEqual(served.mimetype, 'image/png')
        self.assertIn('sandbox', served.headers['Content-Security-Policy'])
        served.close()


if __name__ == '__main__':
    unittest.main()
