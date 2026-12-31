# Evaluation baselines

Baseline files are created only after a representative evaluation has been
reviewed. Use `python -m evals.runner --update-baseline` to create or update
the configured baseline. CI never updates baselines automatically.

The runner records the model version and dataset SHA-256 with each baseline.
Changing the dataset invalidates comparisons until a new baseline is explicitly
approved. Keep one baseline file per stable model key.
