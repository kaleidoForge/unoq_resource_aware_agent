"""Entry point for Arduino UNO Q App Lab and local mock verification."""

import argparse
from collections import Counter
import math
import time
from typing import Dict, List

from agent import DecisionResult, ResourceAwareOrchestrator, STATE_NAMES


class MockBridge:
    """Simulates STM32 RouterBridge telemetry and guardrails on a host PC."""

    def __init__(self) -> None:
        self.seq = 0
        self.state = 0

    def call(self, fn_name: str, *args):
        if fn_name == "get_telemetry_packet":
            self.seq += 1
            phase = self.seq % 20
            base_amp = 0.10
            spike = 0.0
            if 8 <= phase <= 11:
                base_amp = 0.28
                spike = 0.24
            elif 15 <= phase <= 17:
                base_amp = 0.55
                spike = 0.40

            values = [
                abs(base_amp * math.sin(0.35 * (self.seq + i)) + (spike if i == 16 else 0.0))
                for i in range(32)
            ]
            mean = sum(values) / len(values)
            rms = math.sqrt(sum(v * v for v in values) / len(values))
            peak = max(values)
            anomaly = 1 if peak >= 0.35 else 0
            return f"seq={self.seq},mean={mean:.3f},rms={rms:.3f},peak={peak:.3f},anomaly={anomaly}"

        if fn_name == "set_alert_state":
            state = int(args[0])
            if state < 0 or state > 2:
                return -1
            self.state = state
            return self.state

        raise ValueError(f"Unknown RPC method: {fn_name}")


def print_summary(results: List[DecisionResult]) -> None:
    if not results:
        return
    counts = Counter(r.tier for r in results)
    avg_latency = sum(r.latency_ms for r in results) / len(results)
    total = len(results)
    print("\n--- Resource Metrics Summary ---")
    print(f"Total cycles:       {total}")
    for tier in ("Tier0_MCU_Skip", "Tier1_Fast", "Tier2_Agent", "Tier2_RAM_Guarded"):
        n = counts.get(tier, 0)
        pct = 100.0 * n / total
        print(f"{tier:18s} {n:3d} ({pct:5.1f}%)")
    print(f"Avg decision time:  {avg_latency:.3f} ms")
    print(f"Latest free RAM:    {results[-1].free_ram_mb:.1f} MB")


def run_mock(cycles: int, interval_s: float) -> None:
    bridge = MockBridge()
    orchestrator = ResourceAwareOrchestrator(
        send_state_fn=lambda s: bridge.call("set_alert_state", s)
    )
    results: List[DecisionResult] = []
    for _ in range(cycles):
        packet = bridge.call("get_telemetry_packet")
        res = orchestrator.process_packet(packet)
        results.append(res)
        print(
            f"[seq={res.seq:03d}] {res.tier:17s} | state={STATE_NAMES[res.state]:7s} "
            f"| conf={res.confidence:.2f} | {res.latency_ms:.3f} ms | "
            f"ram={res.free_ram_mb:.1f} MB | {res.mode}: {res.reason}"
        )
        if interval_s > 0:
            time.sleep(interval_s)
    print_summary(results)


def run_unoq() -> None:
    from arduino.app_utils import App, Bridge  # type: ignore

    orchestrator = ResourceAwareOrchestrator(
        send_state_fn=lambda s: Bridge.call("set_alert_state", s)
    )

    def loop() -> None:
        packet = Bridge.call("get_telemetry_packet")
        res = orchestrator.process_packet(packet)
        print(
            f"[seq={res.seq:03d}] {res.tier:17s} | state={STATE_NAMES[res.state]:7s} "
            f"| {res.latency_ms:.3f} ms | ram={res.free_ram_mb:.1f} MB | {res.mode}: {res.reason}"
        )
        time.sleep(0.5)

    App.run(user_loop=loop)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Resource-Aware Edge Agent for Arduino UNO Q")
    parser.add_argument("--mock", action="store_true", help="Run locally with simulated Bridge")
    parser.add_argument("--cycles", type=int, default=20, help="Number of mock cycles")
    parser.add_argument("--interval", type=float, default=0.0, help="Delay between mock cycles (s)")
    args = parser.parse_args()

    if args.mock:
        run_mock(cycles=args.cycles, interval_s=args.interval)
    else:
        run_unoq()

