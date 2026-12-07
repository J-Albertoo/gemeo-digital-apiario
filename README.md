# 🐝 Gêmeo Digital de um Apiário

**Monitoramento preditivo de estresse e risco de enxameação em colônias de *Apis mellifera***: ESP32 + MQTT + modelo híbrido (física + aprendizado de máquina) + painel web.

Projeto da disciplina de IoT. Equipe: **João Alberto Bezerra de Albuquerque, Alexandre Pedroza, Anderson Rigonatto e Guilherme Carvalho**. A proposta e os slides de andamento estão em [`docs/`](docs/).

> **Em uma frase:** cada colmeia tem um nó ESP32 com balança, termômetros, microfone, acelerômetro e contador de abelhas. O gêmeo digital recebe as leituras por MQTT, mantém uma réplica do estado da colônia, combina um modelo físico de termorregulação com *gradient boosting* e avisa **com mais de 24 h de antecedência** quando há risco de enxameação, estresse térmico ou alimentar. Também detecta orfandade e devolve comandos ao campo, como ligar a ventilação.

### Resultados

| O que | Resultado |
|---|---|
| Critério do projeto (TPR ≥ 80% com ≥ 24 h de antecedência) | **atendido** nos três riscos antecipáveis, em teste independente com 40 apiários e 289 colmeias |
| Risco de enxameação | **100%** dos 82 eventos avisados com ≥ 24 h · antecedência mediana **96 h** · 0,014 falso alarme por colmeia·semana |
| Estresse térmico | **96%** de 134 eventos · mediana **48 h** · 0,058 falso alarme por colmeia·semana |
| Estresse alimentar | **91%** de 66 eventos · mediana **148 h** · 0,022 falso alarme por colmeia·semana |
| Orfandade (só detecção) | 100% dos 32 eventos detectados em até 72 h · atraso mediano 32 h |
| Fidelidade do gêmeo | temperatura do ninho com erro médio de **0,16 °C**; reserva de mel estimada só pelo peso com erro médio de **2,0 kg** |
| ESP32 no Wokwi | compila e roda no editor web; publica telemetria real no MQTT; o comando do painel chega ao ESP32 e o ACK volta; a cada push, o Wokwi CI simula o nó e exige um publish bem-sucedido |
| Qualidade | 17 testes automatizados, lint (ruff) e CI no GitHub Actions (Python, firmware, chips WASM) |

