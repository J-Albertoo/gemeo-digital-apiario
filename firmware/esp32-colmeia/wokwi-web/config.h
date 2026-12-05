// Configuração do nó-sensor. Valores podem ser sobrescritos por build_flags no platformio.ini.
#pragma once

#define FW_VERSION "1.0.0"

// ---------------- rede
#ifndef WIFI_SSID
#define WIFI_SSID "Wokwi-GUEST"  // rede aberta do simulador Wokwi (canal 6)
#endif
#ifndef WIFI_PASS
#define WIFI_PASS ""
#endif
#ifndef WIFI_CHANNEL
#define WIFI_CHANNEL 6
#endif

// ---------------- MQTT
// O gateway público do Wokwi só alcança a internet: usamos um broker público e o
// gêmeo local recebe os dados pela ponte  python -m twin.bridge  (ver README).
#ifndef MQTT_HOST
#define MQTT_HOST "broker.hivemq.com"
#endif
#ifndef MQTT_PORT
#define MQTT_PORT 1883
#endif
#define TOPIC_ROOT "apiario/v1"
// Em broker público, troque por um identificador único da sua turma/grupo!
#ifndef APIARY_ID
#define APIARY_ID "gemeo-apiario-demo"
#endif
#ifndef HIVE_ID
#define HIVE_ID "colmeia-esp32"
#endif

#ifndef PUBLISH_INTERVAL_S
#define PUBLISH_INTERVAL_S 900  // 15 min (proposta: leituras a cada 15–60 min)
#endif

// ---------------- pinos (ESP32 DevKit v1)
#define PIN_HX711_DT 16
#define PIN_HX711_SCK 17
#define PIN_ONEWIRE 4     // DS18B20 no centro do ninho
#define PIN_DHT 27        // DHT22 na melgueira
#define PIN_MIC 34        // microfone (ADC1_CH6 — ADC2 não funciona com Wi-Fi ligado)
#define PIN_GATE_A 32     // barreira IR externa
#define PIN_GATE_B 33     // barreira IR interna
#define PIN_FAN 26        // relé do ventilador
#define PIN_LED_GREEN 25
#define PIN_LED_YELLOW 14
#define PIN_LED_RED 13
#define PIN_BUTTON 18     // botão: toque curto = publicar agora · 3 s = tara
#define PIN_SDA 21        // I2C: MPU6050 (0x68) + OLED SSD1306 (0x3C)
#define PIN_SCL 22

// ---------------- calibração
// Wokwi HX711 tipo "50kg": leitura bruta 0–21000 para 0–50 kg  →  420 contagens/kg.
// Em campo, calibre com um peso conhecido e grave via comando {"cmd":"calib","kg":<peso em kg>}.
#ifndef HX711_COUNTS_PER_KG
#define HX711_COUNTS_PER_KG 420.0f
#endif

// ---------------- aquisição acústica (idêntica a simulator/sensors.py)
#define AUDIO_FS_HZ 2000
#define AUDIO_N 512
