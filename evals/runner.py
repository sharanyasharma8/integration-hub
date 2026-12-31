"""Run a full configured agent/RAG dataset and compare it with an approved baseline."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib
import inspect
import json
import math
import os
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HIGHER_IS_BETTER = {
    "answer_keyword_recall",
    "answer_exact_match",
    "retrieval_recall",
    "citation_coverage",
    "tool_call_recall",
}
LOWER_IS_BETTER = {"average_latency_ms", "p95_latency_ms"}
RESERVED_METRICS = HIGHER_IS_BETTER | LOWER_IS_BETTER | {
    "case_count",
    "total_input_tokens",
    "total_output_tokens",
}


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read JSON file: {path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value


def _repo_path(value: str, field: str) -> Path:
    path = (ROOT / value).resolve()
    if path != ROOT and ROOT not in path.parents:
        raise ValueError(f"{field} must resolve inside the repository")
    return path


def _slug(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip(".-_")
    return slug or "unknown"


def _load_dataset(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise ValueError(f"Evaluation dataset does not exist: {path.relative_to(ROOT)}")
    cases: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSONL at {path.name}:{line_number}") from exc
        if not isinstance(case, dict):
            raise ValueError(f"Dataset line {line_number} must be a JSON object")
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError(f"Dataset line {line_number} needs a non-empty string id")
        if case_id in seen_ids:
            raise ValueError(f"Duplicate evaluation case id: {case_id}")
        if not isinstance(case.get("input"), str):
            raise ValueError(f"Dataset case {case_id} needs a string input")
        for field in (
            "expected_keywords",
            "expected_document_ids",
            "required_citations",
            "expected_tools",
        ):
            value = case.get(field, [])
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise ValueError(f"Dataset field {field} for case {case_id} must be a list of strings")
        expected_answer = case.get("expected_answer")
        if expected_answer is not None and not isinstance(expected_answer, str):
            raise ValueError(f"Dataset expected_answer for case {case_id} must be a string")
        seen_ids.add(case_id)
        cases.append(case)
    if not cases:
        raise ValueError(f"Evaluation dataset is empty: {path.relative_to(ROOT)}")
    return cases


def _normalise(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", value.casefold()))


def _string_list(value: Any, field: str, case_id: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"Adapter field {field} for case {case_id} must be a list of strings")
    return value


def _ratio(found: set[str], expected: list[str]) -> float:
    return sum(item in found for item in expected) / len(expected) if expected else 0.0


def _score_case(
    case: dict[str, Any],
    response: dict[str, Any],
    elapsed_ms: float,
) -> tuple[dict[str, float], dict[str, Any]]:
    case_id = case["id"]
    answer = response.get("answer")
    if not isinstance(answer, str):
        raise ValueError(f"Adapter response for case {case_id} must contain a string answer")

    retrieved = _string_list(response.get("retrieved_document_ids", []), "retrieved_document_ids", case_id)
    citations = _string_list(response.get("citations", []), "citations", case_id)
    tool_calls = _string_list(response.get("tool_calls", []), "tool_calls", case_id)
    scores: dict[str, float] = {}

    keywords = case.get("expected_keywords", [])
    if keywords:
        answer_text = f" {_normalise(answer)} "
        found = {
            keyword
            for keyword in keywords
            if _normalise(keyword) and f" {_normalise(keyword)} " in answer_text
        }
        scores["answer_keyword_recall"] = _ratio(found, keywords)

    expected_answer = case.get("expected_answer")
    if isinstance(expected_answer, str) and expected_answer.strip():
        scores["answer_exact_match"] = float(_normalise(answer) == _normalise(expected_answer))

    expected_documents = case.get("expected_document_ids", [])
    if expected_documents:
        scores["retrieval_recall"] = _ratio(set(retrieved), expected_documents)

    required_citations = case.get("required_citations", [])
    if required_citations:
        scores["citation_coverage"] = _ratio(set(citations), required_citations)

    expected_tools = case.get("expected_tools", [])
    if expected_tools:
        scores["tool_call_recall"] = _ratio(set(tool_calls), expected_tools)

    custom_scores = response.get("scores", {})
    if not isinstance(custom_scores, dict):
        raise ValueError(f"Adapter scores for case {case_id} must be an object")
    for metric, value in custom_scores.items():
        if not isinstance(metric, str) or not metric.strip():
            raise ValueError(f"Adapter returned an invalid custom metric name for case {case_id}")
        if metric in RESERVED_METRICS:
            raise ValueError(f"Adapter custom metric cannot replace built-in metric: {metric}")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"Adapter metric {metric} for case {case_id} must be a finite number")
        scores[metric] = float(value)

    latency = response.get("latency_ms", elapsed_ms)
    if isinstance(latency, bool) or not isinstance(latency, (int, float)) or not math.isfinite(latency) or latency < 0:
        raise ValueError(f"Adapter latency_ms for case {case_id} must be a non-negative number")
    input_tokens = response.get("input_tokens", 0)
    output_tokens = response.get("output_tokens", 0)
    for field, value in (("input_tokens", input_tokens), ("output_tokens", output_tokens)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"Adapter {field} for case {case_id} must be a non-negative integer")

    case_metrics = dict(scores)
    case_metrics["latency_ms"] = float(latency)
    record = {
        "id": case_id,
        "answer": answer,
        "retrieved_document_ids": retrieved,
        "citations": citations,
        "tool_calls": tool_calls,
        "scores": scores,
        "latency_ms": float(latency),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
    }
    return case_metrics, record


def _percentile_95(values: list[float]) -> float:
    ordered = sorted(values)
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[index]


def _aggregate(case_metrics: list[dict[str, float]], records: list[dict[str, Any]]) -> dict[str, float | int]:
    metric_names = sorted({name for item in case_metrics for name in item if name != "latency_ms"})
    metrics: dict[str, float | int] = {
        name: statistics.fmean(item[name] for item in case_metrics if name in item)
        for name in metric_names
    }
    latencies = [record["latency_ms"] for record in records]
    metrics["average_latency_ms"] = statistics.fmean(latencies)
    metrics["p95_latency_ms"] = _percentile_95(latencies)
    metrics["case_count"] = len(records)
    metrics["total_input_tokens"] = sum(record["input_tokens"] for record in records)
    metrics["total_output_tokens"] = sum(record["output_tokens"] for record in records)
    return metrics


def _compare_baseline(
    metrics: dict[str, float | int],
    baseline: dict[str, Any],
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str], list[str], list[str]]:
    baseline_metrics = baseline.get("metrics")
    if not isinstance(baseline_metrics, dict):
        raise ValueError("Baseline must contain a metrics object")
    directions = {**{name: "higher" for name in HIGHER_IS_BETTER}, **{name: "lower" for name in LOWER_IS_BETTER}}
    configured_directions = config.get("metric_directions", {})
    tolerances = config.get("metric_tolerances", {})
    if not isinstance(configured_directions, dict) or not isinstance(tolerances, dict):
        raise ValueError("metric_directions and metric_tolerances must be JSON objects")
    if any(value not in {"higher", "lower"} for value in configured_directions.values()):
        raise ValueError("Metric directions must be either 'higher' or 'lower'")
    directions.update(configured_directions)
    regressions: list[dict[str, Any]] = []
    untracked: list[str] = []
    missing: list[str] = []

    for metric, baseline_value in baseline_metrics.items():
        if metric in {"case_count", "total_input_tokens", "total_output_tokens"}:
            continue
        current_value = metrics.get(metric)
        if current_value is None:
            missing.append(metric)
            continue
        direction = directions.get(metric)
        if direction not in {"higher", "lower"}:
            untracked.append(metric)
            continue
        if isinstance(baseline_value, bool) or not isinstance(baseline_value, (int, float)) or not math.isfinite(baseline_value):
            raise ValueError(f"Baseline metric {metric} must be a finite number")
        tolerance = tolerances.get(metric, 0)
        if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or not math.isfinite(tolerance) or tolerance < 0:
            raise ValueError(f"Tolerance for metric {metric} must be a non-negative number")
        regressed = (
            current_value < baseline_value - tolerance
            if direction == "higher"
            else current_value > baseline_value + tolerance
        )
        if regressed:
            regressions.append(
                {
                    "metric": metric,
                    "direction": direction,
                    "baseline": baseline_value,
                    "current": current_value,
                    "tolerance": tolerance,
                    "change": current_value - baseline_value,
                }
            )
    new_metrics = [
        metric
        for metric in metrics
        if metric not in baseline_metrics and metric not in {"case_count", "total_input_tokens", "total_output_tokens"}
    ]
    return regressions, untracked, missing, new_metrics


def _load_adapter(spec: str) -> Any:
    if not isinstance(spec, str) or ":" not in spec:
        raise ValueError("Model adapter must use the 'python.module:callable' format")
    module_name, function_name = spec.split(":", 1)
    if not module_name or not function_name:
        raise ValueError("Model adapter must use the 'python.module:callable' format")
    module = importlib.import_module(module_name)
    adapter = getattr(module, function_name, None)
    if not callable(adapter):
        raise ValueError(f"Model adapter is not callable: {spec}")
    return adapter


async def _invoke(adapter: Any, case: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    response = adapter(case, model)
    if inspect.isawaitable(response):
        response = await response
    if not isinstance(response, dict):
        raise ValueError(f"Adapter for model {model.get('key')} must return an object")
    return response


def _baseline_path(model: dict[str, Any]) -> Path:
    value = model.get("baseline_path", f"evals/baselines/{_slug(model['key'])}.json")
    if not isinstance(value, str):
        raise ValueError(f"Baseline path for model {model['key']} must be a string")
    return _repo_path(value, "baseline_path")


def _validate_models(models: Any) -> list[dict[str, Any]]:
    if not isinstance(models, list):
        raise ValueError("models.json must contain a models array")
    enabled: list[dict[str, Any]] = []
    seen: set[str] = set()
    for model in models:
        if not isinstance(model, dict):
            raise ValueError("Each model registry entry must be an object")
        if model.get("enabled", True) is False:
            continue
        for field in ("key", "name", "version", "adapter"):
            if not isinstance(model.get(field), str) or not model[field].strip():
                raise ValueError(f"Enabled model entry needs a non-empty {field}")
        key = model["key"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", key):
            raise ValueError(f"Model key must contain only letters, numbers, dots, underscores, and hyphens: {key}")
        if key in seen:
            raise ValueError(f"Duplicate model key in registry: {key}")
        seen.add(key)
        enabled.append(model)
    return enabled


async def _invoke_cases(
    adapter: Any,
    model: dict[str, Any],
    cases: list[dict[str, Any]],
) -> tuple[list[dict[str, float]], list[dict[str, Any]]]:
    case_metrics: list[dict[str, float]] = []
    records: list[dict[str, Any]] = []
    for case in cases:
        started = time.perf_counter()
        response = await _invoke(adapter, case, model)
        elapsed_ms = (time.perf_counter() - started) * 1000
        metrics, record = _score_case(case, response, elapsed_ms)
        case_metrics.append(metrics)
        records.append(record)
    return case_metrics, records


def _run_model(
    model: dict[str, Any],
    cases: list[dict[str, Any]],
    config: dict[str, Any],
    output_dir: Path,
    run_id: str,
    dataset_sha256: str,
) -> dict[str, Any]:
    adapter = _load_adapter(model["adapter"])
    case_metrics, records = asyncio.run(_invoke_cases(adapter, model, cases))
    metrics = _aggregate(case_metrics, records)
    baseline_file = _baseline_path(model)
    if baseline_file.is_file():
        baseline = _read_json(baseline_file)
        if baseline.get("model_key") not in {None, model["key"]}:
            raise ValueError(f"Baseline model key does not match {model['key']}")
        baseline_dataset = baseline.get("dataset_sha256")
        if baseline_dataset and baseline_dataset != dataset_sha256:
            raise ValueError("Evaluation dataset changed; review and explicitly approve a new baseline")
        regressions, untracked, missing, new_metrics = _compare_baseline(metrics, baseline, config)
        baseline_status = "compared"
        baseline_version = baseline.get("model_version")
    else:
        regressions, untracked, missing, new_metrics = [], [], [], []
        baseline_status = "missing"
        baseline_version = None

    result = {
        "schema_version": 1,
        "model_key": model["key"],
        "model_name": model["name"],
        "model_version": model["version"],
        "adapter": model["adapter"],
        "run_id": run_id,
        "commit_sha": os.environ.get("GITHUB_SHA"),
        "evaluated_at": _timestamp(),
        "dataset": model.get("dataset", config.get("dataset")),
        "dataset_sha256": dataset_sha256,
        "case_count": len(cases),
        "metrics": metrics,
        "baseline": {
            "status": baseline_status,
            "model_version": baseline_version,
            "path": str(baseline_file.relative_to(ROOT)),
            "regressions": regressions,
            "untracked_metrics": untracked,
            "missing_metrics": missing,
            "new_metrics": new_metrics,
        },
        "cases": records,
    }
    result_path = (
        output_dir
        / _slug(model["key"])
        / _slug(model["version"])
        / f"{_slug(run_id)}.json"
    )
    _write_json(result_path, result)
    result["result_file"] = str(result_path)
    return result


def _render_summary(summary: dict[str, Any]) -> str:
    lines = ["# Agent and RAG evaluation", "", f"**Run:** \`{summary['run_id']}\`", ""]
    if summary["status"] == "not_configured":
        lines.extend(
            [
                "No enabled models are registered in evals/models.json. The runner and CI trigger are installed, but no real model evaluation was performed.",
                "",
            ]
        )
        return "\n".join(lines)

    lines.extend(
        [
            "| Model | Version | Cases | Baseline | Regressions | Result file |",
            "|---|---|---:|---|---:|---|",
        ]
    )
    for item in summary["models"]:
        baseline = item.get("baseline", {}).get("status", "error")
        regressions = len(item.get("baseline", {}).get("regressions", []))
        if item.get("status") == "error":
            lines.append(
                f"| {item.get('model_name', item.get('model_key', 'unknown'))} | {item.get('model_version', 'unknown')} | - | error | - | - |"
            )
        else:
            lines.append(
                f"| {item['model_name']} | {item['model_version']} | {item['case_count']} | {baseline} | {regressions} | \`{item['result_file']}\` |"
            )
        for regression in item.get("baseline", {}).get("regressions", []):
            lines.append(
                f"\n- Regression: \`{regression['metric']}\` ({regression['direction']} is better), "
                f"baseline \`{regression['baseline']}\`, current \`{regression['current']}\`, "
                f"tolerance \`{regression['tolerance']}\`."
            )
        if baseline == "missing":
            lines.append("\n- No approved baseline exists for this model key; regression comparison is not yet available.")
        if item.get("baseline", {}).get("untracked_metrics"):
            lines.append(
                "\n- Metrics without a configured comparison direction: "
                + ", ".join(f"\`{name}\`" for name in item["baseline"]["untracked_metrics"])
                + "."
            )
        if item.get("baseline", {}).get("missing_metrics"):
            lines.append(
                "\n- Baseline metrics missing from this run: "
                + ", ".join(f"\`{name}\`" for name in item["baseline"]["missing_metrics"])
                + "."
            )
        if item.get("baseline", {}).get("new_metrics"):
            lines.append(
                "\n- New metrics not yet present in the baseline: "
                + ", ".join(f"\`{name}\`" for name in item["baseline"]["new_metrics"])
                + "."
            )
        if item.get("status") == "error":
            lines.append(f"\n- Evaluation failed: \`{item.get('error_type', 'Error')}\`.")
    lines.append("")
    lines.append(f"Overall status: **{summary['status']}**.")
    lines.append("")
    return "\n".join(lines)


def run_evaluations(
    config_path: Path,
    output_dir: Path,
    run_id: str,
    *,
    update_baseline: bool = False,
    force_baseline: bool = False,
) -> dict[str, Any]:
    config = _read_json(config_path)
    models = _validate_models(config.get("models"))
    output_dir.mkdir(parents=True, exist_ok=True)

    if not models:
        summary = {
            "schema_version": 1,
            "run_id": run_id,
            "evaluated_at": _timestamp(),
            "status": "not_configured",
            "models": [],
        }
    else:
        dataset_value = config.get("dataset")
        if not isinstance(dataset_value, str) or not dataset_value.strip():
            raise ValueError("models.json needs a dataset path when models are enabled")
        dataset_path = _repo_path(dataset_value, "dataset")
        cases = _load_dataset(dataset_path)
        dataset_sha256 = hashlib.sha256(dataset_path.read_bytes()).hexdigest()
        results: list[dict[str, Any]] = []
        for model in models:
            try:
                result = _run_model(model, cases, config, output_dir, run_id, dataset_sha256)
                result["status"] = "regression" if result["baseline"]["regressions"] else (
                    "baseline_missing" if result["baseline"]["status"] == "missing" else "passed"
                )
                results.append(result)
            except Exception as exc:  # Keep the rest of the configured model matrix running.
                result_path = (
                    output_dir
                    / _slug(model["key"])
                    / _slug(model["version"])
                    / f"{_slug(run_id)}.json"
                )
                failed_result = {
                    "schema_version": 1,
                    "model_key": model["key"],
                    "model_name": model["name"],
                    "model_version": model["version"],
                    "run_id": run_id,
                    "commit_sha": os.environ.get("GITHUB_SHA"),
                    "evaluated_at": _timestamp(),
                    "status": "error",
                    "error_type": type(exc).__name__,
                }
                _write_json(result_path, failed_result)
                failed_result["result_file"] = str(result_path)
                results.append(failed_result)

        if update_baseline:
            for result, model in zip(results, models, strict=True):
                if result.get("status") == "error":
                    continue
                if result.get("baseline", {}).get("missing_metrics"):
                    result["baseline_update"] = "blocked_by_missing_metrics"
                    continue
                if result.get("baseline", {}).get("regressions") and not force_baseline:
                    result["baseline_update"] = "blocked_by_regression"
                    continue
                comparable_metrics = {
                    name: value
                    for name, value in result["metrics"].items()
                    if name not in {"case_count", "total_input_tokens", "total_output_tokens"}
                }
                baseline_payload = {
                    "schema_version": 1,
                    "model_key": model["key"],
                    "model_name": model["name"],
                    "model_version": model["version"],
                    "updated_at": _timestamp(),
                    "source_run_id": run_id,
                    "dataset_sha256": dataset_sha256,
                    "metrics": comparable_metrics,
                }
                _write_json(_baseline_path(model), baseline_payload)
                result["baseline_update"] = "updated"
                if not result.get("baseline", {}).get("regressions"):
                    result["baseline"]["status"] = "created_or_updated"
                    result["baseline"]["model_version"] = model["version"]
                    result["status"] = "passed"

        for result in results:
            result_file = result.get("result_file")
            if isinstance(result_file, str):
                _write_json(Path(result_file), result)

        failed = any(
            item.get("status") == "error" or item.get("baseline", {}).get("missing_metrics")
            for item in results
        )
        regressed = any(item.get("baseline", {}).get("regressions") for item in results)
        missing_baseline = any(item.get("baseline", {}).get("status") == "missing" for item in results)
        summary = {
            "schema_version": 1,
            "run_id": run_id,
            "evaluated_at": _timestamp(),
            "case_count": len(cases),
            "status": "failed" if failed else "regression" if regressed else "baseline_missing" if missing_baseline else "passed",
            "models": results,
        }

    _write_json(output_dir / "summary.json", summary)
    markdown = _render_summary(summary)
    (output_dir / "summary.md").write_text(markdown, encoding="utf-8")
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with Path(step_summary).open("a", encoding="utf-8") as stream:
            stream.write(markdown + "\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Run configured model evaluations and baseline regression checks.")
    parser.add_argument("--config", type=Path, default=ROOT / "evals/models.json")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "artifacts/agent-evaluations")
    parser.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", f"local-{int(time.time())}"))
    parser.add_argument("--update-baseline", action="store_true", help="Explicitly write current metrics as the accepted baseline.")
    parser.add_argument("--force-baseline", action="store_true", help="Allow baseline updates even when regressions are detected; requires --update-baseline.")
    args = parser.parse_args()
    if args.force_baseline and not args.update_baseline:
        parser.error("--force-baseline requires --update-baseline")

    config_path = args.config if args.config.is_absolute() else ROOT / args.config
    output_dir = args.output_dir if args.output_dir.is_absolute() else ROOT / args.output_dir
    try:
        summary = run_evaluations(
            config_path,
            output_dir,
            args.run_id,
            update_baseline=args.update_baseline,
            force_baseline=args.force_baseline,
        )
    except Exception as exc:
        print(f"Agent evaluation failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(json.dumps({"status": summary["status"], "run_id": summary["run_id"], "models": len(summary["models"])}, indent=2))
    return 1 if summary["status"] in {"failed", "regression"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
