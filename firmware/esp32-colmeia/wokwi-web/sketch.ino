// Versão para o editor web do Wokwi — GERADA por export_wokwi_web.py a partir de src/main.cpp.
// Não edite aqui: altere src/ e rode o script de novo.
#define SIMULATION 1
#define PUBLISH_INTERVAL_S 20
// =====================================================================================
//  Nó-sensor da colmeia — Gêmeo Digital de um Apiário
//  ESP32 + HX711 (peso) + DS18B20 (ninho) + DHT22 (melgueira) + microfone (FFT) +
//  MPU6050 (vibração/inclinação) + barreiras IR (tráfego) + relé do ventilador + OLED
//
//  Publica a telemetria v1 em   apiario/v1/<apiário>/<colmeia>/telemetry
//  Estado (LWT, retido) em      apiario/v1/<apiário>/<colmeia>/status
//  Recebe comandos em           apiario/v1/<apiário>/<colmeia>/cmd   e confirma em  .../ack
//
//  Comandos: fan{on} · tare · interval{s} · identify · reboot · calib{kg} · risk{level,...}
//  Autonomia na borda: sem conexão com o gêmeo e ninho > 36,5 °C, liga o ventilador sozinho.
// =====================================================================================
#include <Arduino.h>
#include <WiFi.h>
#include <Wire.h>
#include <time.h>
#include <Preferences.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <HX711.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <DHT.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

#include "config.h"
#include "acoustic.h"
#include "traffic.h"
#include "imu.h"
#include "jsonutil.h"

// ----------------------------------------------------------------------------- objetos
WiFiClient net;
PubSubClient mqtt(net);
Preferences prefs;
HX711 scale;
OneWire oneWire(PIN_ONEWIRE);
DallasTemperature ds18(&oneWire);
DHT dht(PIN_DHT, DHT22);
Adafruit_SSD1306 oled(128, 64, &Wire, -1);
bool oledOk = false;

// ----------------------------------------------------------------------------- estado
String topicBase, tTelemetry, tStatus, tCmd, tAck;
uint32_t seq = 0;
uint32_t intervalS = PUBLISH_INTERVAL_S;
float countsPerKg = HX711_COUNTS_PER_KG;
long scaleOffset = 0;
uint32_t lastPublish = 0;
bool publishNow = true;
bool fanOn = false;
bool fanAutonomous = false;
uint32_t identifyUntil = 0;
uint32_t lastMqttOk = 0;
uint32_t lastMqttTry = 0;

struct Reading {
  float weight = NAN, tBrood = NAN, tHive = NAN, rh = NAN, vib = NAN, tilt = NAN, inPm = NAN, outPm = NAN;
  AcousticFeatures snd;
} last;

String riskLevel = "--";  // nível calculado pelo gêmeo (sincronização gêmeo → dispositivo)
float risk[4] = {NAN, NAN, NAN, NAN};  // swarm, heat, food, queen

// ----------------------------------------------------------------------------- utilidades

static void setFan(bool on) {
  fanOn = on;
  digitalWrite(PIN_FAN, on ? HIGH : LOW);
}

static uint32_t epochNow() {
#ifdef SIMULATION
  return 0;  // no Wokwi o gêmeo pode estar em tempo acelerado: ele carimba a leitura
#else
  time_t t = time(nullptr);
  return t > 1600000000 ? (uint32_t)t : 0;
#endif
}

// ----------------------------------------------------------------------------- sensores
static void readSensors() {
  // peso
  if (scale.wait_ready_timeout(600)) {
    last.weight = (scale.read_average(5) - scaleOffset) / countsPerKg;
  } else {
    last.weight = NAN;
  }
  // temperatura do ninho (DS18B20 desconectado → -127 °C)
  ds18.requestTemperatures();
  float tb = ds18.getTempCByIndex(0);
  last.tBrood = (tb < -100 || tb > 84) ? NAN : tb;
  // melgueira
  last.tHive = dht.readTemperature();
  last.rh = dht.readHumidity();
  // vibração e inclinação
  float vib, tilt;
  if (imu::measure(vib, tilt)) { last.vib = vib; last.tilt = tilt; }
  else { last.vib = NAN; last.tilt = NAN; }
  // som
  acoustic::sample();
  last.snd = acoustic::analyze();
  // tráfego
  uint32_t rin, rout;
  traffic::take(last.inPm, last.outPm, rin, rout);
}

