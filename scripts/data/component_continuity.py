"""Independent per-exchange balances for disconnected, externally forced SWMM components."""
from collections import defaultdict
from math import isclose, isfinite


class ComponentContinuity:
    def __init__(self, components, initial_storage, outfall, tolerance_m3, limit_percent):
        if sum(outfall in c["node_ids"] for c in components) != 1:
            raise ValueError("Component budget requires exactly one modeled external discharge boundary")
        self.components = components
        self.initial = initial_storage.copy()
        self.previous = initial_storage.copy()
        self.outfall = outfall
        self.last_outflow = 0.
        self.tolerance = tolerance_m3
        self.limit_percent = limit_percent
        self.total_in = defaultdict(float)
        self.total_out = defaultdict(float)
        self.unresolved = set()
        self.interval_exceedances = set()
        self.rows = []

    def record(self, end, admitted, flooded, storage, native_outflow):
        outflow = native_outflow - self.last_outflow
        self.last_outflow = native_outflow
        for component in self.components:
            key = component["component_id"]
            incoming = sum(admitted[n] for n in component["node_ids"])
            flood = sum(flooded[n] for n in component["node_ids"])
            discharge = outflow if self.outfall in component["node_ids"] else 0.
            old, new = self.previous[key], storage[key]
            if not all(map(isfinite, (incoming, flood, discharge, old, new))):
                raise ValueError("Non-finite component flux or storage")
            self.total_in[key] += incoming
            self.total_out[key] += flood + discharge
            residual = old + incoming - flood - discharge - new
            cumulative = self.initial[key] + self.total_in[key] - self.total_out[key] - new
            limit = max(self.tolerance, (self.initial[key] + self.total_in[key])*self.limit_percent/100)
            interval_limit = max(self.tolerance, (old + incoming)*self.limit_percent/100)
            if abs(residual) > interval_limit:
                self.interval_exceedances.add(key)
            if abs(cumulative) > limit:
                self.unresolved.add(key)
            self.rows.append(dict(end=end, component_id=key, initial_storage_m3=old, final_storage_m3=new,
                                  admitted_m3=incoming, flooding_m3=flood, outfall_m3=discharge,
                                  residual_m3=residual, interval_limit_m3=interval_limit,
                                  cumulative_residual_m3=cumulative, cumulative_limit_m3=limit))
        self.previous = storage.copy()

    def reconciles(self, budgets):
        # Event budgets are independently integrated from all native node samples.
        sums = defaultdict(float)
        for row in self.rows:
            sums[row["component_id"]] += row["residual_m3"]
        return set(sums) == {b["component_id"] for b in budgets} and all(
            isclose(sums[b["component_id"]], b["residual_m3"], rel_tol=0, abs_tol=self.tolerance)
            for b in budgets)
