// Utilitários de JSON da telemetria.
// Fica num header (e não no main.cpp) porque o editor web do Wokwi trata o código como
// sketch .ino, e o pré-processador do Arduino gera protótipos inválidos para funções template.
#pragma once
#include <Arduino.h>
#include <ArduinoJson.h>

// Grava v arredondado em obj[key]; NaN/inf viram null (sensor ausente ou leitura inválida).
template <typename T>
static void setNum(T &obj, const char *key, float v, float scale = 100.0f) {
  if (isnan(v) || isinf(v)) obj[key] = nullptr;
  else obj[key] = roundf(v * scale) / scale;
}