static void publishTelemetry() {
  readSensors();
  JsonDocument d;
  d["v"] = 1;
  d["hive"] = HIVE_ID;
  d["seq"] = ++seq;
  d["ts"] = epochNow();
  d["uptime_s"] = millis() / 1000;
  d["src"] = "esp32";
  setNum(d, "weight_kg", last.weight);
  setNum(d, "t_brood_c", last.tBrood);
  setNum(d, "t_hive_c", last.tHive, 10.0f);
  setNum(d, "rh_hive", last.rh, 10.0f);
  JsonObject s = d["sound"].to<JsonObject>();
  if (last.snd.ok) {
    setNum(s, "f_dom_hz", last.snd.f_dom_hz, 10.0f);
    setNum(s, "rms", last.snd.rms, 1000.0f);
    setNum(s, "piping_ratio", last.snd.piping_ratio, 1000.0f);
    JsonArray b = s["bands"].to<JsonArray>();
    for (int i = 0; i < 5; i++) b.add(roundf(last.snd.bands[i] * 1000.0f) / 1000.0f);
  }
  JsonObject v = d["vib"].to<JsonObject>();
  setNum(v, "rms_mg", last.vib);
  setNum(v, "tilt_deg", last.tilt);
  JsonObject t = d["traffic"].to<JsonObject>();
  setNum(t, "in_pm", last.inPm, 10.0f);
  setNum(t, "out_pm", last.outPm, 10.0f);
  d["fan"] = fanOn;
  d["rssi"] = WiFi.RSSI();

  char buf[768];
  size_t n = serializeJson(d, buf, sizeof(buf));
  bool ok = mqtt.connected() && mqtt.publish(tTelemetry.c_str(), (const uint8_t *)buf, n, false);
  Serial.printf("[telemetria #%lu] %s %s\n", (unsigned long)seq, ok ? "publicada" : "NÃO publicada (offline)", buf);
}

// ----------------------------------------------------------------------------- MQTT
static void publishStatus() {
  JsonDocument d;
  d["state"] = "online";
  d["online"] = true;
  d["hive"] = HIVE_ID;
  d["fw"] = FW_VERSION;
  d["ip"] = WiFi.localIP().toString();
  d["rssi"] = WiFi.RSSI();
  d["interval_s"] = intervalS;
  d["sensors"] = "hx711,ds18b20,dht22,mic,mpu6050,ir";
  char buf[256];
  size_t n = serializeJson(d, buf, sizeof(buf));
  mqtt.publish(tStatus.c_str(), (const uint8_t *)buf, n, true);
}

static void ack(const char *id, const char *cmd, bool ok, const String &detail = "") {
  if (!id || !*id) return;
  JsonDocument d;
  d["id"] = id;
  d["cmd"] = cmd;
  d["ok"] = ok;
  d["on"] = fanOn;
  if (detail.length()) d["detail"] = detail;
  char buf[256];
  size_t n = serializeJson(d, buf, sizeof(buf));
  mqtt.publish(tAck.c_str(), (const uint8_t *)buf, n, false);
}

static void doTare() {
  if (scale.wait_ready_timeout(1000)) {
    scaleOffset = scale.read_average(10);
    prefs.putLong("offset", scaleOffset);
  }
}

