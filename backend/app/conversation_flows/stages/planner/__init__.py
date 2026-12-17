"""
Stage 4: the flow planner.

Pure Python. No I/O, no LLM, no ``ISkillLinker``. Given the state before and after Stage 3 plus the
Extractor's result, the planner settles what the previous question achieved, checks the hard stops,
walks the priority cascade (spec section 5.3 step 4) and returns a single :class:`NextDirective`
together with the experiences the orchestrator should link skills for.

Nothing here is flow-specific: every topic, type, question and label comes from the pinned bundle.
Each step of a turn lives in its own module:

- :mod:`.diff`: step 1, what Stage 3 changed in the ledger.
- :mod:`.settle`: step 2, what the previous question achieved.
- :mod:`.cascade`: steps 3 and 4, the hard stops and the priority cascade, including the strategies.
- :mod:`.depth`: which experience the next depth question is about.
- :mod:`.apply`: steps 5 to 7, turn tracking, skill-linking milestones and the finish reason.
- :mod:`.directives`: the directive each kind of move produces.
"""
from app.conversation_flows.stages.planner.reasons import PLANNER_REASONS, PlannerReason
from app.conversation_flows.stages.planner.yaml_flow_planner import YamlFlowPlanner

__all__ = ["PLANNER_REASONS", "PlannerReason", "YamlFlowPlanner"]
