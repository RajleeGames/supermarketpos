import csv
from datetime import date
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction as atomic_db, DatabaseError
from django.db.models import Q, Sum, Max, Count, F
from django.http import HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from .models import Product, Department, Supplier, InventoryHistory, StockAdjustment
from .stock_audit_models import StockCountSession, StockCountLine, StockCountEvent
from .barcodes import resolve, clean
from transaction.models import productTransaction


def manager(user):
    return user.is_superuser or (user.is_staff and user.has_perm('inventory.change_product'))


def require_manager(request):
    if not manager(request.user):
        raise PermissionDenied


def search_products(q):
    qs = Product.objects.all()
    if not q:
        return qs
    match = resolve(q)
    filt = Q(name__icontains=q) | Q(barcode__icontains=q)
    if match:
        filt |= Q(pk=match.pk)
    return qs.filter(filt)


def date_arg(raw):
    try:
        return date.fromisoformat(raw or '')
    except ValueError:
        return None


def page_context(request, qs):
    page = Paginator(qs, 40).get_page(request.GET.get('page'))
    params = request.GET.copy(); params.pop('page', None)
    return {'page':page, 'query_string':params.urlencode()}


def csv_response(name, header, rows):
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{name}.csv"'
    response.write('\ufeff')
    writer = csv.writer(response)
    def cell(v):
        return "'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v
    writer.writerow(header)
    for row in rows:
        writer.writerow([cell(v) for v in row])
    return response


@login_required(login_url='/user/login/')
def zero_stock(request):
    require_manager(request)
    q=request.GET.get('q','').strip(); status=request.GET.get('status','zero')
    qs=search_products(q).filter(qty__lt=0) if status=='negative' else search_products(q).filter(qty=0)
    dept=request.GET.get('department',''); supplier=request.GET.get('supplier','')
    if dept.isdigit(): qs=qs.filter(department_id=dept)
    if supplier.isdigit(): qs=qs.filter(supplier_id=supplier)
    qs=qs.select_related('department','supplier').order_by('name','pk')
    if request.GET.get('export')=='csv':
        return csv_response('restocking-list',['Barcode','Product','Department','Supplier','Stock','Cost','Selling price'], ((p.barcode,p.name,p.department,p.supplier,p.qty,p.cost_price,p.sales_price) for p in qs))
    ctx=page_context(request,qs)
    for p in ctx['page']:
        p.last_sale=productTransaction.objects.filter(barcode=p.barcode,qty__gt=0).aggregate(d=Max('transaction_date_time'))['d']
        p.last_add=InventoryHistory.objects.filter(product=p).exclude(reference='Admin quantity correction').aggregate(d=Max('timestamp'))['d']
    return render(request,'inventory/zero_stock.html',dict(ctx,q=q,status=status,department=dept,supplier=supplier,departments=Department.objects.all(),suppliers=Supplier.objects.all(),zero_total=Product.objects.filter(qty=0).count(),negative_total=Product.objects.filter(qty__lt=0).count()))


def events_for(p):
    events=[]
    for a in InventoryHistory.objects.filter(product=p).select_related('added_by'):
        events.append(dict(time=a.timestamp,kind='Inventory correction' if a.reference=='Admin quantity correction' or a.added_qty<0 else 'Stock added',delta=a.added_qty,who=a.added_by,ref=a.reference or '',anchor=a.previous_qty,recorded=a.total_qty,price='' if a.reference=='Admin quantity correction' else a.unit_cost))
    # Use exact stored historical barcode only; cleaned aliases only if unambiguous.
    codes=[p.barcode]; normalized=clean(p.barcode)
    if normalized!=p.barcode and getattr(resolve(normalized),'pk',None)==p.pk: codes.append(normalized)
    for s in productTransaction.objects.filter(barcode__in=codes).select_related('transaction__user'):
        qty=int(s.qty or 0)
        events.append(dict(time=s.transaction_date_time,kind='Sale' if qty>=0 else 'Return',delta=-qty,who=s.transaction.user,ref=s.transaction_id_num,price=s.sales_price))
    for a in StockAdjustment.objects.filter(product=p).select_related('created_by'):
        events.append(dict(time=a.created_at,kind=a.get_adjustment_type_display(),delta=-a.quantity,who=a.created_by,ref=a.note or ''))
    for c in StockCountLine.objects.filter(product=p,reviewed_at__isnull=False).select_related('reviewed_by','session'):
        events.append(dict(time=c.reviewed_at,kind='Count correction',delta=c.after-c.before,who=c.reviewed_by,ref=c.reason,anchor=c.before,recorded=c.after))
    events.sort(key=lambda e:e['time'])
    # Anchor on first recorded stock-before value; otherwise estimate from live stock.
    anchor_index=next((i for i,e in enumerate(events) if 'anchor' in e),None)
    opening=p.qty-sum(e['delta'] for e in events) if anchor_index is None else events[anchor_index]['anchor']-sum(e['delta'] for e in events[:anchor_index])
    balance=opening
    for e in events:
        e['gap']=e.get('anchor',balance)-balance
        balance+=e['delta']; e['balance']=balance
        e['in_qty']=max(0,e['delta']); e['out_qty']=max(0,-e['delta'])
    return events,opening,balance,anchor_index is None


