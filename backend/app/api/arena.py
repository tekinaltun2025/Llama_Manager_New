"""Arena: aynı prompt'u iki modele gönderir, gerçek çıktı + hız + benzerlik döndürür."""
import asyncio
import difflib
import re
import time
from typing import Any, Dict, Literal, Optional

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.api import farm
from app.config import settings
from app.models.schemas import LlamaServerParams, ModelStatus
from app.services import idle, user_settings
from app.services.process_manager import process_manager
from app.i18n import L

router = APIRouter(prefix="/api/arena", tags=["arena"])

READY_TIMEOUT = 600  # saniye: model yüklemesi için üst sınır


class CompareRequest(BaseModel):
    model_a: str
    model_b: str
    # runner: Runner Control (gerekirse otomatik yüklenir); farm/npu: yalnızca hazırsa kullanılır
    source_a: Literal["runner", "farm", "npu"] = "runner"
    source_b: Literal["runner", "farm", "npu"] = "runner"
    prompt: str
    n_predict: int = 128
    temperature: float = 0.7
    auto_load: bool = True
    # Reasoning modellerinde varsayılan olarak düşünme kapalı: arena nihai
    # yanıtı karşılaştırmalı, düşünme izini değil.
    think: bool = False
    params: dict = Field(default_factory=dict)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _similarity(a: str, b: str) -> float:
    """Kelime bazlı Jaccard + difflib oranının ortalaması (0..1)."""
    na, nb = _normalize(a), _normalize(b)
    if not na or not nb:
        return 0.0
    wa, wb = set(na.split()), set(nb.split())
    jaccard = len(wa & wb) / len(wa | wb) if (wa | wb) else 0.0
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    return round((jaccard + ratio) / 2, 4)


async def _ensure_running(model_name: str, req: CompareRequest):
    proc = process_manager.get_process_by_model(model_name)
    if proc and proc.status == ModelStatus.RUNNING:
        return proc
    if proc and proc.status == ModelStatus.LOADING:
        pass  # aşağıdaki bekleme döngüsüne düş
    else:
        if not req.auto_load:
            raise HTTPException(status_code=404, detail=L(f"{model_name} is not loaded (auto_load=false)", f"{model_name} yüklü değil (auto_load=false)"))
        s = user_settings.load()
        params = LlamaServerParams(**{"n_ctx": s["runner_default_ctx"], "n_gpu_layers": s["runner_default_gpu_layers"], **req.params})
        try:
            proc = await process_manager.load_model(model_name, params)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=L(f"{model_name} not found", f"{model_name} bulunamadı"))

    deadline = time.time() + READY_TIMEOUT
    while time.time() < deadline:
        proc = process_manager.get_process_by_model(model_name)
        if proc is None:
            raise HTTPException(status_code=502, detail=L(f"{model_name} died while loading", f"{model_name} yükleme sırasında öldü"))
        if proc.status == ModelStatus.RUNNING:
            return proc
        if proc.status == ModelStatus.FAILED:
            raise HTTPException(status_code=502, detail=L(f"{model_name} could not be loaded", f"{model_name} yüklenemedi"))
        await asyncio.sleep(1)
    raise HTTPException(status_code=504, detail=L(f"{model_name} was not ready within {READY_TIMEOUT}s", f"{model_name} {READY_TIMEOUT}s içinde hazır olmadı"))


async def _generate(source: str, model: str, proc, prompt: str, n_predict: int, temperature: float, think: bool = False) -> Dict[str, Any]:
    if source == "runner":
        url = f"http://{settings.LLAMA_SERVER_HOST}:{proc.port}/v1/chat/completions"
        idle.touch(proc.model_name)
    else:
        url = await farm.chat_url(source, model)  # istek anında hazır değilse 409
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": n_predict,
        "temperature": temperature,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": think},
    }
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=5.0)) as client:
            resp = await client.post(url, json=payload)
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=L(f"{model}: no response in time", f"{model}: zamanında yanıt vermedi"))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=L(f"{model}: could not connect ({type(e).__name__})",
                                                      f"{model}: bağlanılamadı ({type(e).__name__})"))
    elapsed = time.perf_counter() - t0
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"{model}: HTTP {resp.status_code} {resp.text[:200]}")

    data = resp.json()
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    # Reasoning modelleri (Qwen3.5 vb.) token'ları önce reasoning_content'e yazar;
    # content boşsa akıl yürütmeyi göster ki arena boş sütun çizmesin.
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    text = msg.get("content") or choice.get("text") or ""
    if not text.strip() and reasoning:
        text = reasoning
    usage = data.get("usage") or {}
    completion_tokens = usage.get("completion_tokens") or 0
    timings = data.get("timings") or {}
    # llama-server kendi ölçümünü verir: model yükleme/kuyruk süresi hariç,
    # yalnızca üretim hızı. Yoksa duvar saati süresine düşeriz.
    tps = timings.get("predicted_per_second")
    tps = round(tps, 2) if tps else (round(completion_tokens / elapsed, 2) if elapsed > 0 and completion_tokens else None)
    prompt_tps = timings.get("prompt_per_second")
    prompt_tps = round(prompt_tps, 2) if prompt_tps else None
    return {
        "model": model,
        "source": source,
        "port": proc.port if proc else None,
        "output": text,
        "is_reasoning": bool(reasoning and text == reasoning),
        "tokens": completion_tokens,
        "prompt_tokens": usage.get("prompt_tokens") or 0,
        "elapsed_s": round(elapsed, 2),
        "tokens_per_s": tps,
        "prompt_tokens_per_s": prompt_tps,
        "finish_reason": choice.get("finish_reason"),
    }


@router.post("/compare")
async def compare_models(req: CompareRequest) -> Dict[str, Any]:
    if (req.source_a, req.model_a) == (req.source_b, req.model_b):
        raise HTTPException(status_code=400, detail=L("Comparing a model with itself is pointless", "Aynı modeli kendisiyle karşılaştırmak anlamsız"))

    # Çiftlik/NPU tarafları Runner otomatik yüklemesinden ÖNCE denetlenir (boşuna model yüklenmesin)
    for source, model in ((req.source_a, req.model_a), (req.source_b, req.model_b)):
        if source != "runner":
            await farm.chat_url(source, model)

    proc_a = await _ensure_running(req.model_a, req) if req.source_a == "runner" else None
    proc_b = await _ensure_running(req.model_b, req) if req.source_b == "runner" else None

    # İki modeli paralel çalıştır; ikisi de aynı prompt'u alır.
    result_a, result_b = await asyncio.gather(
        _generate(req.source_a, req.model_a, proc_a, req.prompt, req.n_predict, req.temperature, req.think),
        _generate(req.source_b, req.model_b, proc_b, req.prompt, req.n_predict, req.temperature, req.think),
    )

    sim = _similarity(result_a["output"], result_b["output"])
    tps_a, tps_b = result_a["tokens_per_s"], result_b["tokens_per_s"]
    faster: Optional[str] = None
    if tps_a and tps_b:
        faster = req.model_a if tps_a > tps_b else req.model_b

    return {
        "prompt": req.prompt,
        "a": result_a,
        "b": result_b,
        "similarity": sim,
        "faster": faster,
        "speedup": round(max(tps_a or 0, tps_b or 0) / min(tps_a or 1, tps_b or 1), 2) if (tps_a and tps_b) else None,
    }


@router.get("/similarity")
async def similarity(text_a: str, text_b: str) -> Dict[str, Any]:
    """İki metin arasındaki benzerliği döndürür (UI'da manuel karşılaştırma için)."""
    return {"similarity": _similarity(text_a, text_b)}
