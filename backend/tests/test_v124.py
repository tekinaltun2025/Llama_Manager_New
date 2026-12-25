"""1.0.24: kullanılan bellek = toplam - kullanılabilir; hata iletisi GB (1000'lik) gösterir."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import hardware_monitor as h, memory

MB = 1024**2


def test_used_is_total_minus_available(monkeypatch):
    monkeypatch.setattr(h.psutil, "virtual_memory",
                        lambda: SimpleNamespace(total=100 * MB, available=30 * MB, used=60 * MB, percent=70.0))
    m = asyncio.run(h.HardwareMonitor().get_all_metrics())
    assert (m.ram_used, m.ram_total) == (70, 100)


def test_check_in_gib_message_in_gb(monkeypatch):
    monkeypatch.setattr(memory.user_settings, "load", lambda: {"memory_margin_gb": 8})
    memory.kontrol(92, 100)
    with pytest.raises(HTTPException) as e:
        memory.kontrol(93, 100)
    assert "99.9 GB" in e.value.detail and "107.4 GB" in e.value.detail