static void onMessage(char *topic, byte *payload, unsigned int len) {
  JsonDocument d;
  if (deserializeJson(d, payload, len)) return;
  const char *cmd = d["cmd"] | "";
  const char *id = d["id"] | "";
  Serial.printf("[cmd] %s\n", cmd);

  if (!strcmp(cmd, "fan")) {
    fanAutonomous = false;
    setFan(d["on"] | false);
    ack(id, cmd, true, fanOn ? "ventilador ligado" : "ventilador desligado");
  } else if (!strcmp(cmd, "tare")) {
    doTare();
    ack(id, cmd, true, String("offset=") + scaleOffset);
  } else if (!strcmp(cmd, "interval")) {
    uint32_t s = d["s"] | 0;
    bool ok = s >= 5 && s <= 3600;
    if (ok) { intervalS = s; prefs.putUInt("interval", s); publishStatus(); }
    ack(id, cmd, ok, String("intervalo=") + intervalS + " s");
  } else if (!strcmp(cmd, "identify")) {
    identifyUntil = millis() + 10000;
    ack(id, cmd, true, "piscando LEDs por 10 s");
  } else if (!strcmp(cmd, "calib")) {
    // coloque um peso conhecido (kg) sobre a balança vazia já tarada
    float kg = d["kg"] | 0.0f;
    bool ok = kg > 0.1f && scale.wait_ready_timeout(1000);
    if (ok) {
      countsPerKg = (scale.read_average(10) - scaleOffset) / kg;
      prefs.putFloat("k", countsPerKg);
    }
    ack(id, cmd, ok, String("k=") + countsPerKg);
  } else if (!strcmp(cmd, "reboot")) {
    ack(id, cmd, true, "reiniciando");
    mqtt.loop();
    delay(300);
    ESP.restart();
  } else if (!strcmp(cmd, "risk")) {
    // mensagem retida: o gêmeo informa o nível de risco calculado (sem ACK)
    riskLevel = String((const char *)(d["level"] | "--"));
    const char *k[4] = {"swarm", "heat", "food", "queen"};
    for (int i = 0; i < 4; i++) risk[i] = d[k[i]] | NAN;
  } else {
    ack(id, cmd, false, "comando desconhecido");
  }
}

static void ensureConnectivity() {
  if (WiFi.status() != WL_CONNECTED) return;  // o Wi-Fi reconecta sozinho (setAutoReconnect)
  if (mqtt.connected()) { lastMqttOk = millis(); return; }
  if (millis() - lastMqttTry < 3000) return;
  lastMqttTry = millis();
  String cid = String(HIVE_ID) + "-" + String((uint32_t)ESP.getEfuseMac(), HEX);
  const char *will = "{\"state\":\"offline\",\"online\":false}";
  Serial.printf("MQTT: conectando a %s:%d ... ", MQTT_HOST, MQTT_PORT);
  if (mqtt.connect(cid.c_str(), nullptr, nullptr, tStatus.c_str(), 1, true, will)) {
    Serial.println("ok");
    mqtt.subscribe(tCmd.c_str(), 1);
    publishStatus();
    lastMqttOk = millis();
    publishNow = true;
  } else {
    Serial.printf("falhou (rc=%d)\n", mqtt.state());
  }
}

// ----------------------------------------------------------------------------- borda
static void edgeAutonomy() {
  // sem gêmeo há mais de 2 intervalos: o nó decide sozinho (proteção térmica da cria)
  bool twinLost = millis() - lastMqttOk > 2000UL * intervalS;
  if (!twinLost) {
    if (fanAutonomous) { fanAutonomous = false; setFan(false); }
    return;
  }
  if (!isnan(last.tBrood) && last.tBrood > 36.5f && !fanOn) { fanAutonomous = true; setFan(true); }
  if (fanAutonomous && !isnan(last.tBrood) && last.tBrood < 35.0f) { fanAutonomous = false; setFan(false); }
}

static void updateLeds() {
  uint32_t ms = millis();
  bool blink = (ms / 400) % 2;
  bool g = false, y = false, r = false;
  if (ms < identifyUntil) {
    g = y = r = (ms / 150) % 2;
  } else if (!mqtt.connected()) {
    r = (ms / 1000) % 2;  // sem conexão: vermelho lento
  } else if (riskLevel == "critico") {
    r = blink;
  } else if (riskLevel == "alerta") {
    y = blink;
  } else if (riskLevel == "atencao") {
    y = true;
  } else {
    g = true;
  }
  digitalWrite(PIN_LED_GREEN, g);
  digitalWrite(PIN_LED_YELLOW, y);
  digitalWrite(PIN_LED_RED, r);
}

