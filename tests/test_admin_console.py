import os
import re
import sqlite3
import tempfile
import unittest
import struct
import zlib
from datetime import date
from unittest.mock import patch

os.environ['SECRET_KEY']='test-secret-key-with-at-least-32-characters'
os.environ['ADMIN_PASSWORD']='TestAdminPassword!2026'
os.environ['APP_ENV']='test'

from werkzeug.security import generate_password_hash
from app import app as flask_app, get_db, init_db


def png_image():
    def chunk(kind,payload):
        body=kind+payload
        return struct.pack('>I',len(payload))+body+struct.pack('>I',zlib.crc32(body)&0xffffffff)
    header=struct.pack('>IIBBBBB',1,1,8,6,0,0,0)
    pixels=zlib.compress(b'\x00\xff\x00\x00\xff')
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',header)+chunk(b'IDAT',pixels)+chunk(b'IEND',b'')


class AdminConsoleTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir=tempfile.TemporaryDirectory()
        self.db_path=os.path.join(self.temp_dir.name,'admin.sqlite3')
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
        self.login(self.client,'admin@batmanfarstop.local','TestAdminPassword!2026')

    def tearDown(self):
        flask_app.config['TESTING']=self.old_testing
        self.db_patch.stop()
        self.upload_patch.stop()
        self.temp_dir.cleanup()

    def csrf(self,response):
        match=re.search(rb'name="csrf-token" content="([^"]+)"',response.data)
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def login(self,client,email,password):
        page=client.get('/login')
        response=client.post('/login',data={
            'email':email,'password':password,'csrf_token':self.csrf(page),
        })
        self.assertEqual(response.status_code,302)
        return response

    def token_for_admin_post(self):
        return self.csrf(self.client.get('/admin'))

    def test_dashboard_uses_live_database_and_renders_zero_state(self):
        response=self.client.get('/admin')
        self.assertEqual(response.status_code,200)
        self.assertIn(b'0.00 TL',response.data)
        self.assertIn('Genel Bakış'.encode(),response.data)

    def test_admin_console_pages_render(self):
        for path in ('/admin/musteriler','/admin/bayiler','/admin/talepler','/admin/staff','/admin/audit','/admin/ayarlar','/admin/araclar','/admin/urun/yeni','/bildirimler'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code,200)
        self.assertIn(b'HIR2 / 9012',self.client.get('/admin/urun/yeni').data)

    def test_vehicle_catalog_crud_allows_two_bodies_in_same_production_year(self):
        token=self.token_for_admin_post()
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'add_brand','name':'BMW',
        })
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'add_brand','name':'bmw',
        })
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT COUNT(*) FROM vehicle_brands').fetchone()[0],1)
            brand_id=db.execute('SELECT id FROM vehicle_brands WHERE name=?',('BMW',)).fetchone()['id']

        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'add_model','brand_id':brand_id,'name':'3 Serisi',
        })
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'add_model','brand_id':brand_id,'name':'3 serisi',
        })
        with flask_app.app_context():
            db=get_db()
            self.assertEqual(db.execute('SELECT COUNT(*) FROM vehicle_models').fetchone()[0],1)
            model_id=db.execute('SELECT id FROM vehicle_models WHERE brand_id=?',(brand_id,)).fetchone()['id']

        for body_code,year_to in (('F30','2018'),('F31','2019')):
            response=self.client.post('/admin/araclar',data={
                'csrf_token':token,'action':'add_body','model_id':model_id,
                'body_code':body_code,'production_year_from':'2012',
                'production_year_to':year_to,
            })
            self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            db=get_db()
            bodies=db.execute(
                'SELECT body_code,production_year_from,production_year_to FROM vehicle_bodies '
                'WHERE model_id=? ORDER BY body_code',(model_id,),
            ).fetchall()
            self.assertEqual([tuple(row) for row in bodies],[('F30',2012,2018),('F31',2012,2019)])
            body_id=db.execute(
                'SELECT id FROM vehicle_bodies WHERE model_id=? AND body_code=?',(model_id,'F30')
            ).fetchone()['id']
        models_response=self.client.get('/admin/araclar/api/marka/{}/modeller'.format(brand_id))
        self.assertEqual([row['name'] for row in models_response.get_json()['models']],['3 Serisi'])
        bodies_response=self.client.get(
            '/admin/araclar/api/model/{}/kasalar?year=2015'.format(model_id)
        )
        self.assertEqual(
            [row['body_code'] for row in bodies_response.get_json()['bodies']],
            ['F30','F31'],
        )
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'update_body','body_id':body_id,'model_id':model_id,
            'body_code':'F30','production_year_from':'2013','production_year_to':'2018',
        })
        with flask_app.app_context():
            self.assertEqual(
                tuple(get_db().execute(
                    'SELECT production_year_from,production_year_to FROM vehicle_bodies WHERE id=?',(body_id,)
                ).fetchone()),
                (2013,2018),
            )
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'add_body','model_id':model_id,
            'body_code':'f30','production_year_from':'2015','production_year_to':'2020',
        })
        with flask_app.app_context():
            self.assertEqual(
                get_db().execute('SELECT COUNT(*) FROM vehicle_bodies WHERE model_id=?',(model_id,)).fetchone()[0],
                2,
            )
            product_id=get_db().execute(
                "INSERT INTO products(name) VALUES ('Catalog test product')"
            ).lastrowid
            get_db().execute(
                'INSERT INTO product_compatibility(product_id,vehicle_brand,vehicle_model,body_code,vehicle_body_id) '
                'VALUES (?,?,?,?,?)',
                (product_id,'BMW','3 Serisi','F30',body_id),
            )
            get_db().commit()
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'delete_body','body_id':body_id,
        })
        with flask_app.app_context():
            self.assertIsNotNone(
                get_db().execute('SELECT id FROM vehicle_bodies WHERE id=?',(body_id,)).fetchone()
            )
            self.assertEqual(get_db().execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_vehicle_catalog_rejects_requests_without_csrf(self):
        response=self.client.post('/admin/araclar',data={
            'action':'add_brand','name':'No CSRF',
        })
        self.assertEqual(response.status_code,400)

    def test_lighting_fitment_requires_source_verification_and_admin_approval(self):
        token=self.token_for_admin_post()
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'add_brand','name':'Test Marka',
        })
        with flask_app.app_context():
            brand_id=get_db().execute(
                'SELECT id FROM vehicle_brands WHERE name=?',('Test Marka',)
            ).fetchone()['id']
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'add_model','brand_id':brand_id,'name':'Test Model',
        })
        with flask_app.app_context():
            model_id=get_db().execute(
                'SELECT id FROM vehicle_models WHERE brand_id=?',(brand_id,)
            ).fetchone()['id']
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'add_body','model_id':model_id,'body_code':'T1',
            'production_year_from':'2020','production_year_to':'2024',
        })
        with flask_app.app_context():
            body_id=get_db().execute(
                'SELECT id FROM vehicle_bodies WHERE model_id=?',(model_id,)
            ).fetchone()['id']
        page=self.client.get('/admin/araclar/{}/aydinlatma'.format(body_id))
        self.assertEqual(page.status_code,200)
        self.assertIn(b'name="configuration_name"',page.data)
        self.assertIn(b'D4R',page.data)

        invalid_source=self.client.post(
            '/admin/araclar/{}/aydinlatma'.format(body_id),
            data={
                'csrf_token':token,'action':'add_configuration','configuration_name':'HTTP kaynak',
                'headlight_technology':'Halojen far','headlight_optics':'projector',
                'equipment_type':'factory','source_name':'Untrusted source',
                'source_url':'http://example.test/fitment',
            },
        )
        self.assertEqual(invalid_source.status_code,400)
        self.client.post('/admin/araclar/{}/aydinlatma'.format(body_id),data={
            'csrf_token':token,'action':'add_configuration',
            'configuration_name':'Fabrika halojen','headlight_technology':'Halojen far',
            'headlight_optics':'projector','equipment_type':'factory',
            'source_name':'Test katalog kaynağı',
            'source_url':'https://catalog.example.test/vehicle/T1',
            'notes':'Yönetici için iç not',
        })
        with flask_app.app_context():
            config_id=get_db().execute(
                'SELECT id FROM vehicle_light_configurations WHERE vehicle_body_id=?',(body_id,)
            ).fetchone()['id']
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'delete_body','body_id':body_id,
        })
        with flask_app.app_context():
            self.assertIsNotNone(get_db().execute(
                'SELECT id FROM vehicle_bodies WHERE id=?',(body_id,)
            ).fetchone())
        self.client.post('/admin/araclar/{}/aydinlatma'.format(body_id),data={
            'csrf_token':token,'action':'add_bulb','configuration_id':config_id,
            'position':'low_beam','bulb_type':'H7','socket_type':'PX26d',
        })
        public_url='/api/arac-aydinlatma/kasa/{}'.format(body_id)
        self.assertEqual(self.client.get(public_url).get_json()['configurations'],[])

        self.client.post('/admin/araclar/{}/aydinlatma'.format(body_id),data={
            'csrf_token':token,'action':'verify_configuration','configuration_id':config_id,
            'verified_at':date.today().isoformat(),
        })
        self.assertEqual(self.client.get(public_url).get_json()['configurations'],[])
        self.client.post('/admin/roles/create',data={
            'csrf_token':self.token_for_admin_post(),'role_name':'Araç kataloğu yöneticisi',
            'role_key':'vehicle_editor','permissions':['dashboard','products'],
        })
        self.client.post('/admin/staff/create',data={
            'csrf_token':self.token_for_admin_post(),'name':'Araç editörü',
            'email':'vehicle-editor@example.test','password':'StrongVehiclePassword!2026',
            'admin_role':'vehicle_editor',
        })
        editor=flask_app.test_client()
        self.login(editor,'vehicle-editor@example.test','StrongVehiclePassword!2026')
        editor_response=editor.post(
            '/admin/araclar/{}/aydinlatma'.format(body_id),
            data={
                'csrf_token':self.csrf(editor.get('/admin')),
                'action':'approve_configuration','configuration_id':config_id,
            },
        )
        self.assertEqual(editor_response.status_code,403)
        self.client.post('/admin/araclar/{}/aydinlatma'.format(body_id),data={
            'csrf_token':token,'action':'approve_configuration','configuration_id':config_id,
        })
        result=self.client.get(public_url).get_json()['configurations']
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['headlight_optics_label'],'Projektör mercekli')
        self.assertEqual(result[0]['lamps'][0]['position_label'],'Kısa far')
        self.assertEqual(result[0]['lamps'][0]['bulb_type'],'H7')
        self.assertEqual(result[0]['source_url'],'https://catalog.example.test/vehicle/T1')
        self.assertNotIn('notes',result[0])
        with flask_app.app_context():
            approval_audit=get_db().execute(
                "SELECT action FROM admin_audit_logs WHERE entity='vehicle_light_configuration' "
                'AND entity_id=? ORDER BY id DESC LIMIT 1',(str(config_id),)
            ).fetchone()
            self.assertEqual(approval_audit['action'],'vehicle_lighting_approved')

        self.client.post('/admin/araclar/{}/aydinlatma'.format(body_id),data={
            'csrf_token':token,'action':'add_bulb','configuration_id':config_id,
            'position':'high_beam','bulb_type':'H7',
        })
        self.assertEqual(self.client.get(public_url).get_json()['configurations'],[])
        self.client.post('/admin/araclar/{}/aydinlatma'.format(body_id),data={
            'csrf_token':token,'action':'verify_configuration','configuration_id':config_id,
            'verified_at':date.today().isoformat(),
        })
        self.client.post('/admin/araclar/{}/aydinlatma'.format(body_id),data={
            'csrf_token':token,'action':'approve_configuration','configuration_id':config_id,
        })

        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'update_body','body_id':body_id,'model_id':model_id,
            'body_code':'T1B','production_year_from':'2020','production_year_to':'2024',
        })
        self.assertEqual(self.client.get(public_url).get_json()['configurations'],[])
        with flask_app.app_context():
            status=get_db().execute(
                'SELECT verification_status,verified_at,approved_at FROM vehicle_light_configurations WHERE id=?',
                (config_id,),
            ).fetchone()
            self.assertEqual(tuple(status),('unverified',None,None))
            self.assertEqual(get_db().execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_guest_fitment_suggestion_stays_private_until_review_and_separate_approval(self):
        guest=flask_app.test_client()
        public_page=guest.get('/arac-aydinlatma')
        self.assertEqual(public_page.status_code,200)
        self.assertIn(b'HB5 / 9007',public_page.data)
        self.assertIn('uyumluluğunu doğrulamaz'.encode(),public_page.data)
        form_data={
            'brand_name':'Suggestion Marka','model_name':'Suggestion Model',
            'production_year':'2015','body_code':'SUG-1',
            'configuration_name':'Standart donanım',
            'headlight_technology':'Bilinmiyor','headlight_optics':'unknown',
            'equipment_type':'unknown','source_name':'Kullanıcı kaynağı',
            'source_url':'https://example.test/user-submission','notes':'Kontrol edilmeli.',
            'lamp_position':['low_beam','high_beam'],
            'lamp_type':['H7','H1'],'lamp_socket':['PX26d','P14.5s'],
            'csrf_token':self.csrf(public_page),
        }
        response=guest.post('/arac-aydinlatma',data=form_data)
        self.assertEqual(response.status_code,302)
        self.assertIn('#vehicle-fitment-suggestion',response.location)
        with flask_app.app_context():
            submission=get_db().execute(
                'SELECT id,status,submitter_user_id,reviewed_by,resulting_configuration_id '
                'FROM vehicle_fitment_submissions ORDER BY id DESC LIMIT 1'
            ).fetchone()
            self.assertEqual(tuple(submission)[1:],('pending',None,None,None))
            submission_id=submission['id']
            self.assertEqual(get_db().execute(
                'SELECT COUNT(*) FROM vehicle_fitment_submission_lamps WHERE submission_id=?',
                (submission_id,),
            ).fetchone()[0],2)
        self.assertIn(
            b'Kabul, yaln\xc4\xb1zca ayr\xc4\xb1 do\xc4\x9frulama',
            self.client.get('/admin/araclar/oneri').data,
        )

        save_data=dict(form_data)
        save_data.update({
            'submission_id':str(submission_id),'action':'save',
            'configuration_name':'Yönetici düzenlemesi',
            'csrf_token':self.token_for_admin_post(),
        })
        self.assertEqual(self.client.post('/admin/araclar/oneri',data=save_data).status_code,302)
        with flask_app.app_context():
            edited=get_db().execute(
                'SELECT status,configuration_name FROM vehicle_fitment_submissions WHERE id=?',
                (submission_id,),
            ).fetchone()
            self.assertEqual(tuple(edited),('pending','Yönetici düzenlemesi'))

        conversion_data=dict(save_data)
        conversion_data.update({
            'action':'convert',
            'csrf_token':self.token_for_admin_post(),'equipment_type':'factory',
        })
        self.assertEqual(
            self.client.post('/admin/araclar/oneri',data=conversion_data).status_code,
            302,
        )
        with flask_app.app_context():
            self.assertEqual(get_db().execute(
                'SELECT status FROM vehicle_fitment_submissions WHERE id=?',(submission_id,)
            ).fetchone()['status'],'pending')

        token=self.token_for_admin_post()
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'add_brand','name':'Suggestion Marka',
        })
        with flask_app.app_context():
            brand_id=get_db().execute(
                'SELECT id FROM vehicle_brands WHERE name=?',('Suggestion Marka',)
            ).fetchone()['id']
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'add_model','brand_id':brand_id,
            'name':'Suggestion Model',
        })
        with flask_app.app_context():
            model_id=get_db().execute(
                'SELECT id FROM vehicle_models WHERE brand_id=?',(brand_id,)
            ).fetchone()['id']
        self.client.post('/admin/araclar',data={
            'csrf_token':token,'action':'add_body','model_id':model_id,'body_code':'SUG-1',
            'production_year_from':'2014','production_year_to':'2016',
        })
        conversion_data['csrf_token']=self.token_for_admin_post()
        self.assertEqual(
            self.client.post('/admin/araclar/oneri',data=conversion_data).status_code,
            302,
        )
        with flask_app.app_context():
            submission=get_db().execute(
                'SELECT status,resulting_configuration_id FROM vehicle_fitment_submissions WHERE id=?',
                (submission_id,),
            ).fetchone()
            self.assertEqual(submission['status'],'converted')
            config=get_db().execute(
                'SELECT * FROM vehicle_light_configurations WHERE id=?',
                (submission['resulting_configuration_id'],),
            ).fetchone()
            self.assertEqual(
                (config['verification_status'],config['verified_at'],config['approved_at'],config['approved_by']),
                ('unverified',None,None,None),
            )
            body_id=config['vehicle_body_id']
            self.assertEqual(get_db().execute(
                'SELECT COUNT(*) FROM vehicle_light_bulbs WHERE configuration_id=?',(config['id'],)
            ).fetchone()[0],2)
        public_url='/api/arac-aydinlatma/kasa/{}'.format(body_id)
        self.assertEqual(guest.get(public_url).get_json()['configurations'],[])
        review_page=self.client.get('/admin/araclar/oneri?status=converted')
        self.assertEqual(review_page.status_code,200)
        self.assertIn(b'Do\xc4\x9frulanmam\xc4\xb1\xc5\x9f katalog tasla\xc4\x9f\xc4\xb1n\xc4\xb1 incele',review_page.data)

        config_id=config['id']
        self.client.post('/admin/araclar/{}/aydinlatma'.format(body_id),data={
            'csrf_token':self.token_for_admin_post(),'action':'verify_configuration',
            'configuration_id':config_id,'verified_at':date.today().isoformat(),
        })
        self.client.post('/admin/araclar/{}/aydinlatma'.format(body_id),data={
            'csrf_token':self.token_for_admin_post(),'action':'approve_configuration',
            'configuration_id':config_id,
        })
        self.assertEqual(len(guest.get(public_url).get_json()['configurations']),1)

        rejected_data=dict(form_data)
        rejected_data.update({
            'brand_name':'Rejected Suggestion Make','model_name':'Rejected Model',
            'configuration_name':'Unverified variant',
            'source_url':'',
            'csrf_token':self.csrf(guest.get('/arac-aydinlatma')),
        })
        self.assertEqual(guest.post('/arac-aydinlatma',data=rejected_data).status_code,302)
        with flask_app.app_context():
            rejected_id=get_db().execute(
                'SELECT id FROM vehicle_fitment_submissions WHERE brand_name=?',
                ('Rejected Suggestion Make',),
            ).fetchone()['id']
        self.assertEqual(self.client.post('/admin/araclar/oneri',data={
            'csrf_token':self.token_for_admin_post(),'submission_id':rejected_id,
            'action':'reject','rejection_reason':'Kaynak doğrulanamadı.',
        }).status_code,302)
        with flask_app.app_context():
            rejected=get_db().execute(
                'SELECT status,rejection_reason,resulting_configuration_id '
                'FROM vehicle_fitment_submissions WHERE id=?',(rejected_id,),
            ).fetchone()
            self.assertEqual(tuple(rejected),('rejected','Kaynak doğrulanamadı.',None))

    def test_staff_routes_require_super_admin(self):
        db_token=self.token_for_admin_post()
        response=self.client.post('/admin/roles/create',data={
            'csrf_token':db_token,'role_name':'Sipariş Görüntüleyici',
            'role_key':'order_viewer','permissions':['dashboard','orders'],
        })
        self.assertEqual(response.status_code,302)
        response=self.client.post('/admin/staff/create',data={
            'csrf_token':self.token_for_admin_post(),'name':'Test Personel',
            'email':'staff@example.test','password':'StrongStaffPassword!2026',
            'admin_role':'order_viewer',
        })
        self.assertEqual(response.status_code,302)
        staff_client=flask_app.test_client()
        self.login(staff_client,'staff@example.test','StrongStaffPassword!2026')
        self.assertEqual(staff_client.get('/admin/siparisler').status_code,200)
        self.assertEqual(staff_client.get('/admin/urunler').status_code,403)
        self.assertEqual(staff_client.get('/admin/staff').status_code,403)
        self.assertEqual(staff_client.get('/admin/audit').status_code,403)
        change_role=self.client.post('/admin/staff/{}/rol'.format(self._staff_id('staff@example.test')),data={
            'csrf_token':self.token_for_admin_post(),'admin_role':'product_stock_staff',
        })
        self.assertEqual(change_role.status_code,302)
        self.assertEqual(staff_client.get('/admin/urunler').status_code,200)
        self.assertEqual(staff_client.get('/admin/siparisler').status_code,403)

    def _staff_id(self,email):
        with flask_app.app_context():
            return get_db().execute('SELECT id FROM users WHERE email=?',(email,)).fetchone()['id']

    def test_non_super_admin_cannot_grant_self_privileges(self):
        with flask_app.app_context():
            user_id=get_db().execute(
                "INSERT INTO users(name,email,password,role,admin_role) VALUES (?,?,?,'staff','order_staff')",
                ('Limited','limited@example.test',generate_password_hash('LimitedPassword!2026')),
            ).lastrowid
            get_db().commit()
        limited=flask_app.test_client()
        self.login(limited,'limited@example.test','LimitedPassword!2026')
        token=self.csrf(limited.get('/admin'))
        response=limited.post('/admin/roles/order_staff',data={
            'csrf_token':token,'role_name':'Süper Admin','permissions':['staff','audit'],
        })
        self.assertEqual(response.status_code,403)
        with flask_app.app_context():
            current=get_db().execute('SELECT admin_role FROM users WHERE id=?',(user_id,)).fetchone()
            self.assertEqual(current['admin_role'],'order_staff')

    def test_dealer_discount_is_bounded_and_audited(self):
        with flask_app.app_context():
            user_id=get_db().execute(
                "INSERT INTO users(name,email,password,role,dealer_status) VALUES (?,?,?,'dealer','pending')",
                ('Bayii','dealer@example.test',generate_password_hash('DealerPassword!2026')),
            ).lastrowid
            get_db().commit()
        token=self.token_for_admin_post()
        bad=self.client.post('/admin/bayi/{}/discount'.format(user_id),data={
            'csrf_token':token,'discount':'81',
        })
        self.assertEqual(bad.status_code,400)
        good=self.client.post('/admin/bayi/{}/discount'.format(user_id),data={
            'csrf_token':token,'discount':'18.5',
        })
        self.assertEqual(good.status_code,302)
        with flask_app.app_context():
            user=get_db().execute('SELECT dealer_discount FROM users WHERE id=?',(user_id,)).fetchone()
            audit=get_db().execute(
                "SELECT action FROM admin_audit_logs WHERE entity='user' AND entity_id=? ORDER BY id DESC LIMIT 1",
                (str(user_id),),
            ).fetchone()
            self.assertEqual(user['dealer_discount'],18.5)
            self.assertEqual(audit['action'],'dealer_discount')

    def test_product_copy_is_inactive_unique_and_preserves_gallery_and_fitment(self):
        image_name='source-image.png'
        with open(os.path.join(self.upload_dir,image_name),'wb') as image_file:
            image_file.write(png_image())
        with flask_app.app_context():
            db=get_db()
            category_id=db.execute('SELECT id FROM categories LIMIT 1').fetchone()['id']
            product_id=db.execute(
                'INSERT INTO products(name,code,stock_code,barcode,category_id,brand,description,specs,price,stock,image,active,dealer_discount,is_featured,is_new,warranty,min_stock) '
                'VALUES (?,?,?,?,?,?,?,?,?,?,?,1,20,1,1,?,2)',
                ('Original part','SKU-ORIGINAL','STOCK-ORIGINAL','EAN-ORIGINAL',category_id,'BMW','Description','Specs',100,8,image_name,'2 years'),
            ).lastrowid
            db.execute(
                'INSERT INTO product_images(product_id,image_path,sort_order,is_primary) VALUES (?,?,0,1)',
                (product_id,image_name),
            )
            db.execute(
                'INSERT INTO product_compatibility(product_id,vehicle_brand,vehicle_model,body_code,year_from,year_to) VALUES (?,?,?,?,?,?)',
                (product_id,'BMW','3 Serisi','F30',2012,2018),
            )
            db.commit()
        response=self.client.post('/admin/urun/{}/kopyala'.format(product_id),data={
            'csrf_token':self.token_for_admin_post(),
        })
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            duplicate=get_db().execute(
                'SELECT * FROM products WHERE name=?',('Original part (Kopya)',)
            ).fetchone()
            self.assertIsNotNone(duplicate)
            self.assertEqual((duplicate['active'],duplicate['stock'],duplicate['code'],duplicate['barcode']),(0,0,None,None))
            self.assertEqual((duplicate['brand'],duplicate['description'],duplicate['specs']),( 'BMW','Description','Specs'))
            image_row=get_db().execute(
                'SELECT image_path FROM product_images WHERE product_id=?',(duplicate['id'],)
            ).fetchone()
            all_images=[tuple(row) for row in get_db().execute('SELECT * FROM product_images')]
            self.assertIsNotNone(image_row,'Copied gallery missing: {}; source={}'.format(
                all_images,tuple(get_db().execute('SELECT image FROM products WHERE id=?',(product_id,)).fetchone()),
            ))
            new_image=image_row['image_path']
            compatibility=get_db().execute(
                'SELECT body_code,year_from,year_to FROM product_compatibility WHERE product_id=?',
                (duplicate['id'],),
            ).fetchone()
            self.assertNotEqual(new_image,image_name)
            self.assertTrue(os.path.isfile(os.path.join(self.upload_dir,new_image)))
            self.assertEqual(tuple(compatibility),('F30',2012,2018))
            audit=get_db().execute(
                "SELECT action FROM admin_audit_logs WHERE entity_id=? AND action='product_duplicated'",
                (str(duplicate['id']),),
            ).fetchone()
            self.assertIsNotNone(audit)

    def test_order_status_update_is_recorded_in_immutable_audit(self):
        with flask_app.app_context():
            order_id=get_db().execute(
                "INSERT INTO orders(order_no,name,phone,subtotal,total,status,payment_status,stock_state) "
                "VALUES ('BFS-ADMIN-TEST','Admin test','05550000000',100,100,'Ödeme Bekleniyor','pending','legacy')"
            ).lastrowid
            get_db().commit()
        response=self.client.post('/admin/siparis/{}/durum'.format(order_id),data={
            'csrf_token':self.token_for_admin_post(),
            'status':'Ödeme Kontrol Ediliyor','note':'Dekont kontrolü',
        })
        self.assertEqual(response.status_code,302)
        with flask_app.app_context():
            order=get_db().execute('SELECT status,payment_status FROM orders WHERE id=?',(order_id,)).fetchone()
            log=get_db().execute(
                "SELECT old_value,new_value FROM admin_audit_logs WHERE action='order_status_changed' AND entity_id=?",
                (str(order_id),),
            ).fetchone()
            self.assertEqual((order['status'],order['payment_status']),('Ödeme Kontrol Ediliyor','checking'))
            self.assertIn('Ödeme Bekleniyor',log['old_value'])
            self.assertIn('Dekont kontrolü',log['new_value'])

    def test_admin_can_only_write_allowlisted_safe_site_settings(self):
        token=self.token_for_admin_post()
        rejected=self.client.post('/admin/ayarlar',data={
            'csrf_token':token,'map_url':'javascript:alert(1)',
        })
        self.assertEqual(rejected.status_code,400)
        saved=self.client.post('/admin/ayarlar',data={
            'csrf_token':self.token_for_admin_post(),
            'business_name':'BFS Test','map_url':'https://maps.example.test/place',
            'unapproved_setting':'must-not-be-saved',
        })
        self.assertEqual(saved.status_code,302)
        with flask_app.app_context():
            settings={r['key']:r['value'] for r in get_db().execute('SELECT * FROM settings')}
            self.assertEqual(settings['business_name'],'BFS Test')
            self.assertNotIn('unapproved_setting',settings)
            log=get_db().execute(
                "SELECT action FROM admin_audit_logs WHERE action='site_settings_updated'"
            ).fetchone()
            self.assertIsNotNone(log)

    def test_audit_records_cannot_be_updated_or_deleted(self):
        with flask_app.app_context():
            get_db().execute(
                "INSERT INTO admin_audit_logs(actor_name,action,entity) VALUES ('admin','test','test')"
            )
            get_db().commit()
            with self.assertRaises(sqlite3.IntegrityError):
                get_db().execute("UPDATE admin_audit_logs SET action='changed' WHERE action='test'")
            with self.assertRaises(sqlite3.IntegrityError):
                get_db().execute("DELETE FROM admin_audit_logs WHERE action='test'")
            get_db().rollback()

    def create_repair(self,client,with_photo=False):
        page=client.get('/tamir-talebi')
        data={
            'csrf_token':self.csrf(page),'name':'Müşteri Test','phone':'05550000000',
            'brand':'BMW','model':'3 Serisi','model_year':'2015',
            'repair_type':'Far','issue':'Far içinde buğu var','preference':'WhatsApp',
        }
        if with_photo:
            data['photo']=(__import__('io').BytesIO(png_image()),'headlamp.png')
        response=client.post('/tamir-talebi',data=data,content_type='multipart/form-data')
        self.assertEqual(response.status_code,302)
        return response.headers['Location']

    def test_repair_tracking_token_is_unpredictable_and_limits_exposed_data(self):
        public=flask_app.test_client()
        tracking_path=self.create_repair(public)
        self.assertRegex(tracking_path,r'^/tamir-takip/[A-Za-z0-9_-]{40,}$')
        response=public.get(tracking_path)
        self.assertEqual(response.status_code,200)
        self.assertIn(b'TMR-',response.data)
        self.assertNotIn(b'05550000000',response.data)
        self.assertEqual(public.get('/tamir-takip/not-a-valid-token').status_code,404)

    def test_repair_photo_is_private_and_available_to_authorized_admin(self):
        public=flask_app.test_client()
        self.create_repair(public,with_photo=True)
        with flask_app.app_context():
            photo=get_db().execute('SELECT photo FROM repairs ORDER BY id DESC LIMIT 1').fetchone()['photo']
        path='/static/uploads/'+photo
        self.assertEqual(public.get(path).status_code,403)
        response=self.client.get(path)
        self.assertEqual(response.status_code,200)
        response.close()

    def test_repair_status_change_creates_history_and_audit(self):
        public=flask_app.test_client()
        tracking_path=self.create_repair(public)
        with flask_app.app_context():
            repair_id=get_db().execute('SELECT id FROM repairs ORDER BY id DESC LIMIT 1').fetchone()['id']
        response=self.client.post('/admin/talep/{}/durum'.format(repair_id),data={
            'csrf_token':self.token_for_admin_post(),
            'status':'İnceleniyor','note':'Atölyede kontrol edildi',
        })
        self.assertEqual(response.status_code,302)
        status=public.get(tracking_path)
        self.assertIn('İnceleniyor'.encode(),status.data)
        with flask_app.app_context():
            history=get_db().execute(
                'SELECT from_status,to_status,note FROM repair_status_history WHERE repair_id=? ORDER BY id DESC LIMIT 1',
                (repair_id,),
            ).fetchone()
            audit=get_db().execute(
                "SELECT action FROM admin_audit_logs WHERE entity='repair' AND entity_id=? ORDER BY id DESC LIMIT 1",
                (str(repair_id),),
            ).fetchone()
            self.assertEqual(history['to_status'],'İnceleniyor')
            self.assertEqual(history['note'],'Atölyede kontrol edildi')
            self.assertEqual(audit['action'],'repair_status_changed')

    def test_repair_status_rejects_unknown_value(self):
        public=flask_app.test_client()
        self.create_repair(public)
        with flask_app.app_context():
            repair_id=get_db().execute('SELECT id FROM repairs ORDER BY id DESC LIMIT 1').fetchone()['id']
        response=self.client.post('/admin/talep/{}/durum'.format(repair_id),data={
            'csrf_token':self.token_for_admin_post(),'status':'Arka Kapı','note':'',
        })
        self.assertEqual(response.status_code,400)

    def test_admin_repair_cancellation_requires_reason_and_cannot_be_reopened(self):
        self.create_repair(flask_app.test_client())
        with flask_app.app_context():
            repair_id=get_db().execute('SELECT id FROM repairs ORDER BY id DESC LIMIT 1').fetchone()['id']
        self.client.post('/admin/talep/{}/durum'.format(repair_id),data={
            'csrf_token':self.token_for_admin_post(),'status':'İptal Edildi',
        })
        with flask_app.app_context():
            self.assertEqual(get_db().execute(
                'SELECT status FROM repairs WHERE id=?',(repair_id,),
            ).fetchone()[0],'Yeni Talep')
        response=self.client.post('/admin/talep/{}/durum'.format(repair_id),data={
            'csrf_token':self.token_for_admin_post(),'status':'İptal Edildi',
            'cancellation_reason':'Parça temin edilemedi.',
        })
        self.assertEqual(response.status_code,302)
        self.client.post('/admin/talep/{}/durum'.format(repair_id),data={
            'csrf_token':self.token_for_admin_post(),'status':'İnceleniyor',
            'note':'Tekrar açmayı dene',
        })
        with flask_app.app_context():
            repair=get_db().execute(
                'SELECT status,cancel_reason FROM repairs WHERE id=?',(repair_id,),
            ).fetchone()
            self.assertEqual(tuple(repair),('İptal Edildi','Parça temin edilemedi.'))

    def test_customer_repair_notifications_cancel_lock_and_oldest_first_history(self):
        with flask_app.app_context():
            db=get_db()
            db.execute(
                'INSERT INTO users(name,email,password,role) VALUES (?,?,?,?)',
                ('Repair customer','repair-customer@example.test',
                 generate_password_hash('RepairCustomerPassword!2026'),'customer'),
            )
            db.commit()
            customer_id=db.execute(
                'SELECT id FROM users WHERE email=?',('repair-customer@example.test',),
            ).fetchone()['id']
        customer=flask_app.test_client()
        self.login(customer,'repair-customer@example.test','RepairCustomerPassword!2026')
        self.create_repair(customer)
        with flask_app.app_context():
            db=get_db()
            repair=db.execute(
                'SELECT id,ticket_no FROM repairs ORDER BY id DESC LIMIT 1',
            ).fetchone()
            repair_id=repair['id']

        for status in ('İnceleniyor','Fiyat Verildi'):
            self.client.post('/admin/talep/{}/durum'.format(repair_id),data={
                'csrf_token':self.token_for_admin_post(),'status':status,
                'note':'Durum güncellendi',
            })

        notifications=customer.get('/bildirimler')
        self.assertEqual(notifications.status_code,200)
        with flask_app.app_context():
            db=get_db()
            events=[row['event_type'] for row in db.execute(
                'SELECT event_type FROM notifications WHERE user_id=? ORDER BY id',
                (customer_id,),
            )]
            self.assertEqual(
                events,['repair_created','repair_status_changed','repair_status_changed'],
            )
            notification_id=db.execute(
                "SELECT id FROM notifications WHERE user_id=? AND event_type='repair_created'",
                (customer_id,),
            ).fetchone()['id']
        opened=customer.post('/bildirimler/{}'.format(notification_id),data={
            'csrf_token':self.csrf(notifications),'action':'open',
        })
        self.assertEqual(opened.status_code,302)
        self.assertEqual(opened.location,'/hesabim/tamir/{}'.format(repair_id))
        self.assertEqual(customer.get(opened.location).status_code,200)

        detail=customer.get(opened.location)
        cancelled=customer.post('/hesabim/tamir/{}/iptal'.format(repair_id),data={
            'csrf_token':self.csrf(detail),'cancellation_reason':'Aracı başka yerde yaptıracağım.',
        })
        self.assertEqual(cancelled.status_code,302)
        with flask_app.app_context():
            db=get_db()
            repair_row=db.execute(
                'SELECT status,cancel_reason FROM repairs WHERE id=?',(repair_id,),
            ).fetchone()
            self.assertEqual(
                tuple(repair_row),('İptal Edildi','Aracı başka yerde yaptıracağım.'),
            )
            history=[row['to_status'] for row in db.execute(
                'SELECT to_status FROM repair_status_history WHERE repair_id=? ORDER BY id',
                (repair_id,),
            )]
            self.assertEqual(history,['Yeni Talep','İnceleniyor','Fiyat Verildi','İptal Edildi'])
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE repairs SET status='İşlemde' WHERE id=?",(repair_id,))
            db.rollback()
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id=? AND event_type='repair_cancelled'",
                (customer_id,),
            ).fetchone()[0],1)

        admin_detail=self.client.get('/admin/talep/{}'.format(repair_id))
        history_markup=admin_detail.data.decode().split('<ol class="repair-history">',1)[1].split('</ol>',1)[0]
        self.assertLess(history_markup.index('Yeni Talep'),history_markup.index('İnceleniyor'))
        self.assertLess(history_markup.index('İnceleniyor'),history_markup.index('Fiyat Verildi'))
        rejected=self.client.post('/admin/talep/{}/durum'.format(repair_id),data={
            'csrf_token':self.token_for_admin_post(),'status':'İşlemde','note':'Tekrar aç',
        })
        self.assertEqual(rejected.status_code,302)
        with flask_app.app_context():
            self.assertEqual(get_db().execute(
                'SELECT status FROM repairs WHERE id=?',(repair_id,),
            ).fetchone()[0],'İptal Edildi')
            with self.assertRaises(sqlite3.IntegrityError):
                get_db().execute('DELETE FROM repair_status_history WHERE repair_id=?',(repair_id,))
            get_db().rollback()

        unread=customer.get('/bildirimler')
        all_read=customer.post('/bildirimler/tumunu-oku',data={
            'csrf_token':self.csrf(unread),
        })
        self.assertEqual(all_read.status_code,302)
        with flask_app.app_context():
            self.assertEqual(get_db().execute(
                'SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL',
                (customer_id,),
            ).fetchone()[0],0)


if __name__=='__main__':
    unittest.main()
