# Agent and RAG evaluation

IntegrationHub includes a provider-neutral evaluation runner for agent and
retrieval-augmented generation (RAG) code. The runner executes every case in
the configured JSONL dataset against every enabled model entry, records
model-version-specific results, and compares metrics with an approved
baseline. A regression fails the dedicated GitHub Actions workflow.

The repository does not currently contain an agent/RAG runtime, a model
provider integration, or a reviewed evaluation dataset. The runner and CI
workflow are installed, but real model evaluations remain inactive until
those project-specific pieces are registered. An empty model registry is an
intentional no-op, not a successful model-quality benchmark.

## What runs automatically

The Agent Evaluation workflow runs for pull requests and pushes to main
that change any of these paths:

- app/agents/** and app/rag/**
- app/services/agents/** and app/services/rag/**
- prompts/**
- evals/**, including the model registry and evaluation dataset

Changing a model's version in evals/models.json therefore starts a new
full evaluation against the same approved baseline. workflow_dispatch is
also available for a manual run. The regular IntegrationHub CI workflow is
separate and continues to run its API, catalog, and worker checks.

## Register an evaluation dataset

Set the dataset field in evals/models.json to a JSONL file. Each non-empty
line is one case with a unique id and string input. Add the reference
fields that apply to the agent:

| Field | Purpose |
|---|---|
| expected_answer | Enables normalized exact-answer matching |
| expected_keywords | Enables answer keyword recall |
| expected_document_ids | Enables retrieval recall |
| required_citations | Enables citation coverage |
| expected_tools | Enables expected tool-call recall |

See evals/datasets/README.md for the record shape. The runner loads the full
file; it does not sample or truncate the dataset. Keep the set representative
of supported workflows, edge cases, refusals, retrieval failures, and tool
use. Reference labels should be reviewed before becoming a regression gate.

## Connect the agent or RAG implementation

Each enabled model entry names an adapter using python.module:callable.
The callable receives (case, model) and returns a dictionary. It can be
synchronous or asynchronous. It should invoke the actual project agent/RAG
implementation using the model identifier and version passed in model.

Example response contract:

```python
def run_case(case: dict, model: dict) -> dict:
    result = your_agent.evaluate(case["input"], model=model)
    return {
        "answer": result.answer,
        "retrieved_document_ids": result.document_ids,
        "citations": result.citations,
        "tool_calls": result.tool_names,
        "latency_ms": result.latency_ms,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "scores": {
            "faithfulness": result.faithfulness,
            "answer_relevancy": result.answer_relevancy,
            "context_precision": result.context_precision,
            "context_recall": result.context_recall,
        },
    }
```

The scores object is optional and supports evaluator-specific numeric
metrics, including judge- or Ragas-derived scores. The adapter is responsible
for computing those metrics; the runner stores and aggregates them. Register
a comparison direction (higher or lower) and a tolerance for every custom
metric in metric_directions and metric_tolerances in models.json.

Keep provider credentials in GitHub Actions secrets. The workflow exposes
AGENT_EVAL_API_KEY to the adapter. Add any required SDKs to the project's
requirements files rather than downloading dependencies dynamically during
evaluation.

## Register models and versions

Add one entry per model/version to the models array in evals/models.json:

```json
{
  "key": "primary-agent",
  "name": "provider/model-name",
  "version": "2026-12-31",
  "adapter": "app.agents.evaluation:run_case",
  "baseline_path": "evals/baselines/primary-agent.json",
  "enabled": true
}
```

Keep key stable when a model version changes. Change version to the
provider's immutable model revision or deployment version. Register multiple
versions as separate entries when they must be evaluated side by side; each
entry needs a distinct key and baseline path. Disabled entries are ignored.

## Baselines and regression rules

The runner computes these deterministic metrics when the corresponding
references are present: answer keyword recall, normalized exact match,
retrieval recall, citation coverage, and tool-call recall. It also records
average and p95 latency and total input/output tokens. Any additional numeric
scores returned by the adapter are aggregated across cases.

Baseline files are stored at the baseline_path for each stable model key.
Higher-is-better and lower-is-better directions are defined in the registry.
A regression is reported when a metric moves beyond its configured tolerance.
Metrics that have no configured direction are reported as untracked rather
than silently assigned a direction.

Create the first baseline only after reviewing a representative run:

```bash
python -m evals.runner --config evals/models.json --output-dir artifacts/agent-evaluations --run-id baseline-review
python -m evals.runner --config evals/models.json --output-dir artifacts/agent-evaluations --run-id approved-baseline --update-baseline
```

Baseline updates are never performed by CI. When a baseline already exists,
--update-baseline refuses to promote a run that has regressions. Use
--force-baseline only when an intentional trade-off has been reviewed and
accepted. Keep tolerances explicit so small run-to-run noise does not create
unhelpful failures.

## Versioned results

Each result is written beneath:

```text
artifacts/agent-evaluations/<model-key>/<model-version>/<run-id>.json
```

It includes the model name and version, commit SHA, dataset path, per-case
outputs and scores, aggregate metrics, baseline version, and regression
records. GitHub Actions uploads the result directory as a run-specific
artifact retained for 90 days. The artifact keeps separate model/version
folders, so model upgrades can be compared across CI runs. Download the
artifact from the corresponding workflow run to inspect its JSON and
Markdown summary.

## Run locally

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. pytest -q tests/evaluation
python -m evals.runner --config evals/models.json --output-dir artifacts/agent-evaluations --run-id local-run
```

The runner exits non-zero for adapter/evaluation errors or detected
regressions. A missing baseline is reported explicitly and does not fail the
initial setup run; it must be established before the workflow can provide
regression protection for that model key.