Detalhes, ablação e validação cruzada em [Validação](#validação) e em [`docs/validacao.md`](docs/validacao.md).

---

## Sumário

1. [Arquitetura](#arquitetura)
2. [Como rodar (1 comando)](#como-rodar)
3. [ESP32 no Wokwi](#esp32-no-wokwi)
4. [Painel web](#painel-web)
5. [Sensores, tópicos e payload](#sensores-tópicos-e-payload)
6. [O gêmeo: física + dados](#o-gêmeo-física--dados)
7. [Validação](#validação)
8. [Estrutura do repositório](#estrutura-do-repositório)
9. [Testes e CI](#testes-e-ci)
10. [Limitações e próximos passos](#limitações-e-próximos-passos)
11. [Referências](#referências)

---

## Arquitetura

```mermaid
flowchart LR
  subgraph Campo["Camada física / borda"]
    ESP["ESP32 (Wokwi)<br/>HX711 · DS18B20 · DHT22<br/>microfone+FFT · MPU6050 · IR"]
    VIRT["Colmeias virtuais<br/>simulator/world.py"]
    WX["Open-Meteo<br/>clima + previsão"]
  end
  subgraph Transporte
    PUB[("broker público<br/>broker.hivemq.com")]
    BRK[("broker MQTT local<br/>Mosquitto / amqtt")]
  end
  subgraph Gemeo["Gêmeo digital (twin/)"]
    ING["ingestão + validação<br/>(pydantic)"]
    EST["estado por colmeia<br/>+ SQLite"]
    FIS["modelo físico<br/>calibrado online"]
    ML["gradient boosting<br/>+ regras"]
    ALR["alertas + histerese<br/>ventilação automática"]
  end
  UI["Painel web<br/>FastAPI + WebSocket + ECharts"]

  ESP -- "telemetry / status (LWT)" --> PUB
  PUB <-- "ponte (twin.bridge)" --> BRK
  VIRT -- "mesmo payload v1" --> BRK
  BRK --> ING --> EST --> FIS --> ALR
  EST --> ML --> ALR
  WX --> FIS
  ALR -- "cmd (fan, tare…)" --> BRK
  BRK -- "cmd" --> PUB -- "cmd" --> ESP
  EST <--> UI
  ALR --> UI
```

- **Camada física.** O nó ESP32 lê todos os sensores a cada 15 min (20 s na simulação) e publica um JSON (payload v1). O status vai em mensagem retida, com "última vontade" (LWT) para detectar queda. O nó recebe comandos e confirma cada um com ACK. Sem conexão com o gêmeo, ele **liga a ventilação sozinho** se o ninho passar de 36,5 °C (autonomia na borda).
- **Colmeias virtuais.** Quando não há colmeias reais, um simulador físico-biológico publica exatamente o mesmo protocolo para 6 a 8 colmeias, com relógio acelerado (até 3600×), clima, previsão do tempo e eventos (enxame, onda de calor, escassez, perda de rainha) que podem ser injetados pelo painel.
- **Gêmeo.**
  - Valida cada mensagem e mantém janelas de 6 h, 24 h e 72 h de features.
  - Calibra online o modelo térmico da colmeia (força da colônia e sombreamento).
  - Projeta a temperatura do ninho nas próximas 48 h com a previsão do tempo e a reserva de mel nos próximos 7 dias.
  - Funde física, regras e *gradient boosting* em quatro riscos.
  - Abre e fecha alertas com histerese, explica cada alerta (quais sinais fugiram do normal) e pode comandar o ventilador em malha fechada.
- **Painel.** Mostra visão do apiário, gêmeo animado de cada colmeia, alertas, laboratório de eventos, validação e arquitetura. Tudo é atualizado ao vivo por WebSocket.

## Como rodar

Requisitos: Python 3.11+ (testado em 3.12). Docker é opcional.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Linux/macOS: source .venv/bin/activate
pip install -e ".[broker,dev]"

python scripts/run_demo.py
```

Abra **http://localhost:8000**. O script sobe um broker MQTT embutido, o gêmeo (API e painel) e o mundo simulado com 6 colmeias. O mundo publica 4 dias de histórico em segundos e depois anda a 900× (1 s real = 15 min simulados).

O cenário de demonstração tem três situações programadas:

| Colmeia | O que acontece | O que o gêmeo deve mostrar |
|---|---|---|
| `colmeia-01` (forte, populosa) | pré-enxameação, com saída do enxame no 4º dia | risco de enxameação subindo dias antes; *piping* de 400–500 Hz; queda de 1,5–3 kg na decolagem |
| `colmeia-02` (sem sombra) | onda de calor entre o 3º e o 6º dia (+9,5 °C) | projeção do ninho cruzando 36 °C nas 48 h seguintes; alerta de estresse térmico antes do evento; ventilação automática |
| `colmeia-03` (fraca, pouca reserva) | escassez de néctar | reserva estimada caindo em direção a 3 kg; contagem de "dias até o nível crítico" |

Opções úteis:

```bash
python scripts/run_demo.py --hives 8 --speed 1800      # mais colmeias, mais rápido
python scripts/run_demo.py --esp32 --no-world          # só o ESP32 do Wokwi (tempo real)
python scripts/run_demo.py --esp32 --speed 60          # ESP32 do Wokwi junto das colmeias virtuais
python scripts/run_demo.py --keep-db                   # mantém o histórico entre execuções
```

### Com Docker

```bash
docker compose up --build        # Mosquitto + gêmeo + mundo simulado → http://localhost:8000
```

O [`infra/mosquitto.conf`](infra/mosquitto.conf) já traz a ponte (*bridge*) para o broker público usado pelo ESP32 do Wokwi.

### Regerar dados, modelo e validação

```bash
python -m simulator.dataset --apiaries 24 --days 120 --seed 1 --out data/synthetic/train --workers 4
python -m simulator.dataset --apiaries 16 --days 120 --seed 2 --out data/synthetic/test  --workers 4
python -m simulator.dataset --apiaries 24 --days 120 --seed 3 --out data/synthetic/test3 --workers 4
python -m models.train    --data data/synthetic/train                          # CV agrupada + treino final
python -m models.evaluate --data data/synthetic/test data/synthetic/test3      # docs/validacao.md + JSON do painel
```

O modelo treinado já vem versionado em `models/artifacts/model.joblib`, então o painel funciona sem esta etapa.

## ESP32 no Wokwi

O firmware fica em [`firmware/esp32-colmeia/`](firmware/esp32-colmeia/). É um projeto PlatformIO para Arduino com o circuito completo do Wokwi.

| Peça | Papel |
|---|---|
| ESP32 DevKit | nó-sensor da colmeia |
| HX711 + célula de 50 kg | peso: néctar, reserva, saída do enxame |
| DS18B20 (+4,7 kΩ) | temperatura do centro do ninho |
| DHT22 | temperatura e umidade da melgueira |
| **chip customizado `bee-mic`** | microfone: gera o zumbido da colônia e o *piping* (400–500 Hz), com controles deslizantes |
| MPU6050 | vibração e inclinação (tombamento ou furto) |
| **chip customizado `bee-gate`** | duas barreiras IR no túnel de entrada; o sentido sai da ordem dos feixes; taxas ajustáveis |
| relé + LED azul | ventilador |
| LEDs verde, amarelo e vermelho | nível de risco calculado **pelo gêmeo** (sincronização bidirecional) |
| OLED SSD1306 | leituras locais e nível de risco |
| botão | toque curto publica na hora; 3 s fazem a tara |

O microfone é amostrado a 2 kHz e passa por uma FFT de 512 pontos com janela Hann, **o mesmo algoritmo** de `simulator/sensors.py`. Assim, as features acústicas do ESP32 e das colmeias virtuais são comparáveis.

**Opção A: editor web (mais fácil, gratuito).**

1. Crie um projeto ESP32 em <https://wokwi.com/projects/new/esp32>.
2. Copie para lá todos os arquivos de [`firmware/esp32-colmeia/wokwi-web/`](firmware/esp32-colmeia/wokwi-web/): `sketch.ino`, `diagram.json`, `libraries.txt`, os `.h` e os `bee-*.chip.c`/`.chip.json`. Essa pasta é gerada por `python export_wokwi_web.py` a partir do mesmo código de `src/`.
   Para criar cada arquivo, use a seta ao lado das abas → *New file...*. O `libraries.txt` aparece quando você abre o *Library Manager* e adiciona uma biblioteca; depois é só colar o conteúdo do nosso.
3. Em `config.h`, troque `APIARY_ID` por um nome único do seu grupo, porque o broker é público.
4. Dê *play* (a fila gratuita de compilação leva cerca de 1 min) e clique na balança (HX711) para colocar ~45 kg. Mexa nos controles do microfone e do contador de abelhas. Com a máquina ocupada, a simulação roda mais devagar que o tempo real; o indicador de velocidade fica no canto do simulador.

Saída serial de uma execução real no editor web (o comando `fan` foi enviado pelo MQTT e o ESP32 respondeu com ACK `{"id":"probe-1","cmd":"fan","ok":true,"on":true,"detail":"ventilador ligado"}`):

```text
== Gêmeo Digital do Apiário — nó colmeia-esp32 (fw 1.0.0) ==
MPU6050: ok
Wi-Fi: conectando.......... 
MQTT: conectando a broker.hivemq.com:1883 ... ok
[telemetria #2] publicada {"v":1,"hive":"colmeia-esp32","seq":2,"ts":0,"uptime_s":23,"src":"esp32","weight_kg":0,
  "t_brood_c":34.5,"t_hive_c":31,"rh_hive":58,"sound":{"f_dom_hz":239.7,"rms":0.125,"piping_ratio":0.086,
  "bands":[0.003,0.916,0.001,0.079,0.001]},"vib":{"rms_mg":0,"tilt_deg":0},"traffic":{"in_pm":36.4,"out_pm":36.4},
  "fan":false,"rssi":-88}
[cmd] fan
```

O zumbido medido pela FFT (239,7 Hz) bate com o valor do controle do chip `bee-mic` (240 Hz). O peso aparece como 0 até você clicar no HX711 e escolher a carga.

**Opção B: VS Code + extensão Wokwi.**

```bash
cd firmware/esp32-colmeia
pio run                      # compila (gera .pio/build/esp32dev/firmware.bin)
python chips/build.py        # (opcional) recompila os chips C → WASM com o Zig do PyPI
```

Depois abra `diagram.json` no VS Code e rode **Wokwi: Start Simulator**. O `wokwi.toml` aponta para o firmware e para os chips já compilados em `chips/*.wasm`.

**Conectando ao gêmeo.** O gateway gratuito do Wokwi só alcança a internet, então o ESP32 publica em `broker.hivemq.com`. A ponte traz as mensagens para o broker local e leva os comandos de volta:

```bash
python scripts/run_demo.py --esp32 --no-world --remote-apiary <seu APIARY_ID>
# ou, com o broker já rodando:  python -m twin.bridge --remote-apiary <seu APIARY_ID>
```

A `colmeia-esp32` aparece no painel ao lado das virtuais (com origem "esp32"). Os botões **Ventilador**, **Tara** e **Identificar** do painel acionam o relé, a balança e os LEDs do circuito no Wokwi, e a confirmação (ACK) volta para o painel.

## Painel web

| Aba | Conteúdo |
|---|---|
| **Apiário** | indicadores do apiário; um favo com cada colmeia (peso, ninho, tráfego, barras de risco); previsão do tempo; alertas abertos |
| **Colmeia** | gêmeo animado em SVG (nível de mel, cor do ninho por temperatura, ventilador girando, anéis de som e abelhas na entrada); comandos com ACK; leituras; riscos explicados; gráficos de peso, temperatura medida × modelo físico, projeção de 48 h, reserva e dias até o nível crítico, espectrograma por bandas, *piping*, tráfego, umidade e histórico de risco; diário do apicultor; exportação CSV |
| **Alertas** | tabela filtrável e reconhecimento de alertas |
| **Laboratório** | velocidade e pausa do mundo simulado; injeção de eventos; linha do tempo de eventos reais × alertas do gêmeo, com a antecedência medida |
| **Validação** | critério do projeto, ablação (regras × ML × híbrido), antecedência de cada evento, validação cruzada e margem de erro do gêmeo |
| **Arquitetura** | diagrama, tópicos MQTT, payload e sensores |

## Sensores, tópicos e payload

Raiz dos tópicos: `apiario/v1/<apiário>/<colmeia>/…`

| Tópico | Direção | QoS | Retido | Conteúdo |
|---|---|---|---|---|
| `…/telemetry` | nó → gêmeo | 1 | não | leitura completa (abaixo) |
| `…/status` | nó → gêmeo | 1 | sim | `online`, ou `offline` via LWT |
| `…/cmd` | gêmeo → nó | 1 | só `risk` | `fan{on}`, `tare`, `interval{s}`, `identify`, `reboot`, `calib{kg}`, `risk{level}` |
| `…/ack` | nó → gêmeo | 1 | não | `{id, cmd, ok, detail}` |
| `…/_world/{clock,weather,truth,events,control}` | simulador ⇄ gêmeo | 0/1 | não | só no modo laboratório |

```json
{
  "v": 1, "hive": "colmeia-esp32", "seq": 42, "ts": 1733400000, "uptime_s": 420, "src": "esp32",
  "weight_kg": 47.31, "t_brood_c": 34.56, "t_hive_c": 31.2, "rh_hive": 58.4,
  "sound": {"f_dom_hz": 236.7, "rms": 0.12, "piping_ratio": 0.08, "bands": [0.08, 0.41, 0.27, 0.15, 0.09]},
  "vib": {"rms_mg": 9.4, "tilt_deg": 1.1},
  "traffic": {"in_pm": 41.0, "out_pm": 44.0},
  "fan": false, "rssi": -61
}
```

`ts = 0` faz o gêmeo carimbar a leitura com o próprio relógio. É o que o firmware faz em simulação, porque o mundo pode estar em tempo acelerado. Em campo, o firmware usa NTP. Valores fora da faixa física (DS18B20 desconectado = −127 °C, por exemplo) viram falhas de sensor no painel.

## O gêmeo: física + dados

1. **Modelo físico** ([`models/physics.py`](models/physics.py)).
   - A colônia regula o ninho em 34,5 °C dentro de uma capacidade de aquecer (∝ √força) e de resfriar (∝ força^0,7 × água).
   - A temperatura passiva da caixa depende do ar, do sol e do sombreamento.
   - A força e a sombra de cada colmeia são **calibradas online** a cada 24 h, numa janela de 72 h, com *prior* de tráfego.
   - Com isso o gêmeo projeta a temperatura do ninho nas próximas 48 h usando a previsão do tempo.
2. **Features** ([`models/features.py`](models/features.py)): 60 sinais.
   - Peso: Δ24 h, tendência de 3 dias, amplitude diária, quedas bruscas.
   - Reserva estimada e dias até 3 kg.
   - Temperatura: máximo de 6 h, estabilidade, erro contra o modelo físico.
   - Acústica: frequência dominante, bandas, *piping* e rajadas.
   - Tráfego, vibração, clima e previsão, manejo recente.
3. **Riscos** ([`models/hybrid.py`](models/hybrid.py)).
   - Para cada risco há um `HistGradientBoostingClassifier` e um escore de regras da literatura ([`models/rules.py`](models/rules.py)).
   - A **fusão** (só ML, só regras, máximo ou média) e o **limiar** são escolhidos por **validação cruzada agrupada por apiário**, sobre métricas *por evento*: TPR com ≥ 24 h de antecedência, penalizando falsos alarmes.
4. **Alertas** ([`twin/state.py`](twin/state.py)).
   - Histerese (2 avaliações para abrir, 6 para fechar) e severidade.
   - Explicação por z-score em relação a colmeias normais.
   - Ação recomendada e ventilação automática opcional.

## Validação

A validação segue o critério da proposta: **TPR ≥ 80% com antecedência ≥ 24 h** sobre um conjunto rotulado. Os rótulos vêm do estado oculto do simulador (por exemplo, a reserva cruzou 3 kg ou o ninho passou de 36 °C por 1 h), nunca dos alertas do gêmeo.

**Protocolo.**

1. Treino: 24 apiários, 170 colmeias, 120 dias cada, semente 1.
2. Fusão (só ML, só regras, máximo ou média) e limiar de cada risco escolhidos por **validação cruzada agrupada por apiário** (5 dobras, predições *out-of-fold*), com métricas **por evento**: um evento conta como avisado se houve alerta entre 24 h e 10 dias antes dele.
3. Teste: 40 apiários e 289 colmeias de sementes diferentes (2 e 3), nunca vistos no treino nem na escolha dos limiares.

| Risco | Fusão | Eventos | TPR@24h | Antecedência mediana | Falsos alarmes / colmeia·semana |
|---|---|---|---|---|---|
| Risco de enxameação | média | 82 | **100%** ✅ | 96 h | 0,014 |
| Estresse térmico | máximo | 134 | **96%** ✅ | 48 h | 0,058 |
| Estresse alimentar | média | 66 | **91%** ✅ | 148 h | 0,022 |

**Ablação (TPR@24h no teste).** Cada parte cobre uma fraqueza da outra:

| Risco | Só regras/física | Só ML | Híbrido |
|---|---|---|---|
| Risco de enxameação | 65% | 100% | 100% |
| Estresse térmico | 96% | 81% | 96% |
| Estresse alimentar | 95% (com 5× mais falsos alarmes: 0,116) | 85% | 91% |

- A física e as regras sozinhas perdem 35% das enxameações.
- O ML sozinho perde parte das ondas de calor, que precisam do modelo térmico e da previsão do tempo.
- No estresse alimentar, o híbrido troca 4 pontos de TPR por 5 vezes menos falsos alarmes.

![Antecedência do primeiro alerta](docs/img/validacao_antecedencia.png)

No estresse alimentar, a barra perto de 240 h é o limite da janela de busca (10 dias): a reserva baixa já é visível muito antes de cruzar o nível crítico.

**Transparência.** Na primeira rodada, o treino tinha só 12 apiários e veio de uma versão anterior do gerador de clima. Com isso, o estresse alimentar ficou em **74%** no teste (17 eventos de treino). Regeramos o treino com o gerador atual e 24 apiários (29 eventos), sem tocar nos conjuntos de teste nem no procedimento de escolha dos limiares, e o resultado subiu para 91%. Os números acima são dessa segunda rodada. Como o conjunto de teste foi consultado duas vezes, trate-o como uma estimativa levemente otimista.

**Limites.** Os dados são 100% sintéticos: os números medem o método sob as hipóteses do simulador e não substituem a validação em campo.

O relatório completo, regenerado por `python -m models.evaluate`, está em [`docs/validacao.md`](docs/validacao.md). Ele traz validação cruzada, orfandade e margem de erro do gêmeo, e a aba **Validação** do painel mostra os mesmos números.

## Estrutura do repositório

```
simulator/     simulador físico-biológico (clima, colônia, sensores, dataset rotulado, mundo MQTT ao vivo)
models/        física, features, regras, treino, avaliação e artefatos do modelo
twin/          gêmeo digital: ingestão MQTT, estado, API REST/WebSocket, broker embutido, ponte MQTT
dashboard/     painel web (HTML + CSS + JS, ECharts, gêmeo em SVG)
firmware/      ESP32 (PlatformIO) + Wokwi (diagram.json, chips customizados, versão para o editor web)
data/          datasets sintéticos (gerados, fora do git) e banco do gêmeo
docs/          proposta, slides, relatório de validação, referências e figuras
infra/         configuração do Mosquitto (com ponte para o broker público)
scripts/       run_demo.py (sobe tudo com um comando)
tests/         testes automatizados (pytest)
```

## Testes e CI

```bash
pytest -q          # física, FFT, simulador, contrato MQTT, motor do gêmeo, API e ponte
ruff check .
```

A integração contínua ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)):

- roda lint e testes;
- **compila o firmware do ESP32** com PlatformIO;
- compila os chips do Wokwi para WebAssembly;
- se o segredo `WOKWI_CLI_TOKEN` existir (já configurado neste repositório), **simula o ESP32 no Wokwi CI** e só passa se o nó conectar ao broker e publicar (`[telemetria #2] publicada …`); o `NÃO publicada (offline)` do primeiro envio, antes do MQTT conectar, não conta.

## Limitações e próximos passos

- **Dados sintéticos.** Os números de validação medem o método sob as hipóteses do simulador. Os próximos passos são instalar 2 a 3 nós em colmeias reais e recalibrar o simulador (transferência sim→real).
- **Orfandade.** Não é antecipável: mede-se o atraso de detecção, que cai com mais sinais acústicos (*quacking*/*tooting*) e inspeções.
- **Wokwi.** A vibração do MPU6050 é estática no simulador, perto de 0 mg. Em campo, o sinal vem da colônia.
- **Segurança.** O broker anônimo e público serve ao laboratório. Em produção, use usuário e senha, TLS (8883) e ACL por colmeia.

## Referências

Veja [`docs/referencias.md`](docs/referencias.md): cada decisão do modelo ligada à literatura (termorregulação, sinais pré-enxameação, dinâmica populacional, variação diária do peso, Open-Meteo, Wokwi, MQTT).

---

Licença MIT. Dados 100 % sintéticos.
