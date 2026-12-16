"""Lightweight, local-only performance accounting and safe engine idle policy."""
import ctypes
import os
import sys
import time
from pathlib import Path


def idle_seconds():
    """0 preserves the old immediate-release behaviour; no model is preloaded."""
    try:
        return max(0.0, min(300.0, float(os.environ.get('JINGLIU_COMFY_IDLE_SECONDS', '90'))))
    except ValueError:
        return 90.0


def available_ram():
    """Return available physical RAM in bytes, or None if not observable."""
    try:
        if sys.platform == 'win32':
            class MemoryStatus(ctypes.Structure):
                _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong)] + [
                    (field, ctypes.c_ulonglong) for field in
                    ('total_phys', 'avail_phys', 'total_page', 'avail_page',
                     'total_virtual', 'avail_virtual', 'avail_extended_virtual')]
            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.avail_phys
        elif sys.platform.startswith('linux'):
            for line in Path('/proc/meminfo').read_text().splitlines():
                if line.startswith('MemAvailable:'):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, AttributeError):
        pass
    return None


def severe_ram_pressure():
    available = available_ram()
    return available is not None and available < 1536 * 1024**2


def elapsed(start):
    return round(max(0.0, time.monotonic() - start), 3)


class NodeTelemetry:
    """Observe ComfyUI WS transitions; intervals are not GPU kernel timings."""
    def __init__(self, result, clock=time.monotonic):
        self.result = result
        self.clock = clock
        self.node = None
        self.started = None
        self.result.setdefault('node_observed_seconds', {})
        self.result.setdefault('nodes_cached', [])
        self.result.setdefault('nodes_started', [])

    def on_event(self, event_type, data):
        if event_type == 'execution_cached':
            cached = self.result['nodes_cached']
            for node in data.get('nodes') or []:
                if str(node) not in cached:
                    cached.append(str(node))
        if event_type == 'executing' or event_type in (
            'execution_success', 'execution_error', 'execution_interrupted'
        ):
            now = self.clock()
            if self.node is not None:
                values = self.result['node_observed_seconds']
                values[self.node] = round(values.get(self.node, 0.0) + max(0.0, now - self.started), 3)
            self.node = str(data['node']) if event_type == 'executing' and data.get('node') is not None else None
            self.started = now if self.node is not None else None
            if self.node is not None and self.node not in self.result['nodes_started']:
                self.result['nodes_started'].append(self.node)
        elif event_type == 'progress' and self.node in ('13', '36') and data.get('max'):
            # Progress is logical sampler progress, not the count of exact H3 forwards.
            self.result['sampler_progress'] = {'value': data.get('value'), 'max': data['max']}



def record_sampler_status(result, status, sampler_id):
    """Distinguish an observed sampler execution from a cached result.

    Completed history can arrive before WS is consumed. Never invent elapsed
    time, infer execution from completion, or reinterpret earlier resumes.
    """
    cached = result.setdefault('nodes_cached', [])
    started = result.setdefault('nodes_started', [])
    for item in status.get('messages') or []:
        if not isinstance(item, (list, tuple)) or len(item) != 2 or not isinstance(item[1], dict):
            continue
        event, data = item
        if event == 'execution_cached':
            for node in data.get('nodes') or []:
                if str(node) not in cached:
                    cached.append(str(node))
        elif event == 'executing' and data.get('node') is not None:
            node = str(data['node'])
            if node not in started:
                started.append(node)
    was_cached, was_started = sampler_id in cached, sampler_id in started
    result['sampler_status'] = ('conflicting_evidence' if was_cached and was_started else
                                'cached' if was_cached else 'execution_observed' if was_started else 'not_observed')
