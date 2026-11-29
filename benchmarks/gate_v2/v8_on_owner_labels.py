from pathlib import Path

from evalbench.adapters.gate_checkers import checkers, checkers_v2
from evalbench.gate import load_and_check, load_pool, score

D = Path("datasets/patent-gate-v1")
c = load_and_check(D, is_ancestor=lambda x: True)
ch = {
    "v7": checkers()["v7"],
    "v8": checkers_v2()["v8"] if "v8" in checkers_v2() else list(checkers_v2().values())[-1],
}
r = score(c, ch, load_pool())
for n, x in r.items():
    print(
        n,
        "wrong-pass",
        round(x["wrong_pass_rate"], 4),
        "upper",
        round(x["wrong_pass_upper"], 4),
        "true-release",
        round(x["true_release"]["rate"], 4),
        x["verdict"],
        x["unweighted"],
    )