@login_required(login_url='/user/login/')
def stock_movement(request):
    require_manager(request)
    q=request.GET.get('q','').strip(); start=date_arg(request.GET.get('start')); end=date_arg(request.GET.get('end'))
    p=None; pid=request.GET.get('p','')
    if pid.isdigit(): p=get_object_or_404(Product,pk=pid)
    elif q: p=resolve(q)
    choices=search_products(q).order_by('name')[:40] if q and not p else []
    if q and not p and len(choices)==1: p=choices[0]
    ctx=dict(q=q,product=p,choices=choices,start=start,end=end)
    if p:
        events,opening,expected,estimated=events_for(p)
        def localday(e):
            return timezone.localtime(e['time']).date() if timezone.is_aware(e['time']) else e['time'].date()
        period_open=opening+sum(e['delta'] for e in events if start and localday(e)<start)
        rows=[e for e in events if (not start or localday(e)>=start) and (not end or localday(e)<=end)]
        if request.GET.get('export')=='csv':
            return csv_response('stock-movement',['Time','Movement','In','Out','Reconstructed balance','Recorded stock gap','User','Reference','Unit price/cost'],((e['time'].isoformat(),e['kind'],e['in_qty'],e['out_qty'],e['balance'],e['gap'],str(e['who'] or ''),e['ref'],e.get('price','')) for e in rows))
        ctx.update(opening=period_open,added=sum(e['delta'] for e in rows if e['kind']=='Stock added'),sold=sum(-e['delta'] for e in rows if e['kind']=='Sale'),returned=sum(e['delta'] for e in rows if e['kind']=='Return'),closing=period_open+sum(e['delta'] for e in rows),gap=p.qty-expected,estimated=estimated,first=events[0] if events else None,**page_context(request,list(reversed(rows))))
    else:
        sales=productTransaction.objects.filter(qty__gt=0)
        if start: sales=sales.filter(transaction_date_time__date__gte=start)
        if end: sales=sales.filter(transaction_date_time__date__lte=end)
        top=list(sales.values('barcode').annotate(units=Sum('qty')).order_by('-units')[:30])
        for row in top:
            product=resolve(row['barcode']); row['product']=product
        ctx['top']=top
    return render(request,'inventory/stock_movement.html',ctx)


