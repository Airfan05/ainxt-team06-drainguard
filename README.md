# DrainGuard

### AI & 5G-Enabled Predictive Drainage Intelligence

![AI NXT](https://img.shields.io/badge/AI_NXT-2026-0891B2)
![Team](https://img.shields.io/badge/TEAM-06-111827)
![Challenge](https://img.shields.io/badge/CHALLENGE-04-0891B2)
![Status](https://img.shields.io/badge/STATUS-PROTOTYPE-orange)

> Detect deterioration. Prevent inundation.

## Overview

A running pump is not necessarily a healthy pump.

DrainGuard is an AI and 5G-enabled predictive
maintenance platform designed to detect progressive
drainage pump deterioration before it contributes
to equipment failure and operational disruption.

Developed for AI NXT 2026, Challenge 04:
Resilient Infrastructure and Equipment.

## Problem Statement

Conventional threshold-based monitoring may identify
critical water levels without detecting gradual
declines in drainage equipment performance.

DrainGuard aims to identify these abnormalities
earlier and provide actionable maintenance evidence.

## Core Capabilities

- Machine-learning healthy-flow prediction
- Progressive equipment deterioration detection
- Context-aware diagnostic recommendations
- Multiple-pump maintenance prioritisation
- Energy intensity analysis
- Synthetic historical equipment replay
- Authenticated telemetry ingestion
- Stale-data detection
- 5G remote inspection (planned)

## System Architecture

```mermaid
flowchart TD
    A[Drainage Pumps and Sensors]
    B[Read-only IoT Gateway]
    C[5G Network]
    D[FastAPI Backend]
    E[Machine Learning Engine]
    F[Diagnostic Intelligence]
    G[Maintenance Prioritisation]
    H[Operations Dashboard]
    I[Remote Inspection - Planned]
    J[Human-approved Maintenance]
    K[Independent Local Controller]

    A --> B
    A --> K
    B --> C
    C --> D
    D --> E
    E --> F
    F --> G
    G --> H
    C --> I
    I --> H
    H --> J
```

## Technology Stack

| Component | Technology |
|---|---|
| Frontend | Next.js, React, TypeScript |
| Backend | Python, FastAPI |
| Machine Learning | Scikit-learn |
| Simulation | NumPy |
| Connectivity | 5G, HTTP |
| Remote Inspection | WebRTC - planned |

## Team 06

| Member | Role |
|---|---|
| Kitten | Team Lead & Principal Solutions Architect |
| Ahmad Irfan | 5G & Remote Inspection Engineer |
| Muhammad Akmal Fahmi | Electrical & Predictive Maintenance Engineer |
| Bushra Dahri | Product & Research Analyst (provisional) |

## Local Installation

Requirements: Python 3.11+ and Node.js 20.9+.

### Backend

```bash
python -m venv .venv
pip install -r requirements.txt
python -m pytest -q
python -m uvicorn backend.main:app --reload --port 8000
```

Activate the virtual environment before installing
dependencies.

API documentation:
http://localhost:8000/docs

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Dashboard:
http://localhost:3000

## Demonstration Scenarios

1. Healthy equipment operation
2. Progressive pump deterioration
3. Excessive incoming water
4. Temporary abnormal reading
5. Sensor malfunction
6. Post-maintenance recovery

## Simulated Equipment Assumptions

Illustrative values, not a manufacturer datasheet:

- Small basement sump pump moving about 100 L/min
  against about 3 m of head (about 49 W of hydraulic power)
- About 25% wire-to-water efficiency, so about 0.20 kW
  electrical input on a 230 V single-phase supply
  (about 1.1 A at power factor 0.80)
- Healthy energy intensity about 0.033 Wh/L; a worn pump
  (about 37% less flow) rises to about 0.057 Wh/L
- Motor current follows power, and a worn pump draws
  slightly more current (bearing/seal friction)
- Sump water level rises when inflow exceeds what the
  pump removes; storm inflow reaches every running pump

## Prototype Limitations

The initial ML model uses synthetic training data.
The equipment model requires engineering validation.

The initial backend uses in-memory storage.

Live video streaming and verified 5G connectivity
require additional implementation and testing.

DrainGuard provides advisory recommendations only.
Existing pump control and protective systems remain
independent.

## Competition

AI NXT 2026
Team 06
Challenge 04

Final Submission:
10 December 2026, 12:00 PM MYT.

## Development Workflow

Use separate feature branches and pull requests.

Capture actual WorkBuddy and CodeBuddy usage
for Slide 04 of the competition pitch deck.

Licensing is subject to team agreement.
Developed by Team 06 for AI NXT 2026, Challenge 04: Resilient Infrastructure and Equipment.
