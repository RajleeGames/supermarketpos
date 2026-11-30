"""Single barcode resolver. Never guess between ambiguous products."""
import unicodedata
from .models import Product


def clean(value):
    raw = str(value if value is not None else '')
    raw = ''.join(c for c in raw if not c.isspace() and unicodedata.category(c) not in ('Cc', 'Cf'))
    if raw.endswith('.0') and raw[:-2].isascii() and raw[:-2].isdigit():
        raw = raw[:-2]
    return raw


def resolve(value):
    raw = str(value if value is not None else '')
    code = clean(raw)
    if not code:
        return None
    # Preserve exact barcode identity; never strip punctuation or leading zeros.
    exact = Product.objects.filter(barcode=raw).first()
    if exact:
        return exact
    exact = Product.objects.filter(barcode=code).first()
    if exact:
        return exact
    matches = [pk for pk, b in Product.objects.values_list('pk', 'barcode').iterator() if clean(b).casefold() == code.casefold()]
    if len(matches) == 1:
        return Product.objects.get(pk=matches[0])
    if matches:
        return None
    # UPC-A and EAN-13 with a leading zero are equivalent only for these lengths.
    if code.isascii() and code.isdigit() and (len(code) == 12 or (len(code) == 13 and code.startswith('0'))):
        alt = '0' + code if len(code) == 12 else code[1:]
        matches = [pk for pk,b in Product.objects.values_list('pk','barcode').iterator() if clean(b) == alt]
        if len(matches) == 1:
            return Product.objects.get(pk=matches[0])
    return None


def canonical(value):
    p = resolve(value)
    return p.barcode if p else clean(value)
