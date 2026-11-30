from django.conf import settings
from django.db import models

class StockCountSession(models.Model):
    title = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    closed_at = models.DateTimeField(null=True, blank=True)
    class Meta:
        ordering = ['-created_at']

class StockCountLine(models.Model):
    session = models.ForeignKey(StockCountSession, on_delete=models.PROTECT, related_name='lines')
    product = models.ForeignKey('inventory.Product', on_delete=models.PROTECT)
    expected = models.IntegerField(null=True, blank=True)
    actual = models.PositiveIntegerField(null=True, blank=True)
    counted_at = models.DateTimeField(null=True, blank=True)
    counted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    reason = models.TextField(blank=True)
    before = models.IntegerField(null=True, blank=True)
    after = models.IntegerField(null=True, blank=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['session','product'], name='unique_stock_count_product')]
    @property
    def difference(self):
        return None if self.actual is None else self.actual - self.expected

class StockCountEvent(models.Model):
    """Append-only count/recount trail; approvals are immutable in the UI."""
    line = models.ForeignKey(StockCountLine, on_delete=models.PROTECT, related_name='events')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    expected = models.IntegerField()
    actual = models.PositiveIntegerField()
