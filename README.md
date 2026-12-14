# QORVEXA — industrial decision support that advises people and never controls machines

QORVEXA helps maintenance and operations teams notice an equipment problem early, understand the
likely causes, compare what to do about it, and keep a reviewable record of every decision. It reads
plant data; it does not write to any machine.

> **This repository is a presentation of the project.** It contains the overview, diagrams, measured
> results and screenshots. The application source code, models, datasets and evaluation tooling are
> kept in a separate private repository and are not published here.

![QORVEXA operator workflow](assets/diagrams/workflow.svg)

## 1. The problem

When a compressor, pump or motor starts to misbehave, the evidence is scattered: sensor trends in one
system, manuals and procedures in another, inspection photos on a phone, and the knowledge of what
worked last time in someone's head. Teams either react late or act on a single alarm without seeing
the alternatives, and afterwards it is hard to say why a decision was taken.

## 2. What QORVEXA does

QORVEXA brings that evidence into one investigation and walks a person through five steps:

| Step | What happens | Who decides |
|---|---|---|
| **SENSE** | Read-only connectors collect sensor data, documents and photos; health checks flag departures from each machine's own history. | The system flags, a person opens a case. |
| **UNDERSTAND** | Evidence is assembled per event; likely causes are ranked with what supports and contradicts each; documents are searched in English and Arabic with citations. | A person reviews causes and evidence. |
| **SIMULATE** | A physics-based digital twin and planning models show how options play out within validated limits. | A person compares options. |
| **DECIDE** | Options are ranked with their costs and risks, and a decision needs a named approver (separation of duties). | A person approves or rejects. |
| **LEARN** | Outcomes, notes and decisions are kept in a tamper-evident audit trail and feed the next investigation. | The team reviews outcomes. |

Details: [docs/initiative/INDUSTRIAL_WORKFLOW.md](docs/initiative/INDUSTRIAL_WORKFLOW.md).

## 3. AI capabilities (what each one is for)

| Capability | Purpose | How it behaves when unsure |
|---|---|---|
| Machine health and anomaly detection | Early warning on compressor telemetry | Reports exceedance against the machine's own history, not a failure probability |
| Root-cause ranking | Ranks plausible causes from the evidence package | Abstains when data is missing or contradictory |
| Visual surface inspection | Flags images that need a person to inspect | Never says "no defect"; low scores mean "not determined" |
| Document question answering (RAG) | Answers from the organisation's own procedures, with citations | Abstains when no relevant passage supports an answer |
| Optimisation and planning | Ranks maintenance options and plans | A feasible plan is never labelled optimal without proof |
| Digital twin | Simulates pressure behaviour for "what if" questions | Marks results beyond the validated horizon as exploratory |
| Read-only automation | Runs bounded, approved read tasks | Budgets, timeouts and human approval; no machine writes |

Details: [docs/initiative/AI_CAPABILITIES.md](docs/initiative/AI_CAPABILITIES.md).

## 4. Measured results (public datasets, held-out data)

| Area | Result | Data |
|---|---|---|
| Visual surface inspection | F1 0.79 [0.62, 0.90], PR-AUC 0.89; 97.6 % of images it flags are truly defective; 127 ms per image on CPU | MSDD metal-surface images, test split grouped by part |
| Compressor anomaly warning | Average precision 0.57 at 0.032 false alarms per day | MetroPT-3 railway compressor, chronological split |
| Failure prediction (tabular) | PR-AUC 0.887 ± 0.025 | AI4I 2020 predictive-maintenance dataset |
| Document retrieval | MRR@10: English 0.885, Arabic 0.500, Egyptian Arabic 0.195; 12/12 out-of-scope questions abstained | Synthetic held-out question set (see limitations) |
| Optimisation | 108/108 benchmark runs solved and independently verified; large routing cases reported as feasible, not optimal | Public benchmark instances |
| Digital twin | Pressure trajectory validated to 30 min closed loop and 60 min teacher-forced | MetroPT-3 telemetry |

