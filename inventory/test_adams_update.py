from decimal import Decimal
from django.test import TestCase, RequestFactory
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from django.core.exceptions import ValidationError
from inventory.models import Product, Department, Supplier, InventoryHistory
from inventory.barcodes import resolve
from inventory.stock_audit_models import StockCountSession, StockCountLine
from inventory.stock_tools import events_for
from transaction.models import transaction, productTransaction
from cart.models import Cart

class AdamsUpdateTests(TestCase):
    def setUp(self):
        self.admin=get_user_model().objects.create_superuser(username='owner',password='test-only-password',email='owner@example.invalid')
        self.cashier=get_user_model().objects.create_user(username='cashier',password='test-only-password')
        self.supplier=Supplier.objects.create(name='Supplier')
        self.department=Department.objects.create(department_name='Drinks')
        self.p=self.product('0123456789012','Cola',161)
    def product(self,barcode,name,qty):
        return Product.objects.create(barcode=barcode,name=name,qty=qty,supplier=self.supplier,department=self.department,sales_price=Decimal('1000'),cost_price=Decimal('500'),is_vat_applicable=False)
    def test_barcode_exact_whitespace_upc_and_conflict(self):
        self.assertEqual(resolve('123456789012').pk,self.p.pk)
        self.assertEqual(resolve('\u200b0123456789012\r').pk,self.p.pk)
        self.assertIsNone(resolve('000123456789012'))
        a=self.product('ABC 123','Old',4); self.product('abc123','New',5)
        self.assertIsNone(resolve('Abc123'))
        self.assertEqual(resolve('ABC 123').pk,a.pk)
    def test_fallback_not_limited_to_first_200(self):
        Product.objects.bulk_create([Product(barcode=f'X{i:04}',name=f'Item {i}',qty=1,supplier=self.supplier,department=self.department,sales_price=1,cost_price=1) for i in range(510)])
        p=self.product('ZZ\u200bZZ','Last',4)
        self.assertEqual(resolve('ZZZZ').pk,p.pk)
    def test_cart_repeated_scan_and_quantity(self):
        req=RequestFactory().get('/'); from django.contrib.sessions.backends.db import SessionStore
        req.session=SessionStore(); cart=Cart(req)
        for _ in range(50): self.assertEqual(cart.add(self.p,1)['status'],'ok')
        self.assertEqual(cart.to_dict()[self.p.barcode]['quantity'],50)
        self.assertEqual(cart.set_quantity(self.p.barcode,1)['status'],'ok')
        self.assertEqual(cart.set_quantity(self.p.barcode,162)['status'],'error')
        self.p.refresh_from_db(); self.assertEqual(self.p.qty,161)
    def test_manager_only_and_zero_list(self):
        z=self.product('000111','Zero product',0)
        self.client.force_login(self.cashier)
        for route in ('zero_stock','stock_movement','stock_control'):
            self.assertEqual(self.client.get(reverse(route)).status_code,403)
        self.client.force_login(self.admin)
        response=self.client.get(reverse('zero_stock'),{'q':z.barcode}); self.assertContains(response,'Zero product')
        z.qty=1; z.save(update_fields=['qty']); self.assertNotContains(self.client.get(reverse('zero_stock'),{'q':z.barcode}),'Zero product')
    def test_stock_count_persists_requires_recount_and_approval(self):
        self.client.force_login(self.admin); url=reverse('stock_control')
        self.client.post(url,{'action':'start','title':'November'})
        session=StockCountSession.objects.get(); line=StockCountLine.objects.get(session=session,product=self.p)
        self.client.post(url,{'action':'count','session':session.pk,'line':line.pk,'seen_qty':161,'actual':158})
        line.refresh_from_db(); self.assertEqual(line.difference,-3); self.p.refresh_from_db(); self.assertEqual(self.p.qty,161)
        self.p.qty=160; self.p.save(update_fields=['qty'])
        self.client.post(url,{'action':'approve','session':session.pk,'line':line.pk,'reason':'Shortage'})
        line.refresh_from_db(); self.assertIsNone(line.reviewed_at)
        self.client.post(url,{'action':'count','session':session.pk,'line':line.pk,'seen_qty':160,'actual':157})
        self.client.post(url,{'action':'approve','session':session.pk,'line':line.pk,'reason':'Recount confirmed'})
        self.p.refresh_from_db(); line.refresh_from_db(); self.assertEqual(self.p.qty,157); self.assertEqual(line.events.count(),2); self.assertIsNotNone(line.reviewed_at)
        self.client.post(url,{'action':'approve','session':session.pk,'line':line.pk,'reason':'Duplicate'})
        self.p.refresh_from_db(); self.assertEqual(self.p.qty,157)
    def test_movement_anchor(self):
        InventoryHistory.objects.create(product=self.p,added_by=self.admin,previous_qty=100,added_qty=61,total_qty=161)
        events,opening,balance,estimated=events_for(self.p)
        self.assertEqual((opening,balance,estimated),(100,161,False))
        self.client.force_login(self.admin);self.assertContains(self.client.get(reverse('stock_movement'),{'p':self.p.pk}),'Cola')
    def sale(self,txid,lines):
        return transaction.objects.create(transaction_id=txid,transaction_dt=timezone.now(),user=self.cashier,payment_type='CASH',receipt='test',products=str([{'barcode':p.barcode,'name':p.name,'price':'1000','quantity':qty,'tax_value':'0'} for p,qty in lines]))
    def test_checkout_deducts_once_and_rejects_overstock(self):
        tx=self.sale('test-1',[(self.p,1)]); self.p.refresh_from_db(); self.assertEqual(self.p.qty,160)
        line=productTransaction.objects.get(transaction=tx);line.save();self.p.refresh_from_db();self.assertEqual(self.p.qty,160)
        with self.assertRaises(ValidationError): self.sale('test-2',[(self.p,161)])
        self.assertFalse(transaction.objects.filter(transaction_id='test-2').exists());self.p.refresh_from_db();self.assertEqual(self.p.qty,160)
    def test_checkout_multi_item_atomic(self):
        second=self.product('222','Zero',0)
        with self.assertRaises(ValidationError): self.sale('test-3',[(self.p,1),(second,1)])
        self.p.refresh_from_db();self.assertEqual(self.p.qty,161);self.assertFalse(transaction.objects.filter(transaction_id='test-3').exists())
