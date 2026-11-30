from datetime import date

from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, render
from django.http import Http404
from django.urls import reverse

from .barcodes import resolve
from .models import InventoryHistory, Product
from .stock_tools import require_manager


def inventory_history(request, product_id=None):
    """Read-only, manager-only stock receipt history, with server-side filters."""
    require_manager(request)
    q = request.GET.get('q', '').strip()[:125]
    start = request.GET.get('start', '').strip()
    end = request.GET.get('end', '').strip()
    employee = request.GET.get('employee', '').strip()
    product = None
    product_id = product_id or request.GET.get('p')
    if product_id:
        if not str(product_id).isdigit():
            raise Http404('Invalid product.')
        product = get_object_or_404(Product, pk=product_id)

    qs = InventoryHistory.objects.exclude(reference='Admin quantity correction').select_related('product', 'added_by').order_by('-timestamp', '-pk')
    if product:
        qs = qs.filter(product=product)
    if q:
        match = resolve(q)
        condition = Q(product__name__icontains=q) | Q(product__barcode__icontains=q)
        if match:
            condition |= Q(product_id=match.pk)
        qs = qs.filter(condition)
    errors = []
    try:
        start_date = date.fromisoformat(start) if start else None
        end_date = date.fromisoformat(end) if end else None
        if start_date and end_date and start_date > end_date:
            errors.append('From date must be on or before To date.')
        if start_date:
            qs = qs.filter(timestamp__date__gte=start_date)
        if end_date:
            qs = qs.filter(timestamp__date__lte=end_date)
    except ValueError:
        errors.append('Enter valid dates in YYYY-MM-DD format.')
    if employee:
        if employee == 'unknown':
            qs = qs.filter(added_by__isnull=True)
        elif employee.isdigit():
            qs = qs.filter(added_by_id=employee)
        else:
            errors.append('Select a valid employee.')
    if errors:
        qs = qs.none()
    totals = qs.aggregate(units=Sum('added_qty'))
    history = Paginator(qs, 25).get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)
    if product:
        params['p'] = str(product.pk)
    employees = (InventoryHistory.objects.exclude(added_by=None)
                 .order_by('added_by__username', 'added_by_id')
                 .values_list('added_by_id', 'added_by__username').distinct())
    return render(request, 'inventory_history.html', {
        'product': product, 'history': history, 'q': q, 'start': start, 'end': end,
        'employee': employee, 'employees': employees, 'errors': errors,
        'query_string': params.urlencode(), 'total_units': totals['units'] or 0,
        'history_url': reverse('inventory_history'),
    })
