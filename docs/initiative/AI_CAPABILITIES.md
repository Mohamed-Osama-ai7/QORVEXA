# AI capabilities

Every capability below is **advisory**: it informs a person and never acts on equipment. Each one is
built to say "I don't know" rather than guess.

## Machine health and anomaly warning

Compares each signal with the machine's own normal history and raises a warning when behaviour departs
from it. The output is an exceedance against that history — not a failure probability or a diagnosis.

## Root-cause ranking

For each event, likely causes are ranked using the evidence package, with the evidence for and against
each and suggested safe checks. It abstains when data is missing, stale or contradictory, and it states
when a sensor that would settle the question does not exist.

## Visual surface inspection

A photo of a part is checked for visible surface defects using a pretrained image model and a small
inspection head trained on public metal-part images. It has two answers only: "defect suspected —
please inspect" and "not determined". It never declares a part clean.

## Document question answering

The site's own procedures and manuals are indexed. Questions in English, Arabic or Egyptian Arabic are
answered only from retrieved passages, with citations; with no relevant passage, it abstains. Egyptian
Arabic questions are rewritten to standard Arabic before search to improve matching.

## Optimisation and planning

Maintenance options and plans are produced with established optimisation solvers. Each result is
checked independently, and a plan is called optimal only when that is proven; otherwise it is labelled
feasible.

## Digital twin

A physics-based model of the compressed-air system, calibrated on real telemetry, answers "what if"
questions such as the effect of a leak. Results beyond the validated horizon are marked exploratory.

## Read-only automation

Routine read tasks (for example, collecting evidence for a case) can run automatically within budgets
and timeouts, after human approval, without any write access to plant systems.
