"""Resource-aware tiered inference and bounded local agent for Arduino UNO Q."""

from collections import deque
from dataclasses import dataclass
import json
import os
import time
from typing import Any, Callable, Deque, Dict, Optional, Tuple


STATE_NAMES = {
    0: "NORMAL",
    1: "WARNING",
    2: "FAULT",
}


@dataclass
class TelemetrySample:
    """Parsed telemetry summary received from the STM32 MCU."""

    seq: int
    mean: float
    rms: float
    peak: float
    anomaly: int


@dataclass
class DecisionResult:
    """Structured output returned by the tiered resource-aware pipeline."""

    seq: int
    tier: str
    state: int
    confidence: float
    latency_ms: float
    free_ram_mb: float
    mode: str
    reason: str


def get_free_ram_mb() -> float:
    """Return available system memory in megabytes from Linux procfs."""
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    kb = int(line.split()[1])
                    return round(kb / 1024.0, 1)
    except OSError:
        pass
    return 0.0


def parse_telemetry_packet(packet: str) -> TelemetrySample:
    """Parse key-value telemetry string produced by the MCU sketch."""
    fields: Dict[str, str] = {}
    for item in packet.strip().split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            fields[k.strip()] = v.strip()

    return TelemetrySample(
        seq=int(fields["seq"]),
        mean=float(fields["mean"]),
        rms=float(fields["rms"]),
        peak=float(fields["peak"]),
        anomaly=int(fields["anomaly"]),
    )


def tier1_fast_classify(sample: TelemetrySample) -> Tuple[int, float]:
    """Run a sub-millisecond lightweight score on MCU telemetry features.

    Returns (predicted_state, confidence). Values below the escalation
    threshold indicate ambiguity that benefits from Tier 2 agent checks.
    """
    if sample.anomaly == 0:
        return 0, 0.99

    # Strong sustained energy or extreme peak is a high-confidence fault
    if sample.peak >= 0.80 or sample.rms >= 0.36:
        return 2, 0.95

    # Borderline region: ambiguous between transient spike and rising drift
    return 1, 0.58


class LocalToolRegistry:
    """Bounded diagnostic tools exposed to the local Tier 2 agent."""

    def __init__(self, history_size: int = 16) -> None:
        self._history: Deque[TelemetrySample] = deque(maxlen=history_size)

    def record(self, sample: TelemetrySample) -> None:
        self._history.append(sample)

    def get_recent_history(self, n: int = 5) -> Dict[str, Any]:
        """Return recent anomaly counts and peak trend from local memory."""
        recent = list(self._history)[-max(1, min(n, 10)) :]
        anomalies = sum(s.anomaly for s in recent)
        avg_rms = round(sum(s.rms for s in recent) / max(1, len(recent)), 3)
        return {
            "window_count": len(recent),
            "anomaly_events": anomalies,
            "avg_rms": avg_rms,
        }

    def run_crest_factor_check(self, peak: float, rms: float) -> Dict[str, Any]:
        """Distinguish isolated spikes from sustained waveform drift."""
        crest_factor = round(peak / max(rms, 1e-6), 2)
        signature = "isolated_spike" if crest_factor >= 2.2 else "sustained_drift"
        return {"crest_factor": crest_factor, "signature": signature}


