# Referências e decisões baseadas no estado da arte

Cada escolha do gêmeo foi amarrada a um resultado publicado. Esta tabela liga a referência ao lugar do código onde ela aparece.

| Tema | Referência | Onde entra no projeto |
|---|---|---|
| Apicultura de precisão: fases de coleta, análise e aplicação (sistema de apoio à decisão) | Zacepins, A.; Brusbardis, V.; Meitalovs, J.; Stalidzans, E. *Challenges in the development of Precision Beekeeping*. Biosystems Engineering 130, 60–71, 2015. doi:10.1016/j.biosystemseng.2014.12.001 | Arquitetura em camadas: sensores → gêmeo → alertas e ações (`twin/`, `dashboard/`) |
| Termorregulação do ninho entre 33 e 36 °C ("endotermia sob demanda") | Stabentheiner, A.; Kovac, H.; Brodschneider, R. *Honeybee Colony Thermoregulation – Regulatory Mechanisms and Contribution of Individuals in Dependence on Age, Location and Thermal Stress*. PLoS ONE 5(1): e8967, 2010. doi:10.1371/journal.pone.0008967 | Modelo térmico com setpoint de 34,5 °C, estresse acima de 36 °C e capacidade de aquecer e resfriar proporcional à força da colônia (`models/physics.py`) |
| Aquecimento de 8 a 20 min antes da saída do enxame, detectado por um único sensor sobre o ninho | Zacepins, A. et al. *Remote detection of the swarming of honey bee colonies by single-point temperature monitoring*. Biosystems Engineering 148, 76–80, 2016 | Pico térmico pré-decolagem no simulador e alerta instantâneo `swarm_now` (`simulator/colony.py`, `models/rules.py`) |
| Previsão de enxameação por espectros de vibração/som (> 90 % de acerto, até 30 dias antes); *tooting* e *quacking* das rainhas | Ramsey, M.-T. et al. *The prediction of swarming in honeybee colonies using vibrational spectra*. Scientific Reports 10: 9798, 2020 | FFT de 512 pontos no ESP32, bandas de 100 Hz e razão de *piping* de 400–500 Hz (`firmware/…/acoustic.h`, `simulator/sensors.py`, features `pip_*`, `fdom_*`) |
| Dinâmica populacional (cria, nutrizes, campeiras) e mortalidade de campeiras | Khoury, D. S.; Myerscough, M. R.; Barron, A. B. *A Quantitative Model of Honey Bee Colony Population Dynamics*. PLoS ONE 6(4): e18491, 2011 | Equações de população do simulador (`simulator/colony.py`) |
| Alimento e população acoplados: o alimento disponível regula a cria e o recrutamento | Khoury, D. S.; Barron, A. B.; Myerscough, M. R. *Modelling Food and Population Dynamics in Honey Bee Colonies*. PLoS ONE 8(5): e59084, 2013 | Balanço de mel, néctar em maturação e pólen; estresse alimentar (`simulator/colony.py`) |
| Variação intradiária do peso como medida de atividade (amplitude mais sensível que o peso bruto) | Meikle, W. G.; Rector, B. G.; Mercadier, G.; Holst, N. *Within-day variation in continuous hive weight data as a measure of honey bee colony activity*. Apidologie 39(6), 694–707, 2008 | Features `w_amp24` e `w_slope3d` e detrendização diária (`models/features.py`) |
| "Breakfast canyon": queda do peso no início da manhã, quando as campeiras saem | Holst, N.; Meikle, W. G. *Breakfast Canyon Discovered in Honeybee Hive Weight Curves*. Insects 9(4): 176, 2018 | Saída matinal de campeiras no simulador; índice de forrageamento (`simulator/colony.py`, `models/features.py`) |
| Relação entre variação de peso/temperatura e massas de adultas e cria | Meikle, W. G.; Weiss, M.; Stilwell, A. R. *Monitoring colony phenology using within-day variability in continuous weight and temperature of honey bee hives*. Apidologie 47, 1–14, 2016 | Calibração da força da colônia por tráfego e temperatura (prior MAP em `models/features.py`) |
| Clima observado e previsão horária sem chave de API | Open-Meteo, <https://open-meteo.com> | Clima real no modo tempo real (`simulator/weather.py::fetch_open_meteo`, `twin/engine.py`) |
| Simulação do ESP32, rede Wokwi-GUEST, chips customizados em C/WASM e CI | Documentação do Wokwi, <https://docs.wokwi.com> (ESP32 Wi-Fi, HX711, DS18B20, MPU6050, SSD1306, Chips API, `wokwi.toml`) | `firmware/esp32-colmeia/` (`diagram.json`, `wokwi.toml`, `chips/`) e `.github/workflows/ci.yml` |
| MQTT: QoS 1, mensagem de "última vontade" (LWT) e mensagens retidas | Especificação OASIS MQTT 3.1.1 / 5.0; Eclipse Paho e Mosquitto | Protocolo `apiario/v1/…` e status online/offline (`twin/mqtt_client.py`, firmware) |

## Hipóteses de modelagem (MVP)

- **Dados 100 % sintéticos.** Todos os números vêm do simulador físico-biológico calibrado pela literatura acima. Eles medem o método sob as hipóteses do simulador e não substituem validação em campo.
- **Força da colônia não identificável pela temperatura.** Quando a colônia regula com folga, qualquer força acima de um limiar reproduz 34,5 °C. Por isso a calibração usa um *prior* de tráfego na entrada: adultas ≈ 4,2× as saídas por hora de voo no fluxo de néctar e 6–7,6× na escassez. É um estimador do tipo MAP (máximo a posteriori).
- **Rótulos.** Os rótulos seguem os critérios da proposta:
  - estresse térmico: ninho acima de 36 °C por pelo menos 1 h;
  - estresse alimentar: reserva cruza 3 kg depois de pelo menos 72 h acima disso;
  - enxameação: decolagem do enxame;
  - orfandade: perda da rainha.
