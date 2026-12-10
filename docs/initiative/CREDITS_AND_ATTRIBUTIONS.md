# Credits and attributions

QORVEXA is built by the QORVEXA team.

## Datasets

| Dataset | Use | License | Attribution |
|---|---|---|---|
| MSDD v1 — metal surface defect images (`rltjr/metal-surface-defect-v1`, a cleaned re-split of MSDD-Prompt-Learning) | Training and testing the visual inspection head; one image appears in a screenshot | CC BY 4.0 | © the MSDD authors; used under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). The inspection head is derived from this data. |
| MetroPT-3 — railway air-compressor telemetry | Health monitoring, anomaly benchmark, digital-twin calibration | CC BY 4.0 | UCI Machine Learning Repository, MetroPT-3 Dataset |
| AI4I 2020 Predictive Maintenance Dataset | Failure-prediction benchmark | CC BY 4.0 | UCI Machine Learning Repository, AI4I 2020 Predictive Maintenance Dataset |

## Models

| Model | Use | License |
|---|---|---|
| google/siglip2-base-patch16-224 | Image embeddings for visual inspection | Apache-2.0 |
| sentence-transformers paraphrase-multilingual-MiniLM-L12-v2 | Multilingual text embeddings for document search | Apache-2.0 |
| cross-encoder mmarco-mMiniLMv2-L12-H384-v1 | Re-ranking search results | Apache-2.0 |
| RapidOCR (ONNX Runtime) | Reading text on equipment nameplates | Apache-2.0 |

## Optimisation software

OR-Tools (Apache-2.0), HiGHS (MIT) and SCIP (Apache-2.0).

## Notes

- Dataset and model names are used to describe what the results were measured on; they do not imply
  endorsement by their authors.
- Sample data in the demonstration is invented or derived from the public datasets above; it is not
  data from any customer or plant.
