from collections import defaultdict, deque

from lib.clock import parse_utc
from lib.runevent import column_lineage_facet, dataset, to_wire
from lib.types import ColumnEdge, ColumnRef, DatasetRef, ImpactResult, RunContext


def reachable(origin: ColumnRef, edges: set[ColumnEdge]) -> dict[ColumnRef, list[ColumnRef]]:
    """Cấp sẵn: duyệt theo chiều rộng, trả {cột tới được: đường đi từ origin}, kể cả origin."""
    neighbors = defaultdict(list)
    for edge in sorted(edges):
        neighbors[edge.source].append(edge.target)
    visited = {origin: [origin]}
    queue = deque([origin])
    while queue:
        node = queue.popleft()
        for child in neighbors[node]:
            if child not in visited:
                visited[child] = visited[node] + [child]
                queue.append(child)
    return visited


def build_run_event(context: RunContext, event_type: str, inputs: list[DatasetRef],
                    outputs: list[DatasetRef], column_edges: list[ColumnEdge]) -> dict:
    if event_type not in {"START", "COMPLETE", "FAIL"}:
        raise ValueError("Loại sự kiện lineage chưa được hỗ trợ")
    sources = [dataset(ref) for ref in sorted(inputs)]
    if event_type == "COMPLETE":
        targets = [dataset(ref, column_lineage_facet(ref, column_edges)) for ref in sorted(outputs)]
    else:
        targets = []
    return to_wire(context, event_type, sources, targets)


def trace_impact(events: list[dict], origin: ColumnRef, run_ids: set[str],
                 expected_edges: set[ColumnEdge]) -> ImpactResult:
    by_run: dict[str, list[dict]] = defaultdict(list)
    for event in events:
        run_id = event["run"]["runId"]
        if run_id in run_ids:
            by_run[run_id].append(event)

    observed: set[ColumnEdge] = set()
    for group in by_run.values():
        ordered = sorted(group, key=lambda e: parse_utc(e["eventTime"]))
        if len(ordered) != 2:
            continue
        start_ev, complete_ev = ordered
        if start_ev["eventType"] != "START" or complete_ev["eventType"] != "COMPLETE":
            continue
        start_job = (start_ev["job"]["namespace"], start_ev["job"]["name"])
        complete_job = (complete_ev["job"]["namespace"], complete_ev["job"]["name"])
        if start_job != complete_job:
            continue

        for out in complete_ev.get("outputs", []):
            fields = out.get("facets", {}).get("columnLineage", {}).get("fields", {})
            for target_field, info in fields.items():
                target = ColumnRef(out["namespace"], out["name"], target_field)
                for src in info.get("inputFields", []):
                    source = ColumnRef(src["namespace"], src["name"], src["field"])
                    observed.add(ColumnEdge(source, target))

    coverage = f"{len(observed & expected_edges)}/{len(expected_edges)}"
    confirmed = reachable(origin, observed)
    possible = reachable(origin, observed | expected_edges)

    impacts: dict[str, str] = {}
    paths: dict[str, list[ColumnRef]] = {}
    for col, path in possible.items():
        if col == origin:
            continue
        key = f"{col.name}/{col.field}"
        if col in confirmed:
            impacts[key] = "CONFIRMED_IMPACT"
            paths[key] = confirmed[col]
        else:
            impacts[key] = "POSSIBLE_IMPACT"
            paths[key] = path

    return ImpactResult(
        coverage=coverage,
        observed_edges=sorted(observed),
        impacts=impacts,
        paths=paths,
    )