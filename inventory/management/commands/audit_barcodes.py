from collections import defaultdict
from django.core.management.base import BaseCommand
from inventory.models import Product
from inventory.barcodes import clean

class Command(BaseCommand):
    help = 'Read-only audit of barcode formatting and conflicts; never modifies product data.'
    def handle(self, *args, **kwargs):
        groups=defaultdict(list); formatted=0
        for pk,b,n in Product.objects.values_list('pk','barcode','name').iterator():
            normalized=clean(b)
            groups[normalized.casefold()].append((pk,b,n))
            if b != normalized or not normalized:
                formatted+=1; self.stdout.write(f'FORMATTING: id={pk} barcode={b!r} clean={normalized!r} product={n}')
        conflicts=0
        for key,rows in groups.items():
            if len(rows)>1:
                conflicts+=1; self.stdout.write(self.style.WARNING(f'CONFLICT {key!r}: {rows!r}'))
        self.stdout.write(f'Formatting warnings: {formatted}; normalized conflict groups: {conflicts}. No changes made.')
