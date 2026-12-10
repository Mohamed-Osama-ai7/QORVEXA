# Evaluation summary

All results come from **public datasets or synthetic data**, measured on data held out from training and
tuning. **None of them is a measurement at a real plant.** Intervals are 95 % bootstrap intervals.

## Visual surface inspection

- **Data:** MSDD metal-surface images (CC BY 4.0), split by physical part so that no part appears in
  both training and test.
- **Model:** a pretrained SigLIP 2 image model with a small linear inspection head; runs on CPU.
- **Results (test split):** F1 0.79 [0.62, 0.90]; PR-AUC 0.89 [0.75, 0.97]; false-positive rate 0.22.
  With the shipped abstention band, 97.6 % of the images it flags as "defect suspected" are truly
  defective, and it answers on 64 % of images.
- **Speed:** 127 ms per image (median) on a CPU.
- **Before this head:** the earlier zero-shot approach found only 8.9 % of defects; the measurement led
  to the change.
- **Limits:** one dataset of metal-part close-ups; other parts and plant cameras are untested. The model
  never declares a part defect-free.

## Compressor anomaly warning

- **Data:** MetroPT-3 railway air-compressor telemetry (UCI, CC BY 4.0), chronological split.
- **Result:** average precision 0.57 at 0.032 false alarms per day for the selected detector, against
  0.28 for a duty-cycle rule baseline.
- **Limits:** one machine and four labelled events; transfer to other assets is untested.

## Failure prediction (tabular)

- **Data:** AI4I 2020 predictive-maintenance dataset (UCI, CC BY 4.0; synthetic but public).
- **Result:** PR-AUC 0.887 ± 0.025; physics-derived features add about 0.10 PR-AUC.
- **Not claimed:** remaining useful life.

## Document retrieval and question answering

- **Data:** a synthetic question set (English, Arabic and Egyptian Arabic) over technical passages,
  written by the development team's assistant; settings were chosen on a separate development set and
  the held-out set was scored once.
- **Results (held-out, shipped mode):** MRR@10 English 0.885, Arabic 0.500, Egyptian Arabic 0.195;
  12 of 12 out-of-scope questions abstained; 28 ms median latency.
- **Limits:** the set is synthetic and not independently annotated. Egyptian Arabic remains the weakest
  language and needs real operator questions to validate.

## Optimisation

- **Result:** 108 of 108 benchmark runs solved to proven optimality and independently re-checked.
  Four large routing instances are reported as **feasible, not optimal**, because optimality was not
  proven.

## Digital twin

- **Data:** MetroPT-3 telemetry.
- **Validated horizon:** 30 minutes closed loop and 60 minutes with measured inputs (teacher-forced).
  Longer simulations are shown as exploratory comparisons, not forecasts.

## Software quality (private repository)

Automated suites cover the services, the web interface, security (authentication, tenant isolation,
endpoint vetting), read-only connectors, and end-to-end operator journeys, on SQLite and PostgreSQL.

## Not yet done

- Validation at a real industrial site.
- Long-duration (multi-day) operation testing.
- Independent review of the Arabic technical terminology.
