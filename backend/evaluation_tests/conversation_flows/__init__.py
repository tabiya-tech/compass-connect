"""
Evaluations for the declarative conversation flow harness (``app.conversation_flows``).

Two layers live here and in ``app/conversation_flows/test_eval_*.py``:

* **Layer A**, next to the harness code, is deterministic and runs in every CI run. It proves the
  harness follows its spec, that changing the spec changes the conversation, and that a flow never
  reaches recommendations.
* **Layer B**, this package, runs whole conversations against real models with simulated jobseekers
  and scores them. It is marked ``evaluation_test`` and runs on demand or nightly.

See ``README.md`` for how to run either one and how to add a persona.
"""
