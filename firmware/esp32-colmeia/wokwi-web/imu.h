// MPU6050 por registradores (I2C 0x68): vibração RMS (mg) e inclinação da colmeia (graus).
// Vibração = desvio-padrão do módulo da aceleração em ~1 s a 200 Hz.
// Inclinação = ângulo entre a gravidade medida e o eixo Z do sensor (tombamento/furto).
#pragma once
#include <Arduino.h>
#include <Wire.h>

namespace imu {

static const uint8_t ADDR = 0x68;
static bool present = false;

inline bool begin() {
  Wire.beginTransmission(ADDR);
  Wire.write(0x6B);  // PWR_MGMT_1
  Wire.write(0x00);  // acorda o sensor
  present = Wire.endTransmission() == 0;
  if (present) {
    Wire.beginTransmission(ADDR);
    Wire.write(0x1C);  // ACCEL_CONFIG
    Wire.write(0x00);  // ±2 g
    Wire.endTransmission();
  }
  return present;
}

inline bool readAccel(float &ax, float &ay, float &az) {
  Wire.beginTransmission(ADDR);
  Wire.write(0x3B);  // ACCEL_XOUT_H
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(ADDR, (uint8_t)6) != 6) return false;
  int16_t x = (Wire.read() << 8) | Wire.read();
  int16_t y = (Wire.read() << 8) | Wire.read();
  int16_t z = (Wire.read() << 8) | Wire.read();
  ax = x / 16384.0f;
  ay = y / 16384.0f;
  az = z / 16384.0f;
  return true;
}

inline bool measure(float &vibRmsMg, float &tiltDeg, int n = 200) {
  if (!present) return false;
  double s = 0, s2 = 0, sx = 0, sy = 0, sz = 0;
  int ok = 0;
  for (int i = 0; i < n; i++) {
    float ax, ay, az;
    if (readAccel(ax, ay, az)) {
      double m = sqrt(ax * ax + ay * ay + az * az);
      s += m;
      s2 += m * m;
      sx += ax;
      sy += ay;
      sz += az;
      ok++;
    }
    delay(5);
  }
  if (ok < n / 2) return false;
  double mean = s / ok;
  double var = s2 / ok - mean * mean;
  vibRmsMg = sqrt(var > 0 ? var : 0) * 1000.0;
  double gx = sx / ok, gy = sy / ok, gz = sz / ok;
  double g = sqrt(gx * gx + gy * gy + gz * gz);
  tiltDeg = g > 0.1 ? acos(constrain(fabs(gz) / g, 0.0, 1.0)) * 180.0 / PI : NAN;
  return true;
}

}  // namespace imu
