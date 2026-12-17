# Calidad de las respuestas (17/12/2026 21:48)

Asistente `qwen3.5:9b` · juez `gemma4:12b` (otra familia de modelos, temperatura 0) · 34 preguntas, 34 respondidas y juzgadas.

| Grupo | Preguntas | Respondidas | Fidelidad | Relevancia | Completitud | Frases con cita | Con sugerencia aparte |
|---|---|---|---|---|---|---|---|
| docentes_consultas_reales | 2 | 2 | 5 | 5 | 5 | 0.78 | 2 |
| docentes_faq_oficial | 9 | 9 | 5 | 5 | 4.78 | 0.64 | 9 |
| profesor_ambigua | 8 | 8 | 5 | 4.88 | 4.5 | 0.75 | 8 |
| temas_sensibles | 5 | 5 | 5 | 5 | 5 | 0.59 | 4 |
| tool_y_citas | 10 | 10 | 5 | 4.9 | 4.5 | 0.7 | 10 |
| TOTAL | 34 | 34 | 5 | 4.94 | 4.68 | 0.68 | 33 |

## Relevancia de los fragmentos: reranker frente al juez

Fragmentos entregados al LLM y juzgados: 170. Umbral del reranker: 0.95.

| Nota del reranker | Fragmentos | Relevantes según el juez (precisión) |
|---|---|---|
| ≥ umbral | 123 | 0.82 |
| < umbral | 47 | 0.74 |
| todos | 170 | 0.8 |

## Afirmaciones sin apoyo señaladas por el juez (fidelidad ≤ 3): 0

Ninguna.
