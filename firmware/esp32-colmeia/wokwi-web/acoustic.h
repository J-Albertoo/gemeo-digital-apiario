// Análise acústica da colônia: amostragem do microfone a 2 kHz, FFT de 512 pontos (janela Hann)
// e as mesmas features do simulador (simulator/sensors.py::spectral_features):
//   - fração de energia em 5 bandas de 100 Hz (100–600 Hz)
//   - frequência dominante com interpolação parabólica do pico
//   - piping_ratio = E[400–500 Hz] / E[200–300 Hz]  (piping/tooting das rainhas antes da enxameação)
//   - RMS do sinal (normalizado pelo meio da escala do ADC)
#pragma once
#include <Arduino.h>
#include <arduinoFFT.h>
#include "config.h"

struct AcousticFeatures {
  float f_dom_hz = NAN;
  float rms = NAN;
  float piping_ratio = NAN;
  float bands[5] = {NAN, NAN, NAN, NAN, NAN};
  bool ok = false;
};

namespace acoustic {

static float vReal[AUDIO_N];
static float vImag[AUDIO_N];
static ArduinoFFT<float> fft(vReal, vImag, AUDIO_N, (float)AUDIO_FS_HZ);

inline void begin() {
  analogReadResolution(12);
  analogSetPinAttenuation(PIN_MIC, ADC_11db);  // faixa ~0–3,3 V
}

// Amostra AUDIO_N pontos a AUDIO_FS_HZ (≈256 ms) com temporização por micros().
inline void sample() {
  const uint32_t period = 1000000UL / AUDIO_FS_HZ;
  uint32_t t = micros();
  for (int i = 0; i < AUDIO_N; i++) {
    while ((uint32_t)(micros() - t) < period) { /* espera ativa curta */ }
    t += period;
    vReal[i] = (float)analogRead(PIN_MIC);
    vImag[i] = 0.0f;
  }
}

inline AcousticFeatures analyze() {
  AcousticFeatures out;
  // remove a componente DC e calcula o RMS (normalizado: 2048 contagens = 1,0)
  double mean = 0;
  for (int i = 0; i < AUDIO_N; i++) mean += vReal[i];
  mean /= AUDIO_N;
  double acc = 0;
  for (int i = 0; i < AUDIO_N; i++) {
    vReal[i] = (vReal[i] - (float)mean) / 2048.0f;
    acc += (double)vReal[i] * vReal[i];
  }
  out.rms = sqrt(acc / AUDIO_N);

  fft.windowing(FFTWindow::Hann, FFTDirection::Forward);
  fft.compute(FFTDirection::Forward);
  fft.complexToMagnitude();  // vReal[k] = |X[k]|, k = 0..N/2

  const float df = (float)AUDIO_FS_HZ / AUDIO_N;  // 3,906 Hz por bin
  const int edges[6] = {100, 200, 300, 400, 500, 600};
  double band[5] = {0, 0, 0, 0, 0};
  int kpk = -1;
  float ppk = -1;
  for (int k = 1; k < AUDIO_N / 2; k++) {
    float f = k * df;
    if (f < edges[0] || f >= edges[5]) continue;
    float p = vReal[k] * vReal[k];
    int b = (int)((f - edges[0]) / 100.0f);
    if (b >= 0 && b < 5) band[b] += p;
    if (p > ppk) { ppk = p; kpk = k; }
  }
  double total = 1e-12;
  for (int b = 0; b < 5; b++) total += band[b];
  for (int b = 0; b < 5; b++) out.bands[b] = band[b] / total;
  if (kpk > 0) {
    float a = vReal[kpk - 1] * vReal[kpk - 1];
    float c = vReal[kpk + 1] * vReal[kpk + 1];
    float den = a - 2 * ppk + c;
    float delta = fabsf(den) > 1e-12f ? 0.5f * (a - c) / den : 0.0f;
    delta = constrain(delta, -0.5f, 0.5f);
    out.f_dom_hz = (kpk + delta) * df;
  }
  out.piping_ratio = band[3] / (band[1] + 1e-12);
  out.ok = out.rms > 1e-4f;  // microfone desconectado → sinal plano
  return out;
}

}  // namespace acoustic
