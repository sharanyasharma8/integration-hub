import json
from pathlib import Path

from evals.runner import _compare_baseline, _load_dataset, _score_case, run_evaluations


def test_scores_rag_and_agent_expectations():
    case = {
        "id": "one",
        "input": "question",
        "expected_answer": "The retry policy handles delayed webhook delivery.",
        "expected_keywords": ["retry policy", "webhook delivery"],
        "expected_document_ids": ["webhook-retries"],
        "required_citations": ["webhook-retries"],
        "expected_tools": ["search_policy"],
    }
    response = {
        "answer": "The retry policy handles delayed webhook delivery.",
        "retrieved_document_ids": ["webhook-retries"],
        "citations": ["webhook-retries"],
        "tool_calls": ["search_policy"],
        "latency_ms": 12,
        "scores": {"faithfulness": 0.9},
    }

    scores, record = _score_case(case, response, 15)

    assert scores == {
        "answer_keyword_recall": 1.0,
        "answer_exact_match": 1.0,
        "retrieval_recall": 1.0,
        "citation_coverage": 1.0,
        "tool_call_recall": 1.0,
        "faithfulness": 0.9,
        "latency_ms": 12.0,
    }
    assert record["latency_ms"] == 12


def test_baseline_detects_quality_and_latency_regressions():
    metrics = {"answer_keyword_recall": 0.8, "p95_latency_ms": 450}
    baseline = {"metrics": {"answer_keyword_recall": 0.95, "p95_latency_ms": 300}}
    config = {
        "metric_directions": {},
        "metric_tolerances": {"answer_keyword_recall": 0.02, "p95_latency_ms": 50},
    }

    regressions, untracked, missing, new_metrics = _compare_baseline(metrics, baseline, config)

    assert {item["metric"] for item in regressions} == {"answer_keyword_recall", "p95_latency_ms"}
    assert untracked == []
    assert missing == []
    assert new_metrics == []


def test_custom_metric_requires_comparison_direction():
    regressions, untracked, missing, new_metrics = _compare_baseline(
        {"faithfulness": 0.8},
        {"metrics": {"faithfulness": 0.9}},
        {"metric_directions": {}, "metric_tolerances": {}},
    )

    assert regressions == []
    assert untracked == ["faithfulness"]
    assert missing == []
    assert new_metrics == []


def test_dataset_rejects_duplicate_ids(tmp_path):
    dataset = tmp_path / "data.jsonl"
    dataset.write_text(
        '{"id":"duplicate","input":"first"}\n'
        '{"id":"duplicate","input":"second"}\n',
        encoding="utf-8",
    )

    try:
        _load_dataset(dataset)
    except ValueError as exc:
        assert "Duplicate" in str(exc)
    else:
        raise AssertionError("Duplicate case IDs should be rejected")