@login_required(login_url='/user/login/')
def stock_control(request):
    require_manager(request)
    sid=request.GET.get('session',''); session=get_object_or_404(StockCountSession,pk=sid) if sid.isdigit() else StockCountSession.objects.filter(closed_at__isnull=True).first()
    if request.method=='POST':
        action=request.POST.get('action')
        try:
            with atomic_db.atomic():
                if action=='start':
                    title=request.POST.get('title','').strip()[:120]
                    if not title: raise ValueError('Enter a session name.')
                    if StockCountSession.objects.filter(closed_at__isnull=True).exists(): raise ValueError('Finish the current session first.')
                    session=StockCountSession.objects.create(title=title,created_by=request.user)
                    StockCountLine.objects.bulk_create([StockCountLine(session=session,product_id=pk) for pk in Product.objects.values_list('pk',flat=True)],batch_size=400)
                else:
                    session=get_object_or_404(StockCountSession,pk=request.POST.get('session'))
                    session=StockCountSession.objects.select_for_update().get(pk=session.pk)
                    if session.closed_at: raise ValueError('This audit is closed.')
                    if action=='include':
                        existing=set(session.lines.values_list('product_id',flat=True))
                        StockCountLine.objects.bulk_create([StockCountLine(session=session,product_id=pk) for pk in Product.objects.values_list('pk',flat=True) if pk not in existing],batch_size=400,ignore_conflicts=True)
                    elif action=='close':
                        if session.lines.filter(reviewed_at__isnull=True).exists(): raise ValueError('All products must be counted and reviewed first.')
                        session.closed_at=timezone.now(); session.save(update_fields=['closed_at'])
                    elif action in ('count','approve'):
                        line=get_object_or_404(StockCountLine.objects.select_for_update(),pk=request.POST.get('line'),session=session)
                        if line.reviewed_at: raise ValueError('This product is already reviewed.')
                        p=Product.objects.select_for_update().get(pk=line.product_id)
                        if action=='count':
                            actual=int(request.POST.get('actual',''))
                            if not 0<=actual<=2147483647: raise ValueError('Enter a valid non-negative physical quantity.')
                            if int(request.POST.get('seen_qty',''))!=p.qty: raise ValueError('Stock changed since the page was loaded. Refresh and recount this item.')
                            line.expected=p.qty; line.actual=actual; line.counted_at=timezone.now(); line.counted_by=request.user
                            StockCountEvent.objects.create(line=line,actor=request.user,expected=p.qty,actual=actual)
                            if actual==p.qty:
                                line.reviewed_at=timezone.now(); line.reviewed_by=request.user; line.before=p.qty; line.after=p.qty; line.reason='Stock matched'
                            line.save()
                        else:
                            if line.actual is None: raise ValueError('Count this product first.')
                            reason=request.POST.get('reason','').strip()
                            if not reason: raise ValueError('A correction reason is required.')
                            # A stale count is not silently applied, even if it was taken yesterday.
                            if p.qty!=line.expected: raise ValueError('Stock has changed since counting. Recount before approving.')
                            # Reject even net-zero movements since the count (sale then restock, etc.).
                            if (InventoryHistory.objects.filter(product=p,timestamp__gt=line.counted_at).exists() or StockAdjustment.objects.filter(product=p,created_at__gt=line.counted_at).exists() or productTransaction.objects.filter(barcode__in=[p.barcode,clean(p.barcode)],transaction_date_time__gt=line.counted_at).exists() or StockCountLine.objects.filter(product=p,reviewed_at__gt=line.counted_at).exclude(pk=line.pk).exists()):
                                raise ValueError('Movements occurred after counting. Recount before approval.')
                            changed=Product.objects.filter(pk=p.pk,qty=line.expected).update(qty=line.actual)
                            if changed!=1: raise ValueError('Stock changed. Recount before approval.')
                            line.before=p.qty; line.after=line.actual; line.reason=reason[:2000]; line.reviewed_at=timezone.now(); line.reviewed_by=request.user; line.save()
                    else: raise ValueError('Unknown action.')
            messages.success(request,'Stock control updated.')
        except (ValueError, TypeError, DatabaseError) as exc:
            messages.error(request,str(exc) if isinstance(exc,ValueError) else 'Could not save. Refresh and try again.')
        return redirect(reverse('stock_control')+(f'?session={session.pk}' if session and session.pk else ''))
    q=request.GET.get('q','').strip(); status=request.GET.get('status','pending')
    ctx=dict(session=session,sessions=StockCountSession.objects.all()[:50],q=q,status=status)
    if session:
        all_lines=session.lines.all(); counted=all_lines.filter(counted_at__isnull=False).count(); total=all_lines.count()
        qs=all_lines.filter(product__in=search_products(q)).select_related('product__department','counted_by','reviewed_by')
        if status=='pending': qs=qs.filter(counted_at__isnull=True)
        elif status=='review': qs=qs.filter(counted_at__isnull=False,reviewed_at__isnull=True)
        elif status=='counted': qs=qs.filter(counted_at__isnull=False)
        qs=qs.order_by('product__name','pk')
        if request.GET.get('export')=='csv':
            return csv_response('stock-count',['Product','Barcode','Expected','Actual','Difference','Counted at','Counted by','Reviewed at','Reviewed by','Reason'],((l.product.name,l.product.barcode,l.expected,l.actual,l.difference,l.counted_at,l.counted_by,l.reviewed_at,l.reviewed_by,l.reason) for l in qs))
        ctx.update(total=total,counted=counted,pending=total-counted,review=all_lines.filter(counted_at__isnull=False,reviewed_at__isnull=True).count(),progress=round(counted*100/total) if total else 0,**page_context(request,qs))
    return render(request,'inventory/stock_control.html',ctx)
