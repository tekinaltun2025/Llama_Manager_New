from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from typing import Any, Dict, List, Optional

import json
import re

import httpx

from app.api import farm
from app.models.schemas import ChatRequest, ModelStatus
from app.services import idle
from app.services.process_manager import process_manager
from app.config import settings
from app.i18n import L

_AD = re.compile(r"[A-Za-z0-9.-]+")  # ad ya da IPv4
_V6 = re.compile(r"[0-9A-Fa-f:.]+")  # köşeli parantezsiz IPv6

router = APIRouter(prefix="/api/chat", tags=["chat"])


def _upstream_error(model: str, e: Exception) -> HTTPException:
    if isinstance(e, httpx.TimeoutException):
        return HTTPException(status_code=504, detail=L(f"{model}: no response in time.", f"{model}: zamanında yanıt vermedi."))
    return HTTPException(status_code=502, detail=L(f"{model}: could not reach the model ({type(e).__name__}).",
                                                   f"{model}: modele ulaşılamadı ({type(e).__name__})."))


@router.get("/targets")
async def chat_targets() -> List[Dict[str, str]]:
    """Şu an sohbet edilebilen her model: hazır Runner süreçleri, llama-swap'ta hazır
    sohbet modelleri ve hazır NPU modeli. Hiçbir modeli başlatmaz ya da değiştirmez."""
    out = [{"source": "runner", "model": p.model_name, "label": p.model_name}
           for p in process_manager.get_all_processes() if p.status == ModelStatus.RUNNING]
    out += await farm.chat_targets()
    return [{"id": f"{t['source']}:{t['model']}", **t} for t in out]


@router.get("/connect")
async def connect_info(request: Request) -> List[Dict[str, Any]]:
    """Çalışan modellere bağlanma bilgisi: OpenAI uyumlu /v1 adresi ve model adı. Gizli bilgi yok.
    0.0.0.0'da dinleyen model için isteğin geldiği adres, 127.0.0.1'de dinleyen için yalnızca yerel."""
    hedefler = [{"source": "runner", "model": p.model_name, "host": settings.LLAMA_SERVER_HOST, "port": p.port}
                for p in process_manager.get_all_processes() if p.status == ModelStatus.RUNNING]
    out = []
    for t in hedefler + await farm.connect_targets():
        host = t["host"]
        yerel = host in ("127.0.0.1", "localhost", "::1")
        if yerel:
            host = "127.0.0.1"
        elif host in ("0.0.0.0", "::", ""):
            host = request.url.hostname or ""
            if not (_AD.fullmatch(host) or _V6.fullmatch(host)):
                host = "127.0.0.1"
        if ":" in host:
            host = f"[{host}]"
        out.append({"id": f"{t['source']}:{t['model']}", "source": t["source"], "model": t["model"],
                    "base_url": f"http://{host}:{t['port']}/v1", "local_only": yerel})
    return out


@router.get("/addresses")
async def api_addresses(request: Request) -> List[Dict[str, Any]]:
    """Ayarlar sayfası: bütün API adresleri tek listede (çalışan Runner modelleri + çiftlik + NPU)."""
    runner = [{"id": c["id"], "ad": c["model"], "url": c["base_url"], "model": c["model"], "acik": True}
              for c in await connect_info(request) if c["source"] == "runner"]
    return await farm.addresses() + runner


@router.post("")
@router.post("/")
async def chat_proxy(request: ChatRequest):
    """Sohbet isteklerini ilgili llama-server'a iletir.

    llama-server'ın OpenAI uyumlu /v1/chat/completions ucu kullanılır; böylece
    modelin kendi Jinja sohbet şablonu uygulanır ve Qwen3.5 gibi "reasoning"
    modellerinin `reasoning_content` alanı da akışa dahil olur. Eski ham
    /completion ucu şablon uygulamadığı için yanıtlar bozuk geliyordu.
    """
    process_info = process_manager.get_process_by_model(request.model_name) if request.source == "runner" else None
    if request.source == "runner" and (not process_info or process_info.status != "running"):
        raise HTTPException(
            status_code=404,
            detail=L(f"'{request.model_name}' is not loaded or not ready.", f"'{request.model_name}' yüklü değil ya da hazır değil."),
        )

    messages: List[Dict[str, Any]] = list(request.messages or [])
    if not messages and request.prompt:
        messages = [{"role": "user", "content": request.prompt}]
    if not messages:
        raise HTTPException(status_code=400, detail=L("messages or prompt is required.", "messages ya da prompt gerekli."))

    payload: Dict[str, Any] = {
        "messages": messages,
        "stream": request.stream,
        "max_tokens": request.n_predict,
        "temperature": request.temperature,
    }
    if request.stop:
        payload["stop"] = request.stop
    # Şablon değişkeni: reasoning modellerinde düşünme bloğunu açar/kapatır.
    payload["chat_template_kwargs"] = {"enable_thinking": request.think}

    if request.source == "runner":
        target_url = f"http://{settings.LLAMA_SERVER_HOST}:{process_info.port}/v1/chat/completions"
        idle.touch(request.model_name)
    else:
        # Çiftlik/NPU: istek anında hazır değilse 409 (llama-swap yüklü olmayan modeli yüklerdi)
        target_url = await farm.chat_url(request.source, request.model_name)
        payload["model"] = request.model_name

    # Çiftlik/NPU: sonlu süre sınırı; yukarı akış hatası 502/504 olur (500 değil)
    timeout = None if request.source == "runner" else httpx.Timeout(300.0, connect=5.0)
    if not request.stream:
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                upstream = await client.post(target_url, json=payload)
        except httpx.HTTPError as e:
            raise _upstream_error(request.model_name, e)
        if upstream.status_code >= 400:
            raise HTTPException(status_code=upstream.status_code, detail=upstream.text)
        return upstream.json()

    # Bağlantı yanıt başlamadan açılır: bağlanamazsa istemci 502/504 alır
    client = httpx.AsyncClient(timeout=timeout)
    try:
        response = await client.send(client.build_request("POST", target_url, json=payload), stream=True)
    except httpx.HTTPError as e:
        await client.aclose()
        raise _upstream_error(request.model_name, e)

    async def stream_response():
        try:
            if response.status_code >= 400:
                body = (await response.aread()).decode(errors="replace")
                yield f"data: {json.dumps({'error': body})}\n\n".encode()
                return
            async for chunk in response.aiter_bytes():
                yield chunk
        except httpx.HTTPError as e:
            yield f"data: {json.dumps({'error': _upstream_error(request.model_name, e).detail})}\n\n".encode()
        finally:
            await response.aclose()
            await client.aclose()

    return StreamingResponse(stream_response(), media_type="text/event-stream")