All numbers, methods and caveats: [docs/initiative/EVALUATION_SUMMARY.md](docs/initiative/EVALUATION_SUMMARY.md).

## 5. Limitations — read these before the numbers

- **No real-factory validation yet.** Every result above comes from public or synthetic data. A pilot at
  a real site is the next step and has not been done.
- Visual inspection was trained and tested on one dataset of metal-part close-ups.
- Egyptian Arabic questions are answered much less reliably than English ones.
- The twin is validated for one compressor type and short horizons only.
- There are no remaining-useful-life predictions; the project does not claim them.

## 6. Safety and governance by design

- **Read-only toward equipment.** No connector writes to a PLC or machine; requests to control equipment
  are refused.
- **People decide.** Every recommendation is advisory; decisions need an authorised approver, and the
  person who proposes cannot approve their own decision.
- **Evidence is kept separate.** Measured values, model outputs, estimates and human notes are labelled
  and never mixed.
- **Tenant isolation, single sign-on and an audit trail** that can be verified end to end.
- **Local AI.** Models run on the site's own CPU; no plant data is sent to an external AI provider.

## Demo video

[Watch the QORVEXA product demo on Google Drive (1080p, about 1:49, English voice-over, Arabic subtitles)](https://drive.google.com/file/d/18JTXUReBEn4e7JhAFJmwJeIzVa1zmpcK/view?usp=drive_link)

Recorded from the local demonstration installation. All data shown is sample or recorded benchmark data, not a live factory.
QORVEXA is advisory-only and never controls equipment.

## 7. Screenshots

Screenshots are from the local demonstration installation with sample data. Every screen in the demo
carries the banner "SAMPLE DATA — NOT LIVE INDUSTRIAL DATA".

| | |
|---|---|
| ![Command centre](assets/screenshots/01-command-centre.png) | ![Investigation](assets/screenshots/02-investigation.png) |
| ![Visual inspection](assets/screenshots/03-visual-inspection.png) | ![Assistant with citations](assets/screenshots/04-assistant.png) |
| ![Digital twin](assets/screenshots/05-digital-twin.png) | ![Arabic interface](assets/screenshots/06-arabic.png) |

## 8. System overview

![System overview](assets/diagrams/system-overview.svg)

See [docs/initiative/SYSTEM_OVERVIEW.md](docs/initiative/SYSTEM_OVERVIEW.md).

## 9. Documents

- [Project overview](docs/initiative/PROJECT_OVERVIEW.md)
- [Problem and solution](docs/initiative/PROBLEM_AND_SOLUTION.md)
- [System overview](docs/initiative/SYSTEM_OVERVIEW.md)
- [AI capabilities](docs/initiative/AI_CAPABILITIES.md)
- [Industrial workflow](docs/initiative/INDUSTRIAL_WORKFLOW.md)
- [Evaluation summary](docs/initiative/EVALUATION_SUMMARY.md)
- [Demonstration guide](docs/initiative/DEMONSTRATION_GUIDE.md)
- [Credits and attributions](docs/initiative/CREDITS_AND_ATTRIBUTIONS.md)

## 10. Status

| Item | Status |
|---|---|
| End-to-end application (web interface, services, AI models) | Working locally with sample data |
| Automated tests (unit, integration, security, end to end) | Passing on the private repository |
| English and Arabic interface | Available; some technical text is still awaiting expert Arabic review |
| Validation at a real plant | **Not done — external validation required** |
| Production deployment | Not claimed |

## 11. Data and credits

Results use public datasets: MSDD (CC BY 4.0), MetroPT-3 and AI4I 2020 (UCI Machine Learning
Repository), and open models such as SigLIP 2 and multilingual MiniLM. Full credits:
[docs/initiative/CREDITS_AND_ATTRIBUTIONS.md](docs/initiative/CREDITS_AND_ATTRIBUTIONS.md).

## 12. License

The content of this repository (text, diagrams, screenshots) is © 2026 the QORVEXA team, all rights
reserved — see [LICENSE](LICENSE). Third-party datasets and models keep their own licenses.