def test_full_run_keeps_results_by_model_and_version(tmp_path):
    root = Path(__file__).resolve().parents[2]
    dataset = root / "evals/datasets/test-agent.jsonl"
    config_path = root / "evals/test-models.json"
    output_dir = tmp_path / "results"
    baseline_path = root / "evals/baselines/test-model.json"
    dataset.write_text(
        json.dumps(
            {
                "id": "policy-1",
                "input": "How are webhook retries handled?",
                "expected_answer": "The retry policy handles delayed webhook delivery.",
                "expected_keywords": ["retry policy", "webhook delivery"],
                "expected_document_ids": ["webhook-retries"],
                "required_citations": ["webhook-retries"],
                "expected_tools": ["search_policy"],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    config_path.write_text(
        json.dumps(
            {
                "dataset": "evals/datasets/test-agent.jsonl",
                "models": [
                    {
                        "key": "test-model",
                        "name": "test/provider",
                        "version": "v2",
                        "adapter": "tests.evaluation.test_adapter:run_case",
                        "baseline_path": "evals/baselines/test-model.json",
                    }
                ],
                "metric_directions": {
                    "faithfulness": "higher",
                    "average_latency_ms": "lower",
                    "p95_latency_ms": "lower",
                },
                "metric_tolerances": {"faithfulness": 0.01},
            }
        ),
        encoding="utf-8",
    )
    baseline_path.write_text(
        json.dumps(
            {
                "model_version": "v1",
                "metrics": {
                    "answer_keyword_recall": 1.0,
                    "retrieval_recall": 1.0,
                    "citation_coverage": 1.0,
                    "tool_call_recall": 1.0,
                    "faithfulness": 0.9,
                    "p95_latency_ms": 50,
                },
            }
        ),
        encoding="utf-8",
    )

    try:
        summary = run_evaluations(config_path, output_dir, "run-123")
        result_path = output_dir / "test-model" / "v2" / "run-123.json"
        result = json.loads(result_path.read_text(encoding="utf-8"))

        assert summary["status"] == "passed"
        assert result["model_version"] == "v2"
        assert result["baseline"]["model_version"] == "v1"
        assert result["metrics"]["faithfulness"] == 0.95
        assert result["case_count"] == 1
    finally:
        dataset.unlink(missing_ok=True)
        config_path.unlink(missing_ok=True)
        baseline_path.unlink(missing_ok=True)


def test_baseline_update_is_explicit_and_records_dataset_fingerprint(tmp_path):
    root = Path(__file__).resolve().parents[2]
    dataset = root / "evals/datasets/test-agent.jsonl"
    config_path = root / "evals/test-models.json"
    output_dir = tmp_path / "results"
    baseline_path = root / "evals/baselines/test-model.json"
    dataset.write_text('{"id":"one","input":"question"}\n', encoding="utf-8")
    config_path.write_text(
        json.dumps(
            {
                "dataset": "evals/datasets/test-agent.jsonl",
                "models": [
                    {
                        "key": "test-model",
                        "name": "test/provider",
                        "version": "v3",
                        "adapter": "tests.evaluation.test_adapter:run_case",
                        "baseline_path": "evals/baselines/test-model.json",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    try:
        summary = run_evaluations(config_path, output_dir, "approved-run", update_baseline=True)
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        result = json.loads(
            (output_dir / "test-model" / "v3" / "approved-run.json").read_text(encoding="utf-8")
        )

        assert summary["status"] == "passed"
        assert baseline["model_version"] == "v3"
        assert len(baseline["dataset_sha256"]) == 64
        assert result["baseline_update"] == "updated"
        assert result["status"] == "passed"
    finally:
        dataset.unlink(missing_ok=True)
        config_path.unlink(missing_ok=True)
        baseline_path.unlink(missing_ok=True)


def test_dataset_change_requires_a_new_approved_baseline(tmp_path):
    root = Path(__file__).resolve().parents[2]
    dataset = root / "evals/datasets/test-agent.jsonl"
    config_path = root / "evals/test-models.json"
    output_dir = tmp_path / "results"
    baseline_path = root / "evals/baselines/test-model.json"
    dataset.write_text('{"id":"one","input":"changed question"}\n', encoding="utf-8")
    config_path.write_text(
        json.dumps(
            {
                "dataset": "evals/datasets/test-agent.jsonl",
                "models": [
                    {
                        "key": "test-model",
                        "name": "test/provider",
                        "version": "v4",
                        "adapter": "tests.evaluation.test_adapter:run_case",
                        "baseline_path": "evals/baselines/test-model.json",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    baseline_path.write_text(
        json.dumps({"model_key": "test-model", "dataset_sha256": "old-dataset", "metrics": {}}),
        encoding="utf-8",
    )

    try:
        summary = run_evaluations(config_path, output_dir, "dataset-change")
        assert summary["status"] == "failed"
        assert summary["models"][0]["error_type"] == "ValueError"
    finally:
        dataset.unlink(missing_ok=True)
        config_path.unlink(missing_ok=True)
        baseline_path.unlink(missing_ok=True)
