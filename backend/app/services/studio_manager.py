"""MODÜL E: llama-quantize ve llama-bench iş orkestratörü.

Uzun süren (dakikalar) işlemleri arka planda çalıştırır, çıktı satırlarını
biriktirir ve REST üzerinden durum/log sorgulanabilir hale getirir.
"""

import asyncio
import glob
import json
import os
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

import psutil

from app.config import settings
from app.i18n import L


def _taken(path: str) -> str:
    return L(f"A file with this name already exists: {os.path.basename(path)}",
             f"Bu adda bir dosya zaten var: {os.path.basename(path)}")


class StudioJob:
    def __init__(self, job_id: str, kind: str, model: str, command: List[str]):
        self.id = job_id
        self.kind = kind
        self.model = model
        self.command = command
        self.status = "running"      # running | done | failed | cancelled
        self.created_at = datetime.now().isoformat(timespec="seconds")
        self.finished_at: Optional[str] = None
        self.exit_code: Optional[int] = None
        self.output: List[str] = []
        self.result: Optional[Dict[str, Any]] = None
        self.error: Optional[str] = None
        self.process: Optional[asyncio.subprocess.Process] = None
        self.output_path: Optional[str] = None  # bitince verilecek ad; o zamana dek `partial` yazılır
        self.partial: Optional[str] = None

    def to_dict(self, include_output: bool = True) -> Dict[str, Any]:
        d = {
            "id": self.id,
            "kind": self.kind,
            "model": self.model,
            "command": self.command,
            "status": self.status,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "exit_code": self.exit_code,
            "error": self.error,
            "result": self.result,
            "line_count": len(self.output),
        }
        if include_output:
            d["output"] = self.output
        return d


