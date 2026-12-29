import csv
import io
import os
import re
import struct
import tempfile
import unittest
import zlib
from unittest.mock import patch

os.environ['SECRET_KEY']='test-secret-key-with-at-least-32-characters'
os.environ['ADMIN_PASSWORD']='TestAdminPassword!2026'
os.environ['APP_ENV']='test'

from werkzeug.security import generate_password_hash
from app import app as flask_app, get_db, init_db, PRODUCT_IMPORT_FIELDS, _xlsx_workbook_bytes


def png_image():
    def chunk(kind,payload):
        body=kind+payload
        return struct.pack('>I',len(payload))+body+struct.pack('>I',zlib.crc32(body)&0xffffffff)
    header=struct.pack('>IIBBBBB',1,1,8,6,0,0,0)
    pixels=zlib.compress(b'\x00\xff\x00\x00\xff')
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',header)+chunk(b'IDAT',pixels)+chunk(b'IEND',b'')


class ProductCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir=tempfile.TemporaryDirectory()
        self.db_path=os.path.join(self.temp_dir.name,'catalog.sqlite3')
        self.upload_dir=os.path.join(self.temp_dir.name,'uploads')
        os.makedirs(self.upload_dir)
        self.db_patch=patch('app.DB_PATH',self.db_path)
        self.upload_patch=patch('app.UPLOAD_DIR',self.upload_dir)
        self.db_patch.start()
        self.upload_patch.start()
        self.old_testing=flask_app.config.get('TESTING')
        flask_app.config['TESTING']=False
        with flask_app.app_context():
            init_db()
        self.client=flask_app.test_client()
        self.admin_login()

    def tearDown(self):
        flask_app.config['TESTING']=self.old_testing
        self.db_patch.stop()
        self.upload_patch.stop()
        self.temp_dir.cleanup()

    def csrf(self,response):
        match=re.search(rb'name="csrf-token" content="([^"]+)"',response.data)
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def admin_login(self):
        page=self.client.get('/login')
        response=self.client.post('/login',data={
            'email':'admin@batmanfarstop.local',
            'password':'TestAdminPassword!2026',
            'csrf_token':self.csrf(page),
        })
        self.assertEqual(response.status_code,302)

    def category_id(self,name='Farlar'):
        with flask_app.app_context():
            row=get_db().execute('SELECT id FROM categories WHERE name=?',(name,)).fetchone()
            return row['id']

    def product_data(self,name='Test lamp',sku='SKU-TEST',**overrides):
        page=self.client.get('/admin/urunler')
        data={
            'name':name,'code':sku,'stock_code':sku,'barcode':'','category_id':str(self.category_id()),
            'brand':'Philips','description':'Product description','specs':'LED technical details',
            'price':'100.00','dealer_discount':'','stock':'5','min_stock':'2','active':'1',
            'warranty':'2 yıl','csrf_token':self.csrf(page),
        }
        data.update(overrides)
        return data

    def create_product(self,name='Test lamp',sku='SKU-TEST',price=100,stock=5,**kwargs):
        with flask_app.app_context():
            cursor=get_db().execute(
                'INSERT INTO products(name,code,stock_code,category_id,brand,price,stock,min_stock,active,created_at,barcode,dealer_discount,is_featured,is_new,warranty) '
                'VALUES (?,?,?,?,?,?,?,?,1,CURRENT_TIMESTAMP,?,?,?,?,?)',
                (
                    name,sku,kwargs.get('stock_code',sku),kwargs.get('category_id',self.category_id()),
                    kwargs.get('brand','Philips'),price,stock,kwargs.get('min_stock',2),
                    kwargs.get('barcode'),kwargs.get('dealer_discount'),kwargs.get('is_featured',0),
                    kwargs.get('is_new',0),kwargs.get('warranty'),
                ),
            )
            get_db().commit()
            return cursor.lastrowid

    def add_compatibility(self,product_id,brand='BMW',model='3 Serisi',body='F30',year_from=2012,year_to=2018):
        with flask_app.app_context():
            get_db().execute(
                'INSERT INTO product_compatibility(product_id,vehicle_brand,vehicle_model,body_code,year_from,year_to,headlight_type,bulb_type,socket_type) '
                'VALUES (?,?,?,?,?,?,?,?,?)',
                (product_id,brand,model,body,year_from,year_to,'LED','H7','PX26d'),
            )
            get_db().commit()

    def submit_import(self,filename,data):
        page=self.client.get('/admin/urunler')
        response=self.client.post(
            '/admin/urun-ice-aktar/preview',
            data={'csrf_token':self.csrf(page),'file':(io.BytesIO(data),filename)},
            content_type='multipart/form-data',
        )
        return response

    def import_batch_id(self,response):
        match=re.search(rb'action="/admin/urun-ice-aktar/([^/]+)/apply"',response.data)
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def apply_import(self,response,batch_id,update_existing=False):
        payload={'csrf_token':self.csrf(response)}
        if update_existing:
            payload['update_existing']='on'
        return self.client.post(
            '/admin/urun-ice-aktar/{}/apply'.format(batch_id),data=payload,
        )

    def test_product_create_saves_requested_fields_and_initial_stock_movement(self):
        response=self.client.post('/admin/urunler',data=self.product_data(
            sku='BFS-001',stock='8',barcode='869000000001',dealer_discount='15',
            is_featured='1',is_new='1',
        ))
        self.assertEqual(response.status_code,200)
        with flask_app.app_context():
            db=get_db()
            product=db.execute('SELECT * FROM products WHERE code=?',('BFS-001',)).fetchone()
            self.assertEqual(product['barcode'],'869000000001')
            self.assertEqual(product['stock_code'],'BFS-001')
            self.assertEqual(product['dealer_discount'],15)
            self.assertEqual((product['is_featured'],product['is_new'],product['stock']),(1,1,8))
            movement=db.execute('SELECT movement_type,quantity_delta FROM stock_movements WHERE product_id=?',(product['id'],)).fetchone()
            self.assertEqual(tuple(movement),('new_product_entry',8))

    def test_product_edit_updates_fields_and_audits_stock_change(self):
        product_id=self.create_product(sku='EDIT-1')
        page=self.client.get('/admin/urun/{}/duzenle'.format(product_id))
        payload=self.product_data(
            name='Updated lamp',sku='EDIT-2',stock='9',price='145.50',
            barcode='869000000002',dealer_discount='12',is_featured='1',is_new='1',
            csrf_token=self.csrf(page),
        )
        response=self.client.post('/admin/urun/{}/duzenle'.format(product_id),data=payload)
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            db=get_db()
            product=db.execute('SELECT * FROM products WHERE id=?',(product_id,)).fetchone()
            self.assertEqual((product['name'],product['code'],product['price'],product['stock']),('Updated lamp','EDIT-2',145.5,9))
            movement=db.execute('SELECT movement_type,quantity_delta FROM stock_movements WHERE product_id=?',(product_id,)).fetchone()
            self.assertEqual(tuple(movement),('manual_increase',4))

    def test_product_edit_rejects_duplicate_sku_without_overwriting_other_product(self):
        first_id=self.create_product(sku='DUP-1',name='Original')
        second_id=self.create_product(sku='DUP-2',name='Second')
        page=self.client.get('/admin/urun/{}/duzenle'.format(second_id))
        response=self.client.post('/admin/urun/{}/duzenle'.format(second_id),data=self.product_data(
            name='Second changed',sku='dup-1',csrf_token=self.csrf(page),
        ))
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT name FROM products WHERE id=?',(first_id,)).fetchone()[0],'Original')
            self.assertEqual(db.execute('SELECT name FROM products WHERE id=?',(second_id,)).fetchone()[0],'Second')

    def test_product_sku_and_barcode_duplicates_are_rejected_case_insensitively(self):
        self.client.post('/admin/urunler',data=self.product_data(sku='Sku-Unique',barcode='EAN-1'))
        self.client.post('/admin/urunler',data=self.product_data(sku='sku-unique',name='Duplicate SKU'))
        self.client.post('/admin/urunler',data=self.product_data(sku='SKU-OTHER',barcode='ean-1'))
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT COUNT(*) FROM products').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT name FROM products').fetchone()[0],'Test lamp')

    def test_multiple_product_photos_create_a_primary_gallery(self):
        data=self.product_data(sku='PHOTO-1')
        data['images']=[(io.BytesIO(png_image()),'front.png'),(io.BytesIO(png_image()),'rear.png')]
        response=self.client.post('/admin/urunler',data=data,content_type='multipart/form-data')
        self.assertEqual(response.status_code,200)
        with flask_app.app_context():
            db=get_db()
            product=db.execute('SELECT id,image FROM products').fetchone()
            images=db.execute('SELECT image_path,is_primary,sort_order FROM product_images WHERE product_id=? ORDER BY sort_order',(product['id'],)).fetchall()
            self.assertEqual(len(images),2)
            self.assertEqual(sum(row['is_primary'] for row in images),1)
            self.assertEqual(product['image'],images[0]['image_path'])
            self.assertEqual([row['sort_order'] for row in images],[0,1])

    def test_primary_photo_selection_updates_catalog_main_image(self):
        product_id=self.create_product(sku='PHOTO-2')
        page=self.client.get('/admin/urun/{}/duzenle'.format(product_id))
        payload=self.product_data(sku='PHOTO-2',csrf_token=self.csrf(page))
        payload['images']=[(io.BytesIO(png_image()),'first.png'),(io.BytesIO(png_image()),'second.png')]
        self.client.post('/admin/urun/{}/duzenle'.format(product_id),data=payload,content_type='multipart/form-data')
        with flask_app.app_context():
            images=get_db().execute('SELECT id,image_path FROM product_images WHERE product_id=? ORDER BY sort_order',(product_id,)).fetchall()
        edit_page=self.client.get('/admin/urun/{}/duzenle'.format(product_id))
        response=self.client.post(
            '/admin/urun/{}/gorsel/{}/ana'.format(product_id,images[1]['id']),
            data={'csrf_token':self.csrf(edit_page)},
        )
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT image FROM products WHERE id=?',(product_id,)).fetchone()[0],images[1]['image_path'])
            self.assertEqual(db.execute('SELECT is_primary FROM product_images WHERE id=?',(images[1]['id'],)).fetchone()[0],1)
        self.assertIn(images[1]['image_path'].encode(),self.client.get('/urun/{}'.format(product_id)).data)

    def test_product_gallery_can_be_reordered_and_deleted(self):
        product_id=self.create_product(sku='PHOTO-3')
        page=self.client.get('/admin/urun/{}/duzenle'.format(product_id))
        data=self.product_data(sku='PHOTO-3',csrf_token=self.csrf(page))
        data['images']=[(io.BytesIO(png_image()),'one.png'),(io.BytesIO(png_image()),'two.png'),(io.BytesIO(png_image()),'three.png')]
        self.client.post('/admin/urun/{}/duzenle'.format(product_id),data=data,content_type='multipart/form-data')
        with flask_app.app_context():
            db=get_db()
            images=db.execute('SELECT id,sort_order,image_path FROM product_images WHERE product_id=? ORDER BY sort_order',(product_id,)).fetchall()
        page=self.client.get('/admin/urun/{}/duzenle'.format(product_id))
        self.client.post('/admin/urun/{}/gorsel/{}/sirala'.format(product_id,images[0]['id']),data={
            'direction':'down','csrf_token':self.csrf(page),
        })
        with flask_app.app_context():
            order=[row['id'] for row in get_db().execute('SELECT id FROM product_images WHERE product_id=? ORDER BY sort_order',(product_id,))]
        self.assertEqual(order,[images[1]['id'],images[0]['id'],images[2]['id']])
        page=self.client.get('/admin/urun/{}/duzenle'.format(product_id))
        response=self.client.post(
            '/admin/urun/{}/gorsel/{}/sil'.format(product_id,images[1]['id']),
            data={'csrf_token':self.csrf(page)},
        )
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            db=get_db()
            remaining=db.execute('SELECT image_path,is_primary FROM product_images WHERE product_id=?',(product_id,)).fetchall()
            product_image=db.execute('SELECT image FROM products WHERE id=?',(product_id,)).fetchone()[0]
            self.assertEqual(len(remaining),2)
            self.assertEqual(sum(row['is_primary'] for row in remaining),1)
            self.assertEqual(product_image,next(row['image_path'] for row in remaining if row['is_primary']))

    def test_verified_vehicle_compatibility_is_saved_and_shown_in_detail(self):
        data=self.product_data(sku='FIT-1')
        data.update({
            'compat_brand':['BMW','Audi'],'compat_model':['3 Serisi','A4'],
            'compat_body':['F30','B8'],'compat_year_from':['2012','2008'],
            'compat_year_to':['2018','2015'],'compat_headlight':['LED','Xenon'],
            'compat_bulb':['H7','D3S'],'compat_socket':['PX26d','PK32d-5'],
        })
        self.client.post('/admin/urunler',data=data)
        with flask_app.app_context():
            product_id=get_db().execute('SELECT id FROM products WHERE code=?',('FIT-1',)).fetchone()[0]
            self.assertEqual(get_db().execute('SELECT COUNT(*) FROM product_compatibility WHERE product_id=?',(product_id,)).fetchone()[0],2)
        page=self.client.get('/urun/{}'.format(product_id))
        self.assertIn(b'BMW 3 Serisi',page.data)
        self.assertIn(b'F30',page.data)
        self.assertIn(b'2012',page.data)

    def test_product_fitment_can_reference_a_catalog_body_and_uses_its_canonical_period(self):
        with flask_app.app_context():
            db=get_db()
            brand_id=db.execute(
                'INSERT INTO vehicle_brands(name,name_key) VALUES (?,?)',('BMW','bmw'),
            ).lastrowid
            model_id=db.execute(
                'INSERT INTO vehicle_models(brand_id,name,name_key) VALUES (?,?,?)',
                (brand_id,'3 Serisi','3 serisi'),
            ).lastrowid
            body_id=db.execute(
                'INSERT INTO vehicle_bodies(model_id,body_code,body_code_key,production_year_from,production_year_to) '
                'VALUES (?,?,?,?,?)',(model_id,'F30','f30',2012,2018),
            ).lastrowid
            db.commit()
        data=self.product_data(sku='FIT-CATALOG-1')
        data.update({
            'compat_vehicle_body_id':[str(body_id)],
            'compat_headlight':['LED'],'compat_bulb':['H7'],'compat_socket':['PX26d'],
        })
        self.client.post('/admin/urunler',data=data)
        with flask_app.app_context():
            row=get_db().execute(
                'SELECT id,vehicle_brand,vehicle_model,body_code,year_from,year_to,vehicle_body_id,verification_status '
                'FROM product_compatibility WHERE product_id=(SELECT id FROM products WHERE code=?)',
                ('FIT-CATALOG-1',),
            ).fetchone()
            self.assertEqual(tuple(row[1:]),('BMW','3 Serisi','F30',2012,2018,body_id,'unverified'))
            compatibility_id=row['id']
            product_id=get_db().execute('SELECT id FROM products WHERE code=?',('FIT-CATALOG-1',)).fetchone()['id']
        product_page=self.client.get('/urun/{}'.format(product_id))
        self.assertNotIn(b'BMW 3 Serisi',product_page.data)
        self.assertIn('doğrulanmış araç uyumluluğu'.encode(),product_page.data)
        edit_page=self.client.get('/admin/urun/{}/duzenle'.format(product_id))
        self.assertEqual(edit_page.status_code,200)
        self.assertIn('name="compat_vehicle_year"'.encode(),edit_page.data)
        self.assertIn('Doğrulanmamış kayıt'.encode(),edit_page.data)
        edit_data=self.product_data(sku='FIT-CATALOG-1')
        edit_data.update({
            'compat_id':[str(compatibility_id)],'compat_brand':['BMW'],
            'compat_model':['3 Serisi'],'compat_body':['F30'],
            'compat_year_from':['2012'],'compat_year_to':['2018'],
            'compat_headlight':['LED'],'compat_bulb':['H7'],'compat_socket':['PX26d'],
        })
        duplicate_data=dict(edit_data)
        duplicate_data['compat_id']=[str(compatibility_id),str(compatibility_id)]
        self.assertEqual(
            self.client.post('/admin/urun/{}/duzenle'.format(product_id),data=duplicate_data).status_code,
            400,
        )
        self.assertEqual(
            self.client.post('/admin/urun/{}/duzenle'.format(product_id),data=edit_data).status_code,
            302,
        )
        with flask_app.app_context():
            self.assertEqual(
                get_db().execute(
                    'SELECT verification_status FROM product_compatibility WHERE product_id=?',
                    (product_id,),
                ).fetchone()['verification_status'],
                'unverified',
            )
        mismatched_data=self.product_data(sku='FIT-CATALOG-MISMATCH')
        mismatched_data.update({
            'compat_vehicle_body_id':[str(body_id)],
            'compat_vehicle_brand_id':['999'],
            'compat_vehicle_model_id':[str(model_id)],
            'compat_vehicle_year':['2015'],
        })
        self.assertEqual(self.client.post('/admin/urunler',data=mismatched_data).status_code,400)
        with flask_app.app_context():
            self.assertIsNone(
                get_db().execute('SELECT id FROM products WHERE code=?',('FIT-CATALOG-MISMATCH',)).fetchone()
            )

    def test_unconfirmed_compatibility_is_not_guessed_or_auto_assigned(self):
        product_id=self.create_product(sku='FIT-UNKNOWN')
        with flask_app.app_context():
            self.assertEqual(get_db().execute('SELECT COUNT(*) FROM product_compatibility WHERE product_id=?',(product_id,)).fetchone()[0],0)
        page=self.client.get('/urun/{}'.format(product_id))
        self.assertIn('doğrulanmış araç uyumluluğu'.encode(),page.data)

    def test_catalog_filters_work_together_without_duplicate_products(self):
        selected_id=self.create_product(name='F30 LED lamp',sku='CAT-1',price=80,stock=4,brand='Philips')
        other_id=self.create_product(name='BMW unrelated',sku='CAT-2',price=90,stock=4,brand='Philips')
        self.add_compatibility(selected_id)
        response=self.client.get(
            '/urunler?category={}&brand=Philips&car_brand=BMW&car_model=3+Serisi&body_code=F30&min_price=70&max_price=90&stock=in_stock&sort=price_asc&q=F30'.format(self.category_id())
        )
        self.assertEqual(response.status_code,200)
        self.assertIn(b'F30 LED lamp',response.data)
        self.assertNotIn(b'BMW unrelated',response.data)
        with flask_app.app_context():
            result=get_db().execute(
                'SELECT p.id FROM products p WHERE p.id=? AND EXISTS (SELECT 1 FROM product_compatibility pc WHERE pc.product_id=p.id AND pc.vehicle_brand=? AND pc.vehicle_model=? AND pc.body_code=?)',
                (selected_id,'BMW','3 Serisi','F30'),
            ).fetchall()
            self.assertEqual([row['id'] for row in result],[selected_id])

    def test_catalog_price_range_stock_filter_and_sorting(self):
        low=self.create_product(name='Low price',sku='SORT-1',price=20,stock=1)
        high=self.create_product(name='High price',sku='SORT-2',price=70,stock=8)
        self.create_product(name='Out of stock',sku='SORT-3',price=45,stock=0)
        response=self.client.get('/urunler?min_price=30&max_price=80&stock=in_stock&sort=price_desc')
        self.assertEqual(response.status_code,200)
        self.assertIn(b'High price',response.data)
        self.assertNotIn(b'Low price',response.data)
        self.assertNotIn(b'Out of stock',response.data)
        response=self.client.get('/urunler?min_price=80&max_price=30')
        self.assertEqual(response.status_code,400)

    def test_new_and_best_selling_catalog_filters(self):
        new_id=self.create_product(name='New arrival',sku='NEW-1',is_new=1)
        regular_id=self.create_product(name='Regular item',sku='REG-1')
        with flask_app.app_context():
            db=get_db()
            order_id=db.execute(
                'INSERT INTO orders(order_no,status) VALUES (?,?)',('BEST-SELLER-TEST','Tamamlandı')
            ).lastrowid
            db.execute(
                'INSERT INTO order_items(order_id,product_id,quantity,unit_price,name) VALUES (?,?,?,?,?)',
                (order_id,new_id,1,100,'New arrival'),
            )
            db.execute(
                'INSERT INTO order_items(order_id,product_id,quantity,unit_price,name) VALUES (?,?,?,?,?)',
                (order_id,regular_id,6,100,'Regular item'),
            )
            db.commit()
        new_response=self.client.get('/urunler?new=1')
        self.assertIn(b'New arrival',new_response.data)
        self.assertNotIn(b'Regular item',new_response.data)
        best_response=self.client.get('/urunler?sort=best_selling')
        self.assertLess(best_response.data.index(b'Regular item'),best_response.data.index(b'New arrival'))

    def test_dealer_price_filter_uses_the_same_discounted_price_as_cards(self):
        with flask_app.app_context():
            get_db().execute(
                'INSERT INTO users(name,email,password,role,dealer_status,dealer_discount) VALUES (?,?,?,?,?,?)',
                ('Approved dealer','dealer-filter@example.test',generate_password_hash('DealerPassword!2026'),'dealer','approved',20),
            )
            get_db().commit()
        self.create_product(name='Retail 100 dealer 80',sku='PRICE-D1',price=100,dealer_discount=20)
        discounted_id=self.create_product(name='Retail 80 dealer 76',sku='PRICE-D2',price=80,dealer_discount=5)
        dealer=flask_app.test_client()
        page=dealer.get('/login')
        dealer.post('/login',data={
            'email':'dealer-filter@example.test','password':'DealerPassword!2026',
            'csrf_token':self.csrf(page),
        })
        response=dealer.get('/urunler?min_price=75&max_price=77&sort=price_asc')
        self.assertIn(b'Retail 80 dealer 76',response.data)
        self.assertNotIn(b'Retail 100 dealer 80',response.data)
        with flask_app.app_context():
            self.assertEqual(get_db().execute('SELECT id FROM products WHERE code=?',('PRICE-D2',)).fetchone()[0],discounted_id)

    def test_normal_customer_sees_only_normal_price_on_home_catalog_and_detail(self):
        product_id=self.create_product(name='Price lamp',sku='PRICE-1',price=125,stock=3,dealer_discount=15)
        for path in ('/','/urunler','/urun/{}'.format(product_id)):
            response=self.client.get(path)
            self.assertEqual(response.status_code,200)
            self.assertIn(b'125.00 TL',response.data)
            self.assertNotIn(b'Bayi fiyat',response.data)

    def test_approved_dealer_product_price_matches_cart_and_order(self):
        with flask_app.app_context():
            cursor=get_db().execute(
                'INSERT INTO users(name,email,password,role,dealer_status,dealer_discount) VALUES (?,?,?,?,?,?)',
                ('Approved dealer','dealer@example.test',generate_password_hash('DealerPassword!2026'),'dealer','approved',20),
            )
            dealer_id=cursor.lastrowid
            get_db().commit()
        product_id=self.create_product(name='Dealer lamp',sku='DEALER-1',price=100,stock=5,dealer_discount=15)
        dealer=flask_app.test_client()
        login_page=dealer.get('/login')
        dealer.post('/login',data={
            'email':'dealer@example.test','password':'DealerPassword!2026',
            'csrf_token':self.csrf(login_page),
        })
        detail=dealer.get('/urun/{}'.format(product_id))
        self.assertIn(b'85.00 TL',detail.data)
        self.assertIn(b'%15.00 iskonto',detail.data)
        page=dealer.get('/cart')
        dealer.post('/cart/add/{}'.format(product_id),data={
            'quantity':'2','csrf_token':self.csrf(page),
        })
        cart=dealer.get('/cart')
        self.assertIn(b'170.00 TL',cart.data)
        idempotency=re.search(rb'name="idempotency_key" value="([^"]+)"',cart.data).group(1).decode()
        response=dealer.post('/siparis/olustur',data={
            'name':'Dealer','phone':'05000000000','city':'Batman','address':'Dealer address',
            'idempotency_key':idempotency,'csrf_token':self.csrf(cart),
        })
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            db=get_db()
            order=db.execute('SELECT user_id,total,discount_total FROM orders').fetchone()
            item=db.execute('SELECT unit_price,discount_percent FROM order_items').fetchone()
            self.assertEqual(order['user_id'],dealer_id)
            self.assertEqual((order['total'],order['discount_total']),(170,30))
            self.assertEqual((item['unit_price'],item['discount_percent']),(85,15))

    def test_out_of_stock_product_cannot_be_added_to_cart(self):
        product_id=self.create_product(sku='OUT-1',stock=0)
        page=self.client.get('/urunler')
        response=self.client.post('/cart/add/{}'.format(product_id),data={'csrf_token':self.csrf(page)})
        self.assertEqual(response.status_code,404)
        with flask_app.app_context():
            self.assertEqual(get_db().execute('SELECT COUNT(*) FROM cart_items').fetchone()[0],0)

    def test_csv_import_preview_and_apply_create_product_and_stock_ledger(self):
        output=io.StringIO(newline='')
        writer=csv.DictWriter(output,fieldnames=PRODUCT_IMPORT_FIELDS)
        writer.writeheader()
        writer.writerow({
            'name':'CSV lamp','sku':'CSV-1','stock_code':'CSV-STOCK-1','category':'Farlar',
            'brand':'Osram','price':'50.25','stock':'4','min_stock':'1','featured':'1',
        })
        preview=self.submit_import('products.csv',output.getvalue().encode('utf-8'))
        self.assertEqual(preview.status_code,200)
        self.assertIn(b'CSV lamp',preview.data)
        batch_id=self.import_batch_id(preview)
        applied=self.apply_import(preview,batch_id)
        self.assertEqual(applied.status_code,200)
        self.assertIn(b'1 yeni \xc3\xbcr\xc3\xbcn',applied.data)
        with flask_app.app_context():
            db=get_db()
            product=db.execute('SELECT * FROM products WHERE code=?',('CSV-1',)).fetchone()
            self.assertEqual((product['stock_code'],product['price'],product['stock'],product['is_featured']),('CSV-STOCK-1',50.25,4,1))
            self.assertEqual(db.execute("SELECT movement_type FROM stock_movements WHERE product_id=?",(product['id'],)).fetchone()[0],'new_product_entry')

    def test_xlsx_import_preview_and_apply(self):
        row={
            'name':'Excel lamp','sku':'XLSX-1','stock_code':'XLSX-STOCK','category':'Farlar',
            'brand':'Hella','price':'88.40','stock':'2','min_stock':'1','active':'1',
        }
        data=_xlsx_workbook_bytes([PRODUCT_IMPORT_FIELDS,[row.get(field,'') for field in PRODUCT_IMPORT_FIELDS]])
        preview=self.submit_import('products.xlsx',data)
        self.assertEqual(preview.status_code,200)
        self.assertIn(b'Excel lamp',preview.data)
        applied=self.apply_import(preview,self.import_batch_id(preview))
        self.assertEqual(applied.status_code,200)
        with flask_app.app_context():
            self.assertEqual(get_db().execute('SELECT COUNT(*) FROM products WHERE code=?',('XLSX-1',)).fetchone()[0],1)

    def test_import_existing_sku_is_never_overwritten_without_confirmation(self):
        product_id=self.create_product(name='Do not overwrite',sku='IMPORT-EXIST',price=12)
        output=io.StringIO(newline='')
        writer=csv.DictWriter(output,fieldnames=PRODUCT_IMPORT_FIELDS)
        writer.writeheader()
        writer.writerow({'name':'Changed','sku':'IMPORT-EXIST','category':'Farlar','price':'90','stock':'6'})
        preview=self.submit_import('update.csv',output.getvalue().encode())
        batch_id=self.import_batch_id(preview)
        applied=self.apply_import(preview,batch_id)
        self.assertEqual(applied.status_code,200)
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT name,price FROM products WHERE id=?',(product_id,)).fetchone()[:],('Do not overwrite',12))
        self.assertEqual(self.apply_import(preview,batch_id).status_code,409)

    def test_import_update_option_updates_existing_and_audits_stock_delta(self):
        product_id=self.create_product(name='Old import product',sku='IMPORT-UPDATE',price=12,stock=2)
        output=io.StringIO(newline='')
        writer=csv.DictWriter(output,fieldnames=PRODUCT_IMPORT_FIELDS)
        writer.writeheader()
        writer.writerow({'name':'Updated from CSV','sku':'IMPORT-UPDATE','category':'Farlar','price':'90','stock':'5'})
        preview=self.submit_import('update.csv',output.getvalue().encode())
        applied=self.apply_import(preview,self.import_batch_id(preview),update_existing=True)
        self.assertEqual(applied.status_code,200)
        with flask_app.app_context():
            db=get_db()
            product=db.execute('SELECT name,price,stock FROM products WHERE id=?',(product_id,)).fetchone()
            self.assertEqual(tuple(product),('Updated from CSV',90,5))
            movement=db.execute('SELECT movement_type,quantity_delta FROM stock_movements WHERE product_id=?',(product_id,)).fetchone()
            self.assertEqual(tuple(movement),('manual_increase',3))

    def test_import_preview_reports_invalid_rows_and_skips_them(self):
        output=io.StringIO(newline='')
        writer=csv.DictWriter(output,fieldnames=PRODUCT_IMPORT_FIELDS)
        writer.writeheader()
        writer.writerow({'name':'Bad category','sku':'BAD-1','category':'Unknown category','price':'10'})
        preview=self.submit_import('invalid.csv',output.getvalue().encode())
        self.assertEqual(preview.status_code,200)
        self.assertIn('Kategori bulunamadı'.encode(),preview.data)
        applied=self.apply_import(preview,self.import_batch_id(preview))
        self.assertEqual(applied.status_code,200)
        with flask_app.app_context():
            self.assertEqual(get_db().execute('SELECT COUNT(*) FROM products').fetchone()[0],0)

    def test_category_create_edit_reorder_and_standard_category_add_are_non_destructive(self):
        original_count=None
        with flask_app.app_context():
            original_count=get_db().execute('SELECT COUNT(*) FROM categories').fetchone()[0]
        page=self.client.get('/admin/kategoriler')
        token=self.csrf(page)
        self.client.post('/admin/kategoriler',data={'action':'add','name':'Test category','sort_order':'55','csrf_token':token})
        with flask_app.app_context():
            category=get_db().execute('SELECT id FROM categories WHERE name=?',('Test category',)).fetchone()
            category_id=category['id']
        self.client.post('/admin/kategoriler',data={
            'action':'update','category_id':str(category_id),'name':'Renamed test category','csrf_token':token,
        })
        page=self.client.get('/admin/kategoriler')
        with flask_app.app_context():
            category_ids=[row['id'] for row in get_db().execute('SELECT id FROM categories ORDER BY id')]
        reorder_data=[('action','reorder'),('csrf_token',self.csrf(page))]
        for index,category_id in enumerate(category_ids):
            reorder_data.extend([('category_id',str(category_id)),('sort_order',str(len(category_ids)-index))])
        from werkzeug.datastructures import MultiDict
        self.client.post('/admin/kategoriler',data=MultiDict(reorder_data))
        self.client.post('/admin/kategoriler',data={'action':'add_standard','csrf_token':self.csrf(self.client.get('/admin/kategoriler'))})
        with flask_app.app_context():
            db=get_db()
            self.assertIsNotNone(db.execute('SELECT id FROM categories WHERE name=?',('Renamed test category',)).fetchone())
            self.assertIsNotNone(db.execute('SELECT id FROM categories WHERE name=?',('Komple Farlar',)).fetchone())
            self.assertGreaterEqual(db.execute('SELECT COUNT(*) FROM categories').fetchone()[0],original_count+1)

    def test_non_admin_cannot_manage_products_categories_or_imports(self):
        with flask_app.app_context():
            get_db().execute(
                'INSERT INTO users(name,email,password,role) VALUES (?,?,?,?)',
                ('Customer','customer@example.test',generate_password_hash('CustomerPassword!2026'),'customer'),
            )
            get_db().commit()
        customer=flask_app.test_client()
        page=customer.get('/login')
        customer.post('/login',data={
            'email':'customer@example.test','password':'CustomerPassword!2026',
            'csrf_token':self.csrf(page),
        })
        public=customer.get('/')
        token=self.csrf(public)
        self.assertEqual(customer.get('/admin/urunler').status_code,403)
        self.assertEqual(customer.get('/admin/kategoriler').status_code,403)
        self.assertEqual(customer.post('/admin/urunler',data={
            'name':'Unauthorized','code':'NOPE','csrf_token':token,
        }).status_code,403)
        self.assertEqual(customer.post('/admin/urun-ice-aktar/preview',data={
            'csrf_token':token,'file':(io.BytesIO(b'name,sku\nNo,NO-1'),'no.csv'),
        },content_type='multipart/form-data').status_code,403)

    def test_catalog_only_exposes_existing_category_vehicle_facets(self):
        product_id=self.create_product(name='Facet lamp',sku='FACET-1')
        self.add_compatibility(product_id)
        response=self.client.get('/urunler?car_brand=BMW')
        self.assertIn(b'BMW',response.data)
        self.assertIn(b'3 Serisi',response.data)
        with flask_app.app_context():
            self.assertEqual(get_db().execute('SELECT COUNT(*) FROM product_compatibility WHERE product_id=?',(product_id,)).fetchone()[0],1)

    def test_schema_migration_adds_catalog_tables_without_changing_legacy_product_data(self):
        legacy_path=os.path.join(self.temp_dir.name,'legacy_catalog.sqlite3')
        import sqlite3
        legacy=sqlite3.connect(legacy_path)
        legacy.executescript('''
            CREATE TABLE users(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL,role TEXT DEFAULT 'customer',active INTEGER DEFAULT 1,phone TEXT,company TEXT,city TEXT,tax_number TEXT,tax_office TEXT,address TEXT,dealer_status TEXT DEFAULT 'none',dealer_discount REAL DEFAULT 20);
            CREATE TABLE categories(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT UNIQUE NOT NULL);
            CREATE TABLE products(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,code TEXT,category_id INTEGER,brand TEXT,model TEXT,description TEXT,specs TEXT,price REAL DEFAULT 0,stock INTEGER DEFAULT 0,image TEXT,active INTEGER DEFAULT 1);
            CREATE TABLE orders(id INTEGER PRIMARY KEY AUTOINCREMENT,order_no TEXT UNIQUE NOT NULL,user_id INTEGER,name TEXT,phone TEXT,city TEXT,address TEXT,subtotal REAL,total REAL,status TEXT DEFAULT 'Ödeme Bekleniyor',created_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE order_items(id INTEGER PRIMARY KEY AUTOINCREMENT,order_id INTEGER,product_id INTEGER,quantity INTEGER,unit_price REAL,name TEXT);
            INSERT INTO users(name,email,password,role) VALUES ('Legacy admin','admin@batmanfarstop.local','hash','admin');
            INSERT INTO categories(name) VALUES ('Legacy category');
            INSERT INTO products(name,code,category_id,model,description,price,stock,image) VALUES ('Legacy lamp','OLD-1',1,'F30','Keep this description',75,3,'legacy.png');
        ''')
        legacy.commit()
        legacy.close()
        with patch('app.DB_PATH',legacy_path):
            with flask_app.app_context():
                init_db()
                db=get_db()
                product=db.execute('SELECT name,code,model,description,stock,image,barcode FROM products WHERE id=1').fetchone()
                self.assertEqual(tuple(product),('Legacy lamp','OLD-1','F30','Keep this description',3,'legacy.png',None))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM product_compatibility').fetchone()[0],0)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM product_images').fetchone()[0],0)
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],9)
                self.assertIn(
                    'vehicle_body_id',
                    {row['name'] for row in db.execute('PRAGMA table_info(product_compatibility)')},
                )
                self.assertEqual(list(db.execute('PRAGMA foreign_key_check')),[])

    def test_vehicle_catalog_migration_preserves_existing_text_fitments(self):
        product_id=self.create_product(sku='FIT-MIGRATION')
        with flask_app.app_context():
            db=get_db()
            db.execute(
                'INSERT INTO product_compatibility(product_id,vehicle_brand,vehicle_model,body_code,year_from,year_to,bulb_type) '
                'VALUES (?,?,?,?,?,?,?)',
                (product_id,'BMW','3 Serisi','F30',2012,2018,'H7'),
            )
            db.execute('PRAGMA user_version = 5')
            db.commit()
        with flask_app.app_context():
            init_db()
            db=get_db()
            fitment=db.execute(
                'SELECT vehicle_brand,vehicle_model,body_code,year_from,year_to,bulb_type,vehicle_body_id,verification_status '
                'FROM product_compatibility WHERE product_id=?',(product_id,),
            ).fetchone()
            self.assertEqual(tuple(fitment),('BMW','3 Serisi','F30',2012,2018,'H7',None,'verified'))
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],9)
            self.assertEqual(list(db.execute('PRAGMA foreign_key_check')),[])

    def test_fitment_submission_migration_preserves_existing_lighting_records(self):
        with flask_app.app_context():
            db=get_db()
            brand_id=db.execute(
                'INSERT INTO vehicle_brands(name,name_key) VALUES (?,?)',
                ('Migration Make','migration make'),
            ).lastrowid
            model_id=db.execute(
                'INSERT INTO vehicle_models(brand_id,name,name_key) VALUES (?,?,?)',
                (brand_id,'Migration Model','migration model'),
            ).lastrowid
            body_id=db.execute(
                'INSERT INTO vehicle_bodies(model_id,body_code,body_code_key,production_year_from,production_year_to) '
                'VALUES (?,?,?,?,?)',(model_id,'M1','m1',2010,2015),
            ).lastrowid
            config_id=db.execute(
                'INSERT INTO vehicle_light_configurations('
                'vehicle_body_id,configuration_name,configuration_key,headlight_technology,'
                'headlight_optics,equipment_type) VALUES (?,?,?,?,?,?)',
                (body_id,'Factory halogen','factory halogen','Halojen far','unknown','factory'),
            ).lastrowid
            db.execute(
                'INSERT INTO vehicle_light_bulbs(configuration_id,position,bulb_type) VALUES (?,?,?)',
                (config_id,'low_beam','H7'),
            )
            db.execute('PRAGMA user_version = 7')
            db.commit()
        with flask_app.app_context():
            init_db()
            db=get_db()
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],9)
            self.assertEqual(
                tuple(db.execute(
                    'SELECT configuration_name,verification_status FROM vehicle_light_configurations WHERE id=?',
                    (config_id,),
                ).fetchone()),
                ('Factory halogen','unverified'),
            )
            self.assertEqual(
                tuple(db.execute(
                    'SELECT position,bulb_type FROM vehicle_light_bulbs WHERE configuration_id=?',
                    (config_id,),
                ).fetchone()),
                ('low_beam','H7'),
            )
            self.assertEqual(list(db.execute('PRAGMA foreign_key_check')),[])


if __name__=='__main__':
    unittest.main()
