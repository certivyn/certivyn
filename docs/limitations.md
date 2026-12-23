# Limitations

These protect honest, correct use and will not be removed:

- Public benchmarks and reference packs contain synthetic data only.
- Certivyn measures agreement with user-supplied gold labels or reference trajectories. It does not
  establish clinical ground truth. Low-quality or biased gold labels make every metric misleading,
  including equity and calibration.
- Equity measures need enough non-missing demographic data per group. Groups below Concordyn's
  minimum are reported but not compared, and the gate sends them to a person. Nothing is imputed.
- A gate decision is only as good as its policy. Thresholds are set by people and must be justified
  for each use. The example policies' numbers are illustrations.
- The run gate checks process, not correctness: a run can pass every check and still decide wrongly.
- Free-text reasoning is not judged. In Concordyn's recorded runs, one correct decision was explained
  with "No obesity (BMI 33.5 kg/m²)", which is false, and no metric caught it.
- Calibration error is compared as a point value, because Concordyn's gate contract gives no interval
  for it yet.
- Certivyn does not replace clinical validation, regulatory review, institutional governance or
  human oversight.

Run history (new in 0.2):

- It shows tampering but does not prevent it, and a history rewritten from end to end is caught only by a head
  saved elsewhere. See [history.md](history.md).
- Run decisions can quote values from the run, so a history of real live runs is patient data.
- API keys guard the MCP server, not the files, and do not encrypt the connection. See [access.md](access.md).
- Alerts are stored and listed, not sent to anyone.

Orchestration (new in 0.3):

- **The critic's advice has not been shown to make agents better.** A comparison was planned, but in its two pilots the
  gate sent back too few runs (0 and 3 of 20) to measure it, so it ended there. See
  [the experiment](https://github.com/certivyn/certivyn/tree/main/experiments/critic_comparison).
- A saved run holds the task, the sources and every try, so with real patients it is patient data. See
  [orchestration.md](orchestration.md).

Memory (0.4, in development):

- The memory checks that a fact's quote is in its source, not that the value says what the quote says.
- Forgetting removes the text from the memory file. It cannot reach backups or other copies. See [memory.md](memory.md).
- Over MCP the agent supplies the source text. The memory cannot tell a made-up source from a real one; it keeps a fingerprint to compare.

Planned: single sign-on and OpenTelemetry export as add-ons; domain modules (0.5).
