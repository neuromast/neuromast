from datetime import UTC, datetime

import neuromast

for fact in neuromast.observe():
    age_s = (datetime.now(UTC) - datetime.fromisoformat(str(fact["observed"]))).total_seconds()
    unit = fact.get("unit", "(no unit)")
    origin = "simulated" if fact.get("simulated") else "real"
    print(fact["fact"], fact["value"], unit, f"{age_s:.1f} s old", fact["kind"], origin)
    print("  from", fact["producer"])
