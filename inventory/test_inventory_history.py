from datetime import datetime
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from .models import Department, Supplier, Product, InventoryHistory


class InventoryHistoryTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_superuser('history-owner', 'owner@example.invalid', 'test-only')
        self.cashier = User.objects.create_user('history-cashier', password='test-only')
        supplier = Supplier.objects.create(name='Test supplier')
        department = Department.objects.create(department_name='Test drinks')
        def product(code, name):
            return Product.objects.create(barcode=code, name=name, qty=10, sales_price=Decimal('1000'), cost_price=Decimal('500'), supplier=supplier, department=department)
        self.cola = product('0123456789012', 'Coca Cola')
        self.water = product('ABC 123', 'Drinking Water')
        self.url = reverse('inventory_history')
        self.client.force_login(self.owner)
        self.a = self.add(self.cola, self.owner, 3, 1)
        self.b = self.add(self.water, self.cashier, 4, 2)

    def add(self, product, user, qty, day):
        row = InventoryHistory.objects.create(product=product, added_by=user, previous_qty=0, added_qty=qty, total_qty=qty)
        InventoryHistory.objects.filter(pk=row.pk).update(timestamp=timezone.make_aware(datetime(2026, 11, day, 12)))
        return row

    def test_search_name_and_barcode(self):
        for q in ('coca cola', '0123456789012', '123456789012'):
            response = self.client.get(self.url, {'q': q})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(list(response.context['history']), [self.a])
        response = self.client.get(self.url, {'q': 'ABC123'})
        self.assertEqual(list(response.context['history']), [self.b])

    def test_dates_employee_and_totals(self):
        response = self.client.get(self.url, {'start':'2026-11-02', 'end':'2026-11-02', 'employee':self.cashier.pk})
        self.assertEqual(list(response.context['history']), [self.b])
        self.assertEqual(response.context['total_units'], 4)
        response = self.client.get(self.url, {'start':'2026-11-03', 'end':'2026-11-01'})
        self.assertTrue(response.context['errors'])
        self.assertEqual(response.context['history'].paginator.count, 0)

    def test_pagination_preserves_filters(self):
        for _ in range(30): self.add(self.cola, self.owner, 1, 1)
        response = self.client.get(self.url, {'q':'Coca Cola', 'page':2})
        self.assertEqual(len(response.context['history']), 6)
        self.assertEqual(response.context['total_units'], 33)
        self.assertIn('q=Coca+Cola', response.context['query_string'])
        self.assertNotIn('page=', response.context['query_string'])

    def test_product_scope_and_permissions(self):
        response = self.client.get(reverse('inventory_history_product', args=[self.cola.pk]))
        self.assertEqual(list(response.context['history']), [self.a])
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(self.url).status_code, 403)