class ResourceAwareOrchestrator:
    """Three-tier Edge AI coordinator with memory budget guardrails."""

    def __init__(
        self,
        send_state_fn: Callable[[int], int],
        confidence_threshold: float = 0.85,
        min_ram_for_agent_mb: float = 350.0,
        slm_model_path: Optional[str] = None,
    ) -> None:
        self._send_state = send_state_fn
        self.confidence_threshold = confidence_threshold
        self.min_ram_for_agent_mb = min_ram_for_agent_mb
        self.slm_model_path = slm_model_path or os.getenv("UNOQ_SLM_MODEL")
        self.brick_model = os.getenv("UNOQ_BRICK_MODEL")
        self.tools = LocalToolRegistry()
        self._llm, self._llm_backend = self._try_load_slm(self.slm_model_path, self.brick_model)

    @staticmethod
    def _try_load_slm(model_path: Optional[str], brick_model: Optional[str]) -> Tuple[Any, Optional[str]]:
        # 1. Prefer native Arduino UNO Q LLM Brick when attached in app.yaml
        try:
            from arduino.app_bricks.llm import LargeLanguageModel  # type: ignore

            if brick_model:
                return LargeLanguageModel(model=brick_model), "arduino_llm_brick"
            return LargeLanguageModel(), "arduino_llm_brick"
        except Exception:
            pass

        # 2. Fallback to standalone llama-cpp-python with local .gguf path
        if not model_path or not os.path.exists(model_path):
            return None, None
        try:
            from llama_cpp import Llama  # type: ignore

            return Llama(model_path=model_path, n_ctx=512, n_threads=4, verbose=False), "llama_cpp"
        except Exception:
            return None, None

    def _run_slm_agent(self, sample: TelemetrySample) -> Tuple[int, str, str]:
        """Invoke llama.cpp with bounded tool context, or deterministic fallback."""
        hist = self.tools.get_recent_history(5)
        crest = self.tools.run_crest_factor_check(sample.peak, sample.rms)

        if self._llm is not None:
            prompt = (
                "You are an embedded diagnostic agent. Reply ONLY with compact JSON: "
                '{"state": 1, "reason": "short summary"} where state is 1 (WARNING) or 2 (FAULT). '
                f"Telemetry: peak={sample.peak}, rms={sample.rms}, "
                f"recent_anomalies={hist['anomaly_events']}, "
                f"signature={crest['signature']}."
            )
            try:
                if self._llm_backend == "arduino_llm_brick":
                    if hasattr(self._llm, "clear_history"):
                        self._llm.clear_history()
                    if hasattr(self._llm, "chat"):
                        raw = str(self._llm.chat(prompt)).strip()
                    else:
                        raw = str(self._llm.generate(prompt)).strip()
                else:
                    resp = self._llm(prompt, max_tokens=64, temperature=0.1)
                    raw = resp["choices"][0]["text"].strip()

                start_idx = raw.find("{")
                end_idx = raw.rfind("}")
                if start_idx != -1 and end_idx > start_idx:
                    parsed = json.loads(raw[start_idx : end_idx + 1])
                    state = max(0, min(2, int(parsed.get("state", 1))))
                    reason = str(parsed.get("reason", "SLM diagnostic"))[:80]
                else:
                    lowered = raw.lower()
                    state = 2 if ("fault" in lowered or '"2"' in lowered) else 1
                    reason = raw.replace("\n", " ")[:80] or "SLM response"
                return state, self._llm_backend or "slm", reason
            except Exception as exc:
                print(f"[Tier2_SLM_Error] {exc}")

        # Deterministic tool-grounded fallback when no GGUF model is loaded
        if hist["anomaly_events"] >= 3 and crest["signature"] == "sustained_drift":
            return 2, "simulated_slm", "persistent drift across recent window"
        return 1, "simulated_slm", f"{crest['signature']} with {hist['anomaly_events']} recent events"

    def process_packet(self, packet: str) -> DecisionResult:
        """Evaluate one MCU packet through Tier 0, Tier 1, and optional Tier 2."""
        t0 = time.perf_counter()
        sample = parse_telemetry_packet(packet)
        self.tools.record(sample)
        free_ram = get_free_ram_mb()

        # Tier 0: MCU prefilter marked sample nominal
        if sample.anomaly == 0:
            self._send_state(0)
            elapsed = (time.perf_counter() - t0) * 1000.0
            return DecisionResult(
                seq=sample.seq,
                tier="Tier0_MCU_Skip",
                state=0,
                confidence=0.99,
                latency_ms=elapsed,
                free_ram_mb=free_ram,
                mode="mcu_prefilter",
                reason="below MCU threshold",
            )

        # Tier 1: Lightweight classifier
        t1_state, t1_conf = tier1_fast_classify(sample)
        if t1_conf >= self.confidence_threshold:
            self._send_state(t1_state)
            elapsed = (time.perf_counter() - t0) * 1000.0
            return DecisionResult(
                seq=sample.seq,
                tier="Tier1_Fast",
                state=t1_state,
                confidence=t1_conf,
                latency_ms=elapsed,
                free_ram_mb=free_ram,
                mode="lightweight_classifier",
                reason="high confidence classification",
            )

        # Resource budget check before waking Tier 2 agent
        if free_ram > 0 and free_ram < self.min_ram_for_agent_mb:
            self._send_state(1)
            elapsed = (time.perf_counter() - t0) * 1000.0
            return DecisionResult(
                seq=sample.seq,
                tier="Tier2_RAM_Guarded",
                state=1,
                confidence=t1_conf,
                latency_ms=elapsed,
                free_ram_mb=free_ram,
                mode="budget_fallback",
                reason="free RAM below threshold; degraded safely to WARNING",
            )

        # Tier 2: Bounded local agent with tool inspection
        t2_state, mode, reason = self._run_slm_agent(sample)
        self._send_state(t2_state)
        elapsed = (time.perf_counter() - t0) * 1000.0
        return DecisionResult(
            seq=sample.seq,
            tier="Tier2_Agent",
            state=t2_state,
            confidence=0.88,
            latency_ms=elapsed,
            free_ram_mb=free_ram,
            mode=mode,
            reason=reason,
        )

