# Resource-Aware Agentic AI on Arduino UNO Q

Reference implementation of a **three-tier, resource-aware Edge AI and bounded local agent architecture** running on the hybrid **Arduino UNO Q** (Qualcomm Dragonwing QRB2210 Linux MPU + STM32U585 real-time MCU via `Arduino_RouterBridge`).

Built without external sensors required: the STM32 sketch generates a reproducible multi-regime telemetry stream and renders live diagnostic icons directly on the onboard **8x13 LED matrix** (`NORMAL`, `WARNING`, `FAULT`).

## Why Resource-Aware Agentic AI?

Most agentic AI demos assume cloud APIs, tens of gigabytes of RAM, and zero real-time determinism. On physical edge devices, calling a language model on every sample wastes memory, battery, and compute, and an unguarded model should never drive hardware directly.

This project demonstrates a practical alternative:

1. **Tier 0 (STM32 MCU Prefilter & Hardware Guardrails):** Runs continuously in C++ (`sketch/sketch.ino`), computes lightweight signal statistics, skips nominal windows, and enforces hard bounds on `set_alert_state` before driving the 8x13 LED matrix.
2. **Tier 1 (Fast Edge Classifier):** Runs on Linux (`python/agent.py`) in under a millisecond to resolve obvious anomalies without waking the language model.
3. **Tier 2 (Bounded Local Agent + Memory Guardrail):** Invoked only when Tier 1 reports ambiguity *and* Linux free memory exceeds `min_ram_for_agent_mb` (default `350 MB`). Uses bounded local tools (`get_recent_history`, `run_crest_factor_check`) backed by `llama-cpp-python` (optional local `.gguf` model) or a deterministic tool-grounded fallback when no model file is configured.

## How the Demo Works (Step by Step)

Every `250 ms`, the STM32 microcontroller produces a 32-sample synthetic telemetry window (`seq` counter cycling every 20 steps) and computes `mean`, `rms`, `peak`, and `anomaly` (`1` if `peak >= 0.35`, else `0`). Every `500 ms`, the Linux Python script fetches the latest packet over `Arduino_RouterBridge` and routes it through three regimes:

| Cycle Phase (`seq % 20`) | Signal Behavior | Active Tier | LED Matrix Output | `LED_BUILTIN` |
| --- | --- | --- | --- | --- |
| `0..7`, `12..14`, `18..19` | Low-amplitude nominal baseline (`peak < 0.35`) | **Tier 0** (skipped on MCU) | Checkmark (`NORMAL`, state `0`) | OFF |
| `8..11` | Borderline drift + transient (`0.35 <= peak < 0.80`) | **Tier 2** (local agent checks history & crest factor) | Exclamation `!` (`WARNING`, state `1`, or `FAULT` if sustained) | ON |
| `15..17` | High-amplitude fault burst (`peak >= 0.80`) | **Tier 1** (fast classifier, skips LLM) | Cross `X` (`FAULT`, state `2`) | ON |

Before sending the command back to the MCU, `set_alert_state` on the STM32 validates that the state is strictly within `[0, 2]` so an AI output can never drive hardware outside safe bounds.

## Project Structure

```text
unoq_resource_aware_agent/
├── app.yaml
├── README.md
├── python/
│   ├── agent.py
│   ├── main.py
│   └── requirements.txt
└── sketch/
    ├── sketch.ino
    └── sketch.yaml
```

## Quick Start

### 1. Test Locally on Any Linux Machine (Mock Bridge)

Verify the tiered routing logic and resource metrics before deploying to the board:

```bash
python3 python/main.py --mock --cycles 20
```

### 2. Deploy on Arduino UNO Q via SSH and CLI (Recommended)

Copy the project onto the board and manage it directly with `arduino-app-cli` without opening the App Lab GUI:

```bash
scp -r unoq_resource_aware_agent arduino@<UNOQ_IP>:/home/arduino/ArduinoApps/
ssh arduino@<UNOQ_IP>
arduino-app-cli app start user:unoq_resource_aware_agent
arduino-app-cli app logs user:unoq_resource_aware_agent
```

Alternatively, you can open the folder in **Arduino App Lab** and build/run from the UI.

### 3. Enable a Real Local SLM on Arduino UNO Q (Optional)

You do not need to compile `llama-cpp-python` from source on the board. Use the native **`arduino:llm` Brick** directly via `arduino-app-cli` over SSH:

1. Check catalog models or install the compact curated 4-bit model (`Qwen 3.5 0.8B` fits best on 2 GB RAM boards):

```bash
arduino-app-cli model list
arduino-app-cli model install llamacpp:Qwen3.5-0.8B-Q4_0
```

2. Enable the `arduino:llm` Brick in `app.yaml`:

```yaml
bricks:
  - arduino:llm: {}
```

3. Bind the model to the app and restart:

```bash
arduino-app-cli app brick config user:unoq_resource_aware_agent arduino:llm --model llamacpp:Qwen3.5-0.8B-Q4_0
arduino-app-cli app restart user:unoq_resource_aware_agent
```

For standalone Linux setups outside App Lab, you can alternatively install `llama-cpp-python` and set `UNOQ_SLM_MODEL=/path/to/model.gguf`.

## Edge Agents on Arduino UNO Q: Concepts, Advantages, and Use Cases

### What Is an Edge Agent Here?

Unlike cloud chatbots, a **resource-aware edge agent** is a compact, bounded decision loop running entirely on local hardware. Instead of calling a language model on every sensor tick, fast deterministic code and lightweight classifiers handle routine events, while the local small language model (SLM) wakes up only for ambiguous cases, queries local tools (such as recent history or signal statistics), and proposes a structured action.

### Why the Arduino UNO Q Architecture Fits

The Arduino UNO Q pairs two distinct processors on one board connected over `Arduino_RouterBridge`:

* **Linux MPU (Qualcomm Dragonwing QRB2210):** Runs Debian Linux, Python, containerized workloads, and compact quantized SLMs (via `arduino:llm` / `llama.cpp`) within a 2 GB or 4 GB RAM budget.
* **Real-Time MCU (STM32U585 on Zephyr OS):** Handles continuous, low-power sensing, timing-critical I/O, onboard 8x13 LED matrix feedback, and **deterministic safety guardrails** so an AI output can never drive hardware outside safe bounds.

### Key Advantages and Practical Applications

* **Offline Reliability and Privacy:** Zero cloud round trips, zero API fees, and sensitive telemetry never leaves the device.
* **Predictable Resource Budgets:** Tiered escalation keeps average latency in the single-digit millisecond range while reserving RAM and compute for rare, ambiguous events.
* **What You Can Build:** Sensor anomaly triage, predictive maintenance on motors or fans, local vision or audio escalation (using the curated UNO Q models), and scientific or industrial instrumentation diagnostics.
* **Choosing the Right Target (MCU/SoC vs. FPGA):** Hybrid boards like the UNO Q excel at event-driven agents and rapid prototyping. When an application demands sub-microsecond determinism or continuous high-throughput streaming, offload the fast path onto FPGA accelerators using tools such as `hls4ml` and KalEdge.

## Learn More

* **KaleidoForge Substack:** Insights on Edge AI, quantization, and ML to hardware workflows: https://substack.com/@kaleidoforge
* **KalEdge & Workshops:** https://www.kaleidoforge.com
