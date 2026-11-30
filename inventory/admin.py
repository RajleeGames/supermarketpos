# inventory/admin.py
from django.contrib import admin
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.html import format_html

from import_export.admin import ImportExportModelAdmin
from import_export import resources

from .models import Product, Department, Tax, Supplier, InventoryHistory
from django.db import transaction as db_transaction


# ------------------------------
# ImportExport Resource for Product
# ------------------------------
class ProductResource(resources.ModelResource):
    class Meta:
        model = Product
        fields = (
            "id",
            "barcode",
            "name",
            "sales_price",
            "qty",
            "cost_price",
            "department",
            "department__department_name",
            "department__department_desc",
            "department__department_slug",
            "tax_category",
            "tax_category__tax_category",
            "tax_category__tax_desc",
            "tax_category__tax_percentage",
            "supplier",
            "supplier__name",
            "supplier__phone",
            "supplier__email",
            "supplier__address",
            "is_vat_applicable",
            "low_stock_threshold",
            "product_desc",
        )
        export_order = fields  # keep exported field order consistent


# ------------------------------
# Product Admin
# ------------------------------
@admin.register(Product)
class ProductAdmin(ImportExportModelAdmin):
    resource_class = ProductResource

    list_display = (
        "barcode",
        "name",
        "supplier",
        "sales_price",
        "qty",
        "low_stock_threshold",
        "low_stock_indicator",
        "department",
        "tax_category",
        "is_vat_applicable",
    )

    list_editable = (
        "sales_price",
        "qty",
        "low_stock_threshold",
        "is_vat_applicable",
    )

    list_filter = ("department", "tax_category", "supplier", "is_vat_applicable")
    search_fields = ("name", "barcode")
    ordering = ("-qty", "name")

    readonly_fields = ()

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == 'qty':
            kwargs['min_value'] = 0
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def has_import_permission(self, request):
        # Legacy bulk import bypasses quantity history; use controlled inventory additions.
        return False

    @db_transaction.atomic
    def save_model(self, request, obj, form, change):
        if change:
            fields = [f.name for f in obj._meta.concrete_fields if not f.primary_key and f.name != 'qty' and f.name in form.changed_data]
            if 'qty' in form.changed_data:
                from django.core.exceptions import ValidationError
                current = Product.objects.select_for_update().get(pk=obj.pk)
                previous = current.qty
                target = int(form.cleaned_data['qty'])
                if target < 0:
                    raise ValidationError('Stock cannot be negative.')
                if target != previous:
                    if Product.objects.filter(pk=obj.pk, qty=previous).update(qty=target) != 1:
                        raise ValidationError('Stock changed during editing. Refresh and try again.')
                    # A direct correction is not a new purchase. Store the signed
                    # delta and both balances, but do not inflate purchase costs.
                    InventoryHistory.objects.create(
                        product=obj, added_by=request.user, previous_qty=previous,
                        added_qty=target - previous, total_qty=target,
                        unit_cost=0, total_cost=0,
                        reference='Admin quantity correction',
                    )
                obj.qty = target
            if fields:
                obj.save(update_fields=fields)
        else:
            super().save_model(request, obj, form, change)
            if obj.qty:
                InventoryHistory.objects.create(product=obj, added_by=request.user, previous_qty=0, added_qty=obj.qty, total_qty=obj.qty, unit_cost=obj.cost_price, total_cost=obj.cost_price*obj.qty, reference='Initial stock on product creation')


    def low_stock_indicator(self, obj):
        """
        Display a clear visual indicator if product is low on stock.
        Shows: red warning with count left when low, otherwise green OK with count.
        Clicking the value goes to the product change page in admin.
        """
        try:
            change_url = reverse("admin:inventory_product_change", args=[obj.id])
            if obj.is_low_stock():
                return format_html(
                    '<a href="{}" style="color:#b02a37;font-weight:700">⚠ LOW ({} left)</a>',
                    change_url,
                    obj.stock_left,
                )
            else:
                return format_html(
                    '<a href="{}" style="color:#198754;">✓ OK ({} left)</a>',
                    change_url,
                    obj.stock_left,
                )
        except Exception:
            # fallback simple text
            if obj.is_low_stock():
                return format_html('<span style="color:#b02a37;font-weight:700">⚠ LOW</span>')
            return format_html('<span style="color:#198754">✓ OK</span>')

    low_stock_indicator.short_description = "Stock Status"
    low_stock_indicator.admin_order_field = "qty"


# ------------------------------
# Department Admin
# ------------------------------
@admin.register(Department)
class DepartmentAdmin(ImportExportModelAdmin):
    list_display = ("department_name", "department_desc", "products_in_department")

    def products_in_department(self, obj):
        count = Product.objects.filter(department=obj).count()
        url = (
            reverse("admin:inventory_product_changelist")
            + "?"
            + urlencode({"department__id": f"{obj.id}"})
        )
        return format_html(
            '<a href="{}" style="color:green;padding-left:20px">{} Products</a>', url, count
        )

    products_in_department.short_description = "Products"


# ------------------------------
# Tax Admin
# ------------------------------
@admin.register(Tax)
class TaxAdmin(ImportExportModelAdmin):
    list_display = ("tax_category", "tax_percentage", "tax_desc")
    search_fields = ("tax_category",)


# ------------------------------
# Supplier Admin
# ------------------------------
@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "email", "address")
    search_fields = ("name", "email", "phone")
