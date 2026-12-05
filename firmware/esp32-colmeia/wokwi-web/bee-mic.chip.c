// Chip customizado do Wokwi: "microfone da colmeia".
// Gera no pino OUT a tensão analógica do som da colônia, com o MESMO modelo de sinal do
// simulador Python (simulator/sensors.py::synth_audio):
//   zumbido f0 com harmônicos (1 ; 0,30 ; 0,12) + tom de piping (~450 Hz, rainhas antes do
//   enxame) + ruído branco.  Saída = 1,65 V ± 1,2 V·sinal  (meio da escala do ADC do ESP32).
// Controles (sliders no simulador): frequência do zumbido, intensidade, piping e ruído.
#include "wokwi-api.h"
#include <math.h>
#include <stdlib.h>

#define TWO_PI 6.28318530718
#define UPDATE_US 250  // 4 kHz: 2x a taxa de amostragem do ESP32 (2 kHz), custo baixo no simulador

typedef struct {
  pin_t out;
  uint32_t a_f0, a_hum, a_pipe, a_noise;
  uint32_t rng;
} chip_t;

static float frand(chip_t *c) {  // ruído uniforme [-1, 1] (xorshift*)
  uint32_t x = c->rng;
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  c->rng = x;
  return ((x * 0x9E3779B1u) >> 16) / 32768.0f - 1.0f;
}

static void on_timer(void *user_data) {
  chip_t *c = (chip_t *)user_data;
  double t = get_sim_nanos() * 1e-9;
  float f0 = attr_read_float(c->a_f0);
  float hum = attr_read_float(c->a_hum);
  float pipe = attr_read_float(c->a_pipe);
  float noise = attr_read_float(c->a_noise);
  // o piping real varia lentamente entre ~410 e ~490 Hz
  double fp = 450.0 + 25.0 * sin(TWO_PI * 0.2 * t);
  double x = hum * (sin(TWO_PI * f0 * t) + 0.30 * sin(TWO_PI * 2 * f0 * t + 0.7) +
                    0.12 * sin(TWO_PI * 3 * f0 * t + 1.9));
  x += pipe * sin(TWO_PI * fp * t);
  // ruído ~gaussiano (soma de 3 uniformes)
  x += noise * 0.58 * (frand(c) + frand(c) + frand(c));
  double v = 1.65 + 1.2 * x;
  if (v < 0) v = 0;
  if (v > 3.3) v = 3.3;
  pin_dac_write(c->out, (float)v);
}

void chip_init(void) {
  chip_t *c = malloc(sizeof(chip_t));
  c->out = pin_init("OUT", ANALOG);
  c->a_f0 = attr_init_float("humHz", 240.0f);
  c->a_hum = attr_init_float("hum", 0.35f);
  c->a_pipe = attr_init_float("piping", 0.02f);
  c->a_noise = attr_init_float("noise", 0.05f);
  c->rng = 12345u;
  const timer_config_t cfg = {.user_data = c, .callback = on_timer};
  timer_t tm = timer_init(&cfg);
  timer_start(tm, UPDATE_US, true);
}
