def run_case(case, model):
    return {
        "answer": "The retry policy handles delayed webhook delivery.",
        "retrieved_document_ids": ["webhook-retries"],
        "citations": ["webhook-retries"],
        "tool_calls": ["search_policy"],
        "latency_ms": 12,
        "input_tokens": 10,
        "output_tokens": 8,
        "scores": {"faithfulness": 0.95},
    }
