"""İstek diline göre metin seçimi (varsayılan: İngilizce)."""
from contextvars import ContextVar

_lang: ContextVar[str] = ContextVar("lang", default="en")


def set_lang(value) -> None:
    _lang.set("tr" if value == "tr" else "en")


def L(en: str, tr: str) -> str:
    return tr if _lang.get() == "tr" else en
