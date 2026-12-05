# Validação do gêmeo digital

Conjunto de **teste independente** (semente diferente do treino): 40 apiários, 289 colmeias, 164 dias de leituras a cada 15 min. O modelo nunca viu esses dados.

Critério do projeto: **TPR ≥ 80%** com **antecedência ≥ 24 h** em relação ao evento de referência.

| Risco | Fusão | Limiar | Eventos | TPR@24h | TPR@0h | Antecedência mediana | Falsos alarmes / colmeia·semana |
|---|---|---|---|---|---|---|---|
| Risco de enxameação | mean | 0.30 | 82 | 100% ✅ | 100% | 96 h | 0.014 |
| Estresse térmico | max | 0.55 | 134 | 96% ✅ | 97% | 48 h | 0.058 |
| Estresse alimentar | mean | 0.35 | 66 | 91% ✅ | 92% | 148 h | 0.022 |

Orfandade (não é antecipável — mede-se o atraso de detecção): 32 eventos, detectados em até 72 h: 100%, atraso mediano 32 h, falsos alarmes/colmeia·semana 0.001.

## Ablação: regras/física × ML × híbrido (TPR@24h)

| Risco | Só regras/física | Só ML | Híbrido |
|---|---|---|---|
| Risco de enxameação | 65% (FA 0.071) | 100% (FA 0.017) | 100% (FA 0.014) |
| Estresse térmico | 96% (FA 0.057) | 81% (FA 0.023) | 96% (FA 0.058) |
| Estresse alimentar | 95% (FA 0.116) | 85% (FA 0.026) | 91% (FA 0.022) |

## Validação cruzada agrupada por apiário (5 dobras, conjunto de treino)

Cada apiário de treino é previsto por um modelo que nunca o viu (predições *out-of-fold*); é sobre elas que a fusão e o limiar foram escolhidos.

| Risco | Eventos | TPR@24h | TPR@0h | Antecedência mediana | Falsos alarmes / colmeia·semana |
|---|---|---|---|---|---|
| Risco de enxameação | 60 | 100% | 100% | 86 h | 0.010 |
| Estresse térmico | 68 | 99% | 100% | 47 h | 0.039 |
| Estresse alimentar | 29 | 86% | 93% | 146 h | 0.013 |

## Margem de erro do gêmeo (questão de pesquisa 3)

- Temperatura do ninho (modelo físico calibrado online × sensor), períodos normais: MAE = **0.158 °C**, P90 = 0.312 °C, viés = 0.001 °C.
- Reserva de mel estimada a partir do peso × reserva verdadeira: MAE = **2.038 kg**, P90 = 4.128 kg, viés = -1.725 kg.

![Antecedência](img/validacao_antecedencia.png)

![Ablação](img/validacao_ablacao.png)

Resultado geral: **critério ATENDIDO para os três riscos antecipáveis**.

> Gerado automaticamente por `python -m models.evaluate`. Dados 100% sintéticos (simulador físico-biológico em `simulator/`); os números medem a capacidade do método sob as hipóteses do simulador, não substituem validação em campo.
