from decimal import Decimal
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from inventory.admin import ProductAdmin
from inventory.models import Product, Supplier, Department, InventoryHistory
from inventory.stock_tools import events_for


class AdminQuantityUpdateTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('qty_owner', 'owner@example.invalid', 'test-password')
        self.request = RequestFactory().post('/admin/inventory/product/')
        self.request.user = self.user
        self.product = Product.objects.create(
            name='Cola', barcode='1234567890123', qty=100,
            supplier=Supplier.objects.create(name='Supplier'),
            department=Department.objects.create(department_name='Drinks'),
            sales_price=Decimal('1000'), cost_price=Decimal('500'),
        )
        self.model_admin = ProductAdmin(Product, admin.site)

    def edit_list(self, qty, price='1000'):
        form_type = self.model_admin.get_changelist_form(self.request, fields=self.model_admin.list_editable)
        self.product.refresh_from_db()
        form = form_type({'qty': qty, 'sales_price': price, 'low_stock_threshold': 5, 'is_vat_applicable': True}, instance=self.product)
        self.assertTrue(form.is_valid(), form.errors)
        obj = form.save(commit=False)
        self.model_admin.save_model(self.request, obj, form, True)
        self.product.refresh_from_db()

    def test_both_admin_forms_allow_quantity(self):
        self.assertIn('qty', self.model_admin.list_editable)
        self.assertNotIn('qty', self.model_admin.get_readonly_fields(self.request, self.product))
        self.assertIn('qty', self.model_admin.get_form(self.request, self.product).base_fields)

    def test_list_edit_increase_decrease_and_zero_are_audited(self):
        for expected in (120, 90, 0):
            self.edit_list(expected)
            self.assertEqual(self.product.qty, expected)
        records = InventoryHistory.objects.filter(product=self.product).order_by('pk')
        self.assertEqual(list(records.values_list('previous_qty','added_qty','total_qty')), [(100,20,120),(120,-30,90),(90,-90,0)])
        self.assertEqual(set(records.values_list('added_by_id', flat=True)), {self.user.pk})
        self.assertTrue(all(r.total_cost == 0 for r in records))
        events, opening, closing, estimated = events_for(self.product)
        self.assertEqual([e['kind'] for e in events], ['Inventory correction'] * 3)
        self.assertEqual((opening, closing), (100, 0))

    def test_price_only_edit_does_not_log_quantity(self):
        self.edit_list(100, '1100')
        self.assertEqual(self.product.sales_price, Decimal('1100'))
        self.assertEqual(self.product.qty, 100)
        self.assertFalse(InventoryHistory.objects.filter(product=self.product).exists())

    def test_negative_quantity_is_invalid(self):
        form_type = self.model_admin.get_changelist_form(self.request, fields=self.model_admin.list_editable)
        form = form_type({'qty': -1, 'sales_price': '1000', 'low_stock_threshold': 5, 'is_vat_applicable': True}, instance=self.product)
        self.assertFalse(form.is_valid())
        self.assertIn('qty', form.errors)
