# Critic comparison

Does the critic's report help an agent fix its run? The rules are in [PROTOCOL.md](PROTOCOL.md), fixed before the run. All patients and
trials are made up. This folder is not part of the installed package.

| Step | What it does | Cost |
| --- | --- | --- |
| `pilot` | 20 cases, to see how often runs are sent back and what they cost | stops at $0.50 |
| `plan` | Fixes the number of cases and the fingerprints of the rules. Commit it before the full run | free |
| `full` | The comparison | stops at $10 |
| `report` | Checks every saved run again and writes `results/report.md` | free |

From the repository's main folder:

```
pip install -r experiments/critic_comparison/requirements.txt
python experiments/critic_comparison/run.py pilot --env-file ../protoscreen/.env
```

The key is read from the file you name. It is never printed, saved or put in the results. If a step stops, run the same command again: it
continues where it was.
