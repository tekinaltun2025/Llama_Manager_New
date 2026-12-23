from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from typing import Any, Dict, List, Optional

import httpx

from app.models.schemas import ChatRequest
from app.services.process_manager import process_manager
from app.config import settings
from app.i18n import L

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("")
@router.post("/")
async def chat_proxy(request: ChatRequest):
    """Sohbet isteklerini ilgili llama-server'a iletir.

    llama-server'ın OpenAI uyumlu /v1/chat/completions ucu kullanılır; böylece
    modelin kendi Jinja sohbet şablonu uygulanır ve Qwen3.5 gibi "reasoning"
    modellerinin `reasoning_content` alanı da akışa dahil olur. Eski ham
    /completion ucu şablon uygulamadığı için yanıtlar bozuk geliyordu.
    """
    process_info = process_manager.get_process_by_model(request.model_name)
    if not process_info or process_info.status != "running":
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

    target_url = (
        f"http://{settings.LLAMA_SERVER_HOST}:{process_info.port}/v1/chat/completions"
    )

    if not request.stream:
        async with httpx.AsyncClient(timeout=None) as client:
            upstream = await client.post(target_url, json=payload)
        if upstream.status_code >= 400:
            raise HTTPException(status_code=upstream.status_code, detail=upstream.text)
        return upstream.json()

    async def stream_response():
        client = httpx.AsyncClient(timeout=None)
        try:
            async with client.stream("POST", target_url, json=payload) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode(errors="replace")
                    yield f"data: {{\"error\": {body!r}}}\n\n".encode()
                    return
                async for chunk in response.aiter_bytes():
                    yield chunk
        finally:
            await client.aclose()

    return StreamingResponse(stream_response(), media_type="text/event-stream")
