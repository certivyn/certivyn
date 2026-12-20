# Certivyn

Durable open-source infrastructure for measuring, gating, and improving high-stakes clinical AI agents.

Certivyn is not yet released. The measurement layer it builds on is already available:

**[Concordyn](https://github.com/efchea1/concordyn)** - open-source evaluation engine for clinical agents (accuracy, equity gaps, calibration, citation faithfulness, silent failures). Synthetic data only. MCP-native.

Certivyn will provide the orchestration substrate, provenance-aware memory, failure attribution, and Measurement Gate that call Concordyn to decide whether an agent’s output may be finalized, refined, or sent to a human.

Public artifacts will use synthetic data only. Private deployments will run the same code against institution-controlled data.

Status: planned.  
License: Apache 2.0 (when released).
