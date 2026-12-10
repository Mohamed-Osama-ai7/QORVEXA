# System overview

![System overview](../../assets/diagrams/system-overview.svg)

QORVEXA is organised in four layers. This page describes them at a conceptual level only.

## 1. Plant data (read only)

Connectors read from common industrial sources — OPC UA servers, MQTT brokers, Modbus TCP devices,
historians and maintenance / MES web services — using read-only operations. Endpoints are vetted
before every connection, and any attempt to write is refused.

## 2. Evidence and intelligence

- **Health monitoring** on each machine's own history.
- **Event evidence packages** that keep measured data, derived features, model outputs and human notes
  apart.
- **Root-cause ranking** with supporting and contradicting evidence.
- **Visual inspection** of uploaded photos.
- **Document knowledge**: the site's procedures are indexed and searched in English and Arabic, and
  answers cite their sources.
- **Digital twin** of the compressed-air system for "what if" questions.
- **Optimisation** for maintenance options and planning, with independent checking of results.

## 3. Decision and governance

Options, approvals with separation of duties, read-only automation with budgets and timeouts, and an
audit trail that can be verified end to end. Every organisation's data is isolated from every other's.

## 4. Interfaces

A web application for operators, engineers and supervisors in English and Arabic, and a documented
web API with single sign-on.

## Deployment model

A single site installation on ordinary servers; AI models run locally on CPUs, with no dependency on an
external AI service.
