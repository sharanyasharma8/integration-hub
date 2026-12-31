# Evaluation datasets

Add the complete regression suite as `agent.jsonl` (or change the `dataset`
path in `models.json`). Each non-empty line must be one JSON object with a
unique `id` and an `input` string. Optional reference fields enable the
corresponding deterministic metrics:

```json
{
  "id": "policy-lookup-001",
  "input": "Which policy covers a delayed webhook delivery?",
  "expected_answer": "The delivery retry policy controls delayed webhook delivery.",
  "expected_keywords": ["retry policy", "webhook delivery"],
  "expected_document_ids": ["webhook-retries"],
  "required_citations": ["webhook-retries"],
  "expected_tools": ["search_policy"]
}
```

Use one JSON object per line, without commas between records. Keep expected
answers, document IDs, citations, and tool names reviewed and stable. The
example above documents the format; it is not an active benchmark case.
