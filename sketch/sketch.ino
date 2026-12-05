#include <Arduino_RouterBridge.h>
#include <Arduino_LED_Matrix.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

Arduino_LED_Matrix matrix;

const uint8_t FRAME_ROWS = 8;
const uint8_t FRAME_COLS = 13;
const uint8_t FRAME_SIZE = FRAME_ROWS * FRAME_COLS;

enum AlertState {
  STATE_NORMAL = 0,
  STATE_WARNING = 1,
  STATE_FAULT = 2
};

volatile int currentState = STATE_NORMAL;
uint8_t frame[FRAME_SIZE] = {0};

const uint32_t WINDOW_LEN = 32;
float windowBuf[WINDOW_LEN] = {0};
uint32_t seqCounter = 0;
unsigned long lastSampleMs = 0;
const unsigned long SAMPLE_INTERVAL_MS = 500;

// Hardware prefilter threshold on the MCU (Tier 0)
const float MCU_ANOMALY_PEAK_THRESHOLD = 0.35f;

void clearFrame() {
  memset(frame, 0, FRAME_SIZE);
}

void setPixel(uint8_t row, uint8_t col, uint8_t val) {
  if (row < FRAME_ROWS && col < FRAME_COLS) {
    frame[row * FRAME_COLS + col] = val;
  }
}

void renderStateIcon(int state) {
  clearFrame();
  if (state == STATE_NORMAL) {
    // Checkmark icon
    setPixel(4, 3, 7);
    setPixel(5, 4, 7);
    setPixel(6, 5, 7);
    setPixel(5, 6, 7);
    setPixel(4, 7, 7);
    setPixel(3, 8, 7);
    setPixel(2, 9, 7);
    setPixel(1, 10, 7);
  } else if (state == STATE_WARNING) {
    // Bold exclamation mark
    for (uint8_t r = 1; r <= 4; r++) {
      setPixel(r, 5, 7);
      setPixel(r, 6, 7);
    }
    setPixel(6, 5, 7);
    setPixel(6, 6, 7);
  } else {
    // Bold X alert icon
    setPixel(1, 3, 7); setPixel(1, 9, 7);
    setPixel(2, 4, 7); setPixel(2, 8, 7);
    setPixel(3, 5, 7); setPixel(3, 7, 7);
    setPixel(4, 6, 7);
    setPixel(5, 5, 7); setPixel(5, 7, 7);
    setPixel(6, 4, 7); setPixel(6, 8, 7);
    setPixel(7, 3, 7); setPixel(7, 9, 7);
  }
  matrix.draw(frame);
}

void generateTelemetryWindow(uint32_t seq) {
  // Deterministic cycle across normal, ambiguous drift, and fault bursts
  // so the demo works reproducibly without external sensors attached.
  uint32_t phase = seq % 20;
  float baseAmp = 0.10f;
  float spike = 0.0f;

  if (phase >= 8 && phase <= 11) {
    // Ambiguous mid range drift (triggers Tier 2 agent reasoning reliably)
    baseAmp = 0.24f;
    spike = 0.38f;
  } else if (phase >= 15 && phase <= 17) {
    // Clear high amplitude fault burst (resolved fast by Tier 1)
    baseAmp = 0.55f;
    spike = 0.40f;
  }

  for (uint32_t i = 0; i < WINDOW_LEN; i++) {
    float wave = baseAmp * sinf(0.35f * (float)(seq + i));
    float burst = (i == 16) ? spike : 0.0f;
    windowBuf[i] = fabsf(wave) + burst;
  }
}

String getTelemetryPacket() {
  float sum = 0.0f;
  float sumSq = 0.0f;
  float peak = 0.0f;

  for (uint32_t i = 0; i < WINDOW_LEN; i++) {
    float v = windowBuf[i];
    sum += v;
    sumSq += v * v;
    if (v > peak) {
      peak = v;
    }
  }

  float mean = sum / (float)WINDOW_LEN;
  float rms = sqrtf(sumSq / (float)WINDOW_LEN);
  int anomaly = (peak >= MCU_ANOMALY_PEAK_THRESHOLD) ? 1 : 0;

  char out[128];
  snprintf(
      out,
      sizeof(out),
      "seq=%lu,mean=%.3f,rms=%.3f,peak=%.3f,anomaly=%d",
      (unsigned long)seqCounter,
      mean,
      rms,
      peak,
      anomaly
  );
  return String(out);
}

int setAlertState(int state) {
  // Deterministic MCU hardware guardrail: reject out of range states
  if (state < STATE_NORMAL || state > STATE_FAULT) {
    return -1;
  }
  currentState = state;
  digitalWrite(LED_BUILTIN, (state == STATE_NORMAL) ? LOW : HIGH);
  renderStateIcon(currentState);
  return currentState;
}

int getAlertState() {
  return currentState;
}

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);

  matrix.begin();
  matrix.setGrayscaleBits(3);
  renderStateIcon(STATE_NORMAL);

  generateTelemetryWindow(0);

  Bridge.begin();
  Bridge.provide("get_telemetry_packet", getTelemetryPacket);
  Bridge.provide("set_alert_state", setAlertState);
  Bridge.provide("get_alert_state", getAlertState);
}

void loop() {
  unsigned long now = millis();
  if (now - lastSampleMs >= SAMPLE_INTERVAL_MS) {
    lastSampleMs = now;
    seqCounter++;
    generateTelemetryWindow(seqCounter);
  }
  delay(10);
}

