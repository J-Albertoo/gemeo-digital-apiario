// Chip customizado do Wokwi: "contador de abelhas" com duas barreiras infravermelhas (A externa,
// B interna) num túnel da entrada. Cada abelha que passa interrompe os feixes em sequência
// (G = GAP_MS):
//   entrando:  A↑ (0)  B↑ (G)  A↓ (2G)  B↓ (3G)
//   saindo:    B↑ (0)  A↑ (G)  B↓ (2G)  A↓ (3G)
// As chegadas seguem um processo de Poisson com as taxas (abelhas/min) ajustadas nos sliders.
// Abelhas que chegam com o túnel ocupado esperam numa fila, então a taxa média é preservada.
// O firmware (src/traffic.h) descobre o sentido pela ordem das bordas de subida; o intervalo de
// 20 ms entre os feixes fica bem acima da latência de interrupção do ESP32, inclusive durante a
// inicialização do Wi-Fi.
#include "wokwi-api.h"
#include <stdlib.h>

#define TICK_US 1000  // 1 ms
#define GAP_MS 20     // tempo entre bordas consecutivas de uma mesma passagem
#define QUEUE_MAX 50

typedef struct {
  pin_t a, b;
  uint32_t a_in, a_out;
  int phase;        // -1 = túnel livre; 0..3G = ms desde o início da passagem
  int inbound;      // sentido da passagem atual
  uint32_t queue_in, queue_out;
  uint32_t rng;
} chip_t;

// xorshift32 com multiplicação final (xorshift*): um LCG simples gerava chegadas correlacionadas
// entre os dois sentidos (a soma ficava certa, mas a divisão entrada/saída oscilava).
static float urand(chip_t *c) {
  uint32_t x = c->rng;
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  c->rng = x;
  return ((x * 0x9E3779B1u) >> 8) / 16777216.0f;
}

static void on_tick(void *user_data) {
  chip_t *c = (chip_t *)user_data;
  float pin_ = attr_read_float(c->a_in) / 60000.0f;  // prob. de chegada por ms
  float pout = attr_read_float(c->a_out) / 60000.0f;
  float u = urand(c);
  if (u < pin_) { if (c->queue_in < QUEUE_MAX) c->queue_in++; }
  else if (u < pin_ + pout) { if (c->queue_out < QUEUE_MAX) c->queue_out++; }

  if (c->phase < 0) {
    if (!c->queue_in && !c->queue_out) return;
    if (c->queue_in && (!c->queue_out || urand(c) < 0.5f)) { c->inbound = 1; c->queue_in--; }
    else { c->inbound = 0; c->queue_out--; }
    c->phase = 0;
  }
  pin_t first = c->inbound ? c->a : c->b;
  pin_t second = c->inbound ? c->b : c->a;
  switch (c->phase) {
    case 0: pin_write(first, HIGH); break;
    case GAP_MS: pin_write(second, HIGH); break;
    case 2 * GAP_MS: pin_write(first, LOW); break;
    case 3 * GAP_MS: pin_write(second, LOW); c->phase = -2; break;  // vira -1 abaixo
  }
  c->phase++;
}

void chip_init(void) {
  chip_t *c = malloc(sizeof(chip_t));
  c->a = pin_init("A", OUTPUT_LOW);
  c->b = pin_init("B", OUTPUT_LOW);
  c->a_in = attr_init_float("inRate", 40.0f);
  c->a_out = attr_init_float("outRate", 44.0f);
  c->phase = -1;
  c->inbound = 1;
  c->queue_in = 0;
  c->queue_out = 0;
  c->rng = 987654321u;
  const timer_config_t cfg = {.user_data = c, .callback = on_tick};
  timer_t tm = timer_init(&cfg);
  timer_start(tm, TICK_US, true);
}
