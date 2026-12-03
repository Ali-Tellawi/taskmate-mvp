"""Fair task assignment for TaskMate (decisions D2, D3; rules BR-3, BR-4).

Plain, deterministic Python: the same input always gives the same output.
The AI never assigns owners; it only suggests tasks and weights.

Definitions (BR-3):
  workload(member) = sum of the weights (1-10) of the tasks the member owns
  average          = total assigned weight / number of active members
  balanced         = |workload - average| <= 10% of average
"""

BAND = 0.10  # +/-10 %


def deviation(load, average):
    """Signed deviation from the team average, as a fraction (0.08 = +8%)."""
    if average == 0:
        return 0.0
    return (load - average) / average


def balance_report(loads, unassigned_weight=0, band=BAND):
    """loads: {member_id: workload}. Returns a dict the UI and report use."""
    n = len(loads)
    total = sum(loads.values())
    average = total / n if n else 0
    members = []
    for mid in sorted(loads):
        dev = deviation(loads[mid], average)
        members.append({
            "member_id": mid,
            "load": loads[mid],
            "deviation": dev,
            "balanced": abs(dev) <= band + 1e-9,
        })
    return {
        "average": average,
        "total": total,
        "unassigned": unassigned_weight,
        "band": band,
        "members": members,
        "all_balanced": all(m["balanced"] for m in members) if members else False,
        "outside": [m["member_id"] for m in members if not m["balanced"]],
    }


def _skill(member, skill):
    return member["skills"].get(skill, 0)


def _max_abs_dev(loads):
    n = len(loads)
    avg = sum(loads.values()) / n
    if avg == 0:
        return 0.0
    return max(abs(l - avg) / avg for l in loads.values())


def assign(tasks, members, missing_members=0, band=BAND, initial_loads=None):
    """Assign owners to tasks.

    tasks:   list of {"id", "weight", "skill"}
    members: list of {"id", "skills": {skill: 1-5}}  (active members only)
    missing_members: invited members without a CV yet (BR-2).
        Their share stays Unassigned.
    initial_loads: {member_id: weight already agreed in earlier parts}. Only the new
        tasks are assigned, but balance is judged on the running total (C5).

    Returns {"assignment": {task_id: member_id or None}, "report": balance_report}

    Method:
      1. Sort tasks by weight (largest first), then id, so the run is deterministic.
      2. Each task goes to the member with the best skill match among those who
         stay within the capacity (average + band). Ties: lower load, then lower id.
         If nobody fits, the task goes to the lowest-loaded member, unless members
         are still missing, in which case it waits in Unassigned.
      3. Improvement pass: move or swap tasks between the most and least loaded
         members while that lowers the largest deviation.
    """
    if not members:
        return {"assignment": {t["id"]: None for t in tasks},
                "report": balance_report({}, sum(t["weight"] for t in tasks), band)}

    members = sorted(members, key=lambda m: m["id"])
    initial_loads = initial_loads or {}
    n_total = len(members) + missing_members
    total_weight = sum(t["weight"] for t in tasks) + sum(initial_loads.get(m["id"], 0) for m in members)
    target = total_weight / n_total
    capacity = target * (1 + band)

    loads = {m["id"]: initial_loads.get(m["id"], 0) for m in members}
    owner = {}
    order = sorted(tasks, key=lambda t: (-t["weight"], t["id"]))
    by_id = {m["id"]: m for m in members}

    for t in order:
        fits = [m for m in members if loads[m["id"]] + t["weight"] <= capacity + 1e-9]
        if fits:
            best = sorted(fits, key=lambda m: (-_skill(m, t["skill"]), loads[m["id"]], m["id"]))[0]
            owner[t["id"]] = best["id"]
            loads[best["id"]] += t["weight"]
        elif missing_members:
            owner[t["id"]] = None
        else:
            best = sorted(members, key=lambda m: (loads[m["id"]], -_skill(m, t["skill"]), m["id"]))[0]
            owner[t["id"]] = best["id"]
            loads[best["id"]] += t["weight"]

    # 3. improvement pass (bounded, deterministic).
    #    Among the moves/swaps that lower the largest deviation, take the one that
    #    costs the least skill fit (then the largest improvement), so balance is
    #    reached while keeping people on their strongest work types.
    weights = {t["id"]: t["weight"] for t in tasks}
    skill_of = {t["id"]: t["skill"] for t in tasks}

    def fit(tid, mid):
        return _skill(by_id[mid], skill_of[tid])

    for _ in range(300):
        if len(members) < 2:
            break
        current = _max_abs_dev(loads)
        if current <= band:
            break
        candidates = []
        ids = sorted(loads)
        for hi in ids:
            for lo in ids:
                if loads[hi] <= loads[lo]:
                    continue
                hi_tasks = sorted(tid for tid, o in owner.items() if o == hi)
                lo_tasks = sorted(tid for tid, o in owner.items() if o == lo)
                for a in hi_tasks:
                    trial = dict(loads)
                    trial[hi] -= weights[a]
                    trial[lo] += weights[a]
                    d = _max_abs_dev(trial)
                    if d < current - 1e-9:
                        loss = fit(a, hi) - fit(a, lo)
                        candidates.append((loss, round(d, 6), a, 0, hi, lo))
                    for b in lo_tasks:
                        if weights[a] <= weights[b]:
                            continue
                        trial = dict(loads)
                        trial[hi] += weights[b] - weights[a]
                        trial[lo] += weights[a] - weights[b]
                        d = _max_abs_dev(trial)
                        if d < current - 1e-9:
                            loss = fit(a, hi) - fit(a, lo) + fit(b, lo) - fit(b, hi)
                            candidates.append((loss, round(d, 6), a, b, hi, lo))
        if not candidates:
            break
        loss, d, a, b, hi, lo = min(candidates)
        owner[a] = lo
        loads[hi] -= weights[a]
        loads[lo] += weights[a]
        if b:
            owner[b] = hi
            loads[hi] += weights[b]
            loads[lo] -= weights[b]

    unassigned = sum(weights[tid] for tid, o in owner.items() if o is None)
    return {"assignment": owner, "report": balance_report(loads, unassigned, band)}
