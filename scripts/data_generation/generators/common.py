"""Shared deterministic primitives. No database writes."""
import hashlib, random
from decimal import Decimal, ROUND_HALF_UP
from datetime import date

def rng(seed, namespace):
    return random.Random(int.from_bytes(hashlib.sha256(f'{seed}:{namespace}'.encode()).digest(), 'big'))

def decimal(value):
    if isinstance(value, (float, bool)):
        raise TypeError('Use decimal strings, integers or Decimal, not floats/bools')
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError('Non-finite decimal')
    return result

def rounded(value, places=2):
    return decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)

class IDs:
    def __init__(self): self.counts = {}
    def next(self, table):
        self.counts[table] = self.counts.get(table, 0) + 1
        return self.counts[table]

def reference(prefix, number):
    if number < 1: raise ValueError('Positive identifier required')
    return f'{prefix}-{number:09d}'

def fiscal_period(day, start_year=2021):
    if not isinstance(day, date) or not start_year <= day.year <= 2025:
        raise ValueError('Date outside supported fiscal years')
    return (day.year-start_year)*12+day.month

def provenance(origin, batch, dataset=None, record=None):
    if origin not in {'PUBLIC_SOURCE','SYNTHETIC','SYNTHETIC_EXPANSION'} or not batch:
        raise ValueError('Invalid provenance')
    if origin != 'SYNTHETIC' and not (dataset and record):
        raise ValueError('Source lineage required')
    return dict(data_origin=origin, generation_batch_id=batch, source_dataset=dataset, source_record_id=record)
