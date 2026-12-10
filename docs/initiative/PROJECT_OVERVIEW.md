# Project overview

**QORVEXA** is an industrial decision-support system. It helps maintenance and operations teams move
from "something looks wrong on this machine" to "this is what we decided, why, and who approved it".

## Who it is for

- **Operators and technicians** who need to know which machine needs attention and what to check first.
- **Maintenance engineers** who investigate causes and compare options.
- **Supervisors and planners** who approve actions and want a clear record.

## What makes it different

- **Advisory only.** It reads plant data and never writes to equipment. Requests to control machines
  are refused by design.
- **Honest about uncertainty.** Each AI component abstains when the evidence is weak, and every
  screen separates measured values from estimates and model outputs.
- **One investigation, all the evidence.** Sensor trends, likely causes, documents with citations,
  inspection photos, simulations and decision options are in one case.
- **Bilingual.** English and Arabic interface, with right-to-left layout and Arabic document search.
- **Runs on site.** AI models run on ordinary CPUs at the site; plant data does not leave it.

## Current stage

The complete application runs end to end on a local installation with sample data, and its AI
components have been measured on public datasets. It has **not yet been validated at a real plant**;
that pilot is the next milestone. The project makes no claim of production readiness.