static void drawOled() {
  if (!oledOk) return;
  oled.clearDisplay();
  oled.setTextColor(SSD1306_WHITE);
  oled.setTextSize(1);
  oled.setCursor(0, 0);
  oled.printf("%s %s", HIVE_ID, mqtt.connected() ? "MQTT" : (WiFi.isConnected() ? "WiFi" : "----"));
  oled.drawFastHLine(0, 9, 128, SSD1306_WHITE);
  oled.setCursor(0, 12);
  oled.printf("Peso  %6.2f kg\n", last.weight);
  oled.printf("Ninho %5.1f C  %s\n", last.tBrood, fanOn ? (fanAutonomous ? "VENT*" : "VENT") : "");
  oled.printf("Melg. %5.1f C %3.0f%%\n", last.tHive, last.rh);
  oled.printf("Som %3.0fHz pip %.2f\n", last.snd.f_dom_hz, last.snd.piping_ratio);
  oled.printf("IR  in %3.0f out %3.0f/m\n", last.inPm, last.outPm);
  oled.printf("Gemeo: %s", riskLevel.c_str());
  oled.display();
}

// ----------------------------------------------------------------------------- botão
static void handleButton() {
  static uint32_t downAt = 0;
  static bool wasDown = false, longDone = false;
  bool down = digitalRead(PIN_BUTTON) == LOW;
  if (down && !wasDown) { downAt = millis(); longDone = false; }
  if (down && !longDone && millis() - downAt > 3000) {
    longDone = true;
    doTare();
    Serial.println("[botão] tara");
  }
  if (!down && wasDown && !longDone && millis() - downAt > 40) {
    publishNow = true;
    Serial.println("[botão] publicar agora");
  }
  wasDown = down;
}

// ----------------------------------------------------------------------------- setup/loop
void setup() {
  Serial.begin(115200);
  delay(100);
  Serial.printf("\n== Gêmeo Digital do Apiário — nó %s (fw %s) ==\n", HIVE_ID, FW_VERSION);

  pinMode(PIN_FAN, OUTPUT);
  pinMode(PIN_LED_GREEN, OUTPUT);
  pinMode(PIN_LED_YELLOW, OUTPUT);
  pinMode(PIN_LED_RED, OUTPUT);
  pinMode(PIN_BUTTON, INPUT_PULLUP);
  setFan(false);

  prefs.begin("colmeia", false);
  intervalS = prefs.getUInt("interval", PUBLISH_INTERVAL_S);
  countsPerKg = prefs.getFloat("k", HX711_COUNTS_PER_KG);
  scaleOffset = prefs.getLong("offset", 0);

  topicBase = String(TOPIC_ROOT) + "/" + APIARY_ID + "/" + HIVE_ID;
  tTelemetry = topicBase + "/telemetry";
  tStatus = topicBase + "/status";
  tCmd = topicBase + "/cmd";
  tAck = topicBase + "/ack";

  Wire.begin(PIN_SDA, PIN_SCL);
  oledOk = oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  if (oledOk) {
    oled.clearDisplay();
    oled.setTextColor(SSD1306_WHITE);
    oled.setCursor(0, 0);
    oled.println("Gemeo Digital");
    oled.println("do Apiario");
    oled.println();
    oled.println("iniciando sensores...");
    oled.display();
  }
  scale.begin(PIN_HX711_DT, PIN_HX711_SCK);
  ds18.begin();
  ds18.setResolution(12);
  dht.begin();
  Serial.printf("MPU6050: %s\n", imu::begin() ? "ok" : "ausente");
  acoustic::begin();
  traffic::begin();

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS, WIFI_CHANNEL);
  Serial.print("Wi-Fi: conectando");
  for (int i = 0; i < 60 && WiFi.status() != WL_CONNECTED; i++) { delay(250); Serial.print('.'); }
  Serial.printf(" %s\n", WiFi.isConnected() ? WiFi.localIP().toString().c_str() : "sem rede (segue tentando)");
#ifndef SIMULATION
  configTime(0, 0, "pool.ntp.org", "time.google.com");
#endif
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(1024);
  mqtt.setKeepAlive(60);
  mqtt.setCallback(onMessage);
  lastMqttOk = millis();
}

void loop() {
  ensureConnectivity();
  mqtt.loop();
  handleButton();
  updateLeds();

  static uint32_t lastDraw = 0;
  if (millis() - lastDraw > 1000) { lastDraw = millis(); drawOled(); }

  if (publishNow || millis() - lastPublish >= intervalS * 1000UL) {
    publishNow = false;
    lastPublish = millis();
    publishTelemetry();
    edgeAutonomy();
    drawOled();
  }
  delay(5);
}