class StudioManager:
    MAX_JOBS = 20

    def __init__(self):
        self.jobs: Dict[str, StudioJob] = {}
        self._order: List[str] = []

    # ---------- yardımcılar ----------

    def _register(self, job: StudioJob) -> None:
        self.jobs[job.id] = job
        self._order.append(job.id)
        # eski işleri temizle (sürenler kalır)
        for old in [j for j in self._order if self.jobs[j].status != "running"][:max(0, len(self._order) - self.MAX_JOBS)]:
            self._order.remove(old)
            del self.jobs[old]

    @staticmethod
    def resolve_path(model_path: str) -> str:
        """Mutlak yol verilmediyse MODELS_DIR altında ara."""
        if os.path.isabs(model_path) and os.path.exists(model_path):
            return model_path
        candidate = os.path.join(settings.MODELS_DIR, model_path)
        return candidate

    @staticmethod
    def clean_leftovers(folder: str) -> None:
        """Panel iş sürerken kapandıysa kalan yarım çıktıları siler. Addaki süreç numarası (panel)
        yaşıyorsa ya da dosya hâlâ bir sürecin komutundaysa (llama-quantize panelden uzun yaşadı) dokunmaz."""
        kullanilan = {os.path.basename(a) for p in psutil.process_iter(["cmdline"]) for a in p.info["cmdline"] or []}
        for path in glob.glob(os.path.join(glob.escape(folder), "**", "*.gguf.quantize-*.part"), recursive=True):
            m = re.search(r"\.quantize-(\d+)-[0-9a-f]{12}\.part$", path)
            if m and not psutil.pid_exists(int(m.group(1))) and os.path.basename(path) not in kullanilan:
                try:
                    os.unlink(path)
                except OSError as e:
                    print(f"Leftover quantize file could not be deleted: {e}")

    async def _run(self, job: StudioJob, cwd: Optional[str] = None) -> None:
        error = None
        try:
            if job.status != "running":
                return  # başlamadan iptal edildi
            job.process = await asyncio.create_subprocess_exec(
                *job.command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=cwd,
            )
            if job.status != "running":
                job.process.terminate()  # süreç açılırken iptal edildi
            assert job.process.stdout is not None
            async for raw in job.process.stdout:
                line = raw.decode(errors="replace").rstrip()
                job.output.append(line)
            job.exit_code = await job.process.wait()
            if job.exit_code != 0:
                error = f"process exited with code {job.exit_code}"
            elif job.partial and job.status == "running":
                if os.path.lexists(job.output_path):
                    raise FileExistsError(_taken(job.output_path))
                os.rename(job.partial, job.output_path)
        except FileNotFoundError as e:
            error = f"binary not found: {e}" if job.process is None else str(e)
        except Exception as e:  # noqa: BLE001
            error = str(e)
        finally:
            if job.partial and os.path.lexists(job.partial):
                os.unlink(job.partial)
            if job.status == "running":  # iptal edilen iş "cancelled" kalır
                job.status, job.error = ("failed", error) if error else ("done", None)
            job.finished_at = datetime.now().isoformat(timespec="seconds")

    # ---------- quantize ----------

    def start_quantize(
        self,
        model_path: str,
        output_name: str,
        method: str,
        n_threads: Optional[int] = None,
        allow_requantize: bool = True,
        leave_output_tensor: bool = False,
        pure: bool = False,
        dry_run: bool = False,
    ) -> StudioJob:
        src = self.resolve_path(model_path)
        if not os.path.exists(src):
            raise FileNotFoundError(L(f"Model not found: {src}", f"Model bulunamadı: {src}"))
        if not output_name.lower().endswith(".gguf"):
            output_name += ".gguf"

        out_dir = os.path.dirname(src) or settings.MODELS_DIR
        dst = os.path.join(out_dir, os.path.basename(output_name))

        if not os.path.basename(dst)[:-len(".gguf")].strip():
            raise ValueError(L("Enter a name for the output file.", "Çıktı dosyası için bir ad yaz."))
        job_id = uuid.uuid4().hex[:12]
        partial = None if dry_run else f"{dst}.quantize-{os.getpid()}-{job_id}.part"
        if partial:
            if os.path.realpath(dst) == os.path.realpath(src):
                raise ValueError(L("The output cannot be the source file.", "Çıktı, kaynak dosyanın kendisi olamaz."))
            if os.path.lexists(dst):
                raise FileExistsError(_taken(dst))
            if any(j.partial and j.output_path == dst and not j.finished_at for j in self.jobs.values()):
                raise FileExistsError(L("Another job is writing a file with the same name.", "Başka bir iş aynı adlı dosyayı yazıyor."))

        # DİKKAT: llama-quantize thread sayısını bayrak değil, konumsal argüman
        # olarak alır: llama-quantize kaynak hedef TÜR [nthreads]
        cmd = [settings.LLAMA_QUANTIZE_PATH]
        if allow_requantize:
            cmd.append("--allow-requantize")
        if leave_output_tensor:
            cmd.append("--leave-output-tensor")
        if pure:
            cmd.append("--pure")
        if dry_run:
            cmd.append("--dry-run")
        cmd += [src, partial or dst, method]
        if n_threads:
            cmd.append(str(n_threads))

        job = StudioJob(job_id, "quantize", os.path.basename(src), cmd)
        job.result = {"output_path": dst, "method": method, "dry_run": dry_run}
        job.output_path, job.partial = dst, partial
        self._register(job)
        asyncio.create_task(self._run(job))
        return job

    # ---------- bench ----------

    def start_bench(
        self,
        model_path: str,
        n_threads: int = 8,
        n_prompt: int = 128,
        n_gen: int = 128,
        n_gpu_layers: int = 99,
        repetitions: int = 1,
    ) -> StudioJob:
        src = self.resolve_path(model_path)
        if not os.path.exists(src):
            raise FileNotFoundError(L(f"Model not found: {src}", f"Model bulunamadı: {src}"))

        cmd = [
            settings.LLAMA_BENCH_PATH,
            "-m", src,
            "-t", str(n_threads),
            "-ngl", str(n_gpu_layers),
            "-p", str(n_prompt),
            "-n", str(n_gen),
            "-r", str(repetitions),
            "-o", "json",
        ]

        job = StudioJob(uuid.uuid4().hex[:12], "bench", os.path.basename(src), cmd)
        self._register(job)
        asyncio.create_task(self._run_bench(job))
        return job

    async def _run_bench(self, job: StudioJob) -> None:
        await self._run(job)
        if job.status == "done":
            job.result = self._parse_bench_json(job.output)

    @staticmethod
    def _parse_bench_json(lines: List[str]) -> Optional[Dict[str, Any]]:
        """llama-bench -o json çıktısını ayrıştırır."""
        text = "\n".join(lines).strip()
        start = text.find("[")
        if start == -1:
            return None
        try:
            rows = json.loads(text[start:])
        except json.JSONDecodeError:
            # satır satır JSON (jsonl) olabilir
            rows = []
            for line in lines:
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass

        parsed = []
        meta = {}
        for r in rows if isinstance(rows, list) else [rows]:
            if not isinstance(r, dict):
                continue
            n_prompt = r.get("n_prompt") or 0
            n_gen = r.get("n_gen") or 0
            if n_gen and n_prompt:
                test = f"pp{n_prompt}+tg{n_gen}"
            elif n_gen:
                test = f"tg{n_gen}"
            else:
                test = f"pp{n_prompt}"

            meta = {
                "model_type": r.get("model_type"),
                "model_size": r.get("model_size"),
                "model_n_params": r.get("model_n_params"),
                "cpu_info": r.get("cpu_info"),
                "gpu_info": r.get("gpu_info"),
                "backends": r.get("backends"),
                "build_number": r.get("build_number"),
                "n_threads": r.get("n_threads"),
                "n_gpu_layers": r.get("n_gpu_layers"),
            }
            parsed.append({
                "test": test,
                "model": r.get("model_type") or os.path.basename(r.get("model_filename", "?")),
                "n_prompt": n_prompt,
                "n_gen": n_gen,
                "n_gpu_layers": r.get("n_gpu_layers"),
                "avg_ts": round(r["avg_ts"], 2) if r.get("avg_ts") is not None else None,
                "stddev_ts": round(r["stddev_ts"], 2) if r.get("stddev_ts") is not None else None,
                "samples_ts": [round(s, 2) for s in (r.get("samples_ts") or [])],
                "backend": r.get("backends"),
            })

        if not parsed:
            return None

        summary = {}
        for row in parsed:
            if row["n_gen"] and not row["n_prompt"]:
                summary["tg_ts"] = row["avg_ts"]
            elif row["n_prompt"] and not row["n_gen"]:
                summary["pp_ts"] = row["avg_ts"]
        return {"rows": parsed, "meta": meta, "summary": summary}

    # ---------- sorgular ----------

    def list_jobs(self) -> List[Dict[str, Any]]:
        return [self.jobs[j].to_dict(include_output=False) for j in reversed(self._order)]

    def get_job(self, job_id: str) -> Optional[StudioJob]:
        return self.jobs.get(job_id)

    def cancel_job(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job or job.status != "running":
            return False
        job.status = "cancelled"
        if job.process:
            try:
                job.process.terminate()
            except ProcessLookupError:
                pass
        return True

    async def list_devices(self) -> List[str]:
        """llama-bench --list-devices çıktısından gerçek cihaz adlarını süzer.

        Ham çıktı 'load_backend: ...' satırları ve 'Available devices:' başlığı
        içerir; bunlar UI'da gürültü olduğu için atılır.
        """
        try:
            proc = await asyncio.create_subprocess_exec(
                settings.LLAMA_BENCH_PATH, "--list-devices",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            out, _ = await proc.communicate()
        except FileNotFoundError:
            return []

        devices: List[str] = []
        for line in out.decode(errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            low = line.lower()
            if low.startswith("load_backend") or low.startswith("available devices"):
                continue
            if line.startswith("(none)"):
                continue
            devices.append(line)
        return devices


studio_manager = StudioManager()
