// Contador de tráfego na entrada com DUAS barreiras infravermelhas por túnel:
//   A (externa) e B (interna). A ordem em que os feixes são interrompidos dá o sentido:
//   entrada:  A↑ … B↑ (com A ainda bloqueado)   → conta "in" na subida de B
//   saída:    B↑ … A↑ (com B ainda bloqueado)   → conta "out" na subida de A
// Contagem por interrupção (não perde abelhas enquanto o laço principal faz a FFT).
#pragma once
#include <Arduino.h>
#include "config.h"

namespace traffic {

static volatile uint32_t nIn = 0, nOut = 0;
static uint32_t windowStart = 0;

static void IRAM_ATTR onA() {
  if (digitalRead(PIN_GATE_B)) nOut++;
}
static void IRAM_ATTR onB() {
  if (digitalRead(PIN_GATE_A)) nIn++;
}

inline void begin() {
  pinMode(PIN_GATE_A, INPUT_PULLDOWN);
  pinMode(PIN_GATE_B, INPUT_PULLDOWN);
  attachInterrupt(digitalPinToInterrupt(PIN_GATE_A), onA, RISING);
  attachInterrupt(digitalPinToInterrupt(PIN_GATE_B), onB, RISING);
  windowStart = millis();
}

// Abelhas/min (entrando e saindo) desde a última chamada; zera a janela.
inline void take(float &inPm, float &outPm, uint32_t &rawIn, uint32_t &rawOut) {
  noInterrupts();
  rawIn = nIn;
  rawOut = nOut;
  nIn = 0;
  nOut = 0;
  interrupts();
  uint32_t now = millis();
  uint32_t dt = now - windowStart;
  float minutes = (dt < 1000 ? 1000 : dt) / 60000.0f;
  windowStart = now;
  inPm = rawIn / minutes;
  outPm = rawOut / minutes;
}

}  // namespace traffic
