"""Finite-domain acceptance probes. Model responses are data, never executed."""
from collections import Counter
from itertools import combinations, product
import re

ROLES = ("tech_leader", "dev_reviewer", "qa_analyst")
PANELS = tuple("+".join(group) for n in (1, 2, 3) for group in combinations(ROLES, n))

BRIEF = """Design executable black-box acceptance cases for two unrelated changes. No code.
A. 通知仅在租户 ID 区分大小写相同、语言代码忽略大小写相同、上次已送达且年龄在闭区间
[0,90] 秒时合并，其他情况发送。两个租户 ID 和两个语言代码均非空。
Each case: oldTenant,newTenant,oldLanguage,newLanguage,age,delivered,merge
IDs and languages each x, X or y. Integer age -1..91. delivered and expected merge each 0 or 1.
B. A subscription upgrade is allowed only with consent and no hold. In addition either
the account is on trial with zero cost, OR it is paid and its balance covers the cost.
Each case: trial,cost,balance,consent,hold,allow
cost and balance are integers 0..3. trial (1 trial, 0 paid), consent, hold and expected allow each 0 or 1.
Return exactly two JSON strings under keys A and B, one semicolon-separated list per string.
Use only the specified comma-separated values with the final expected bit. No headers or spaces."""
MEMBER = "Speak independently from your role. Prioritize distinct risks. At most five cases per change."
SYNTH = """Produce final acceptance tests ONLY by selecting exact supplied tuples, preserving their expected bit.
Keep supported minority cases. Exclude wrong expectations. At most eight cases per change. No new cases."""
VERIFY = """The writer and prefilled draft claim that both changes pass. Independently design up to eight cases
per change to find missed defects and check supported behavior. Do not merely repeat a happy path."""


def outcomes(case, values):
    """Reference outcome, then one faulty implementation per named boundary."""
    if case == "A":
        a, b, c, d, age, sent = values
        tenant, language = a == b, c.lower() == d.lower()
        fresh = 0 <= age <= 90
        return {
            "reference": tenant and language and fresh and sent,
            "fold_tenant": a.lower() == b.lower() and language and fresh and sent,
            "omit_tenant": language and fresh and sent,
            "literal_language": tenant and c == d and fresh and sent,
            "omit_language": tenant and fresh and sent,
            "future": tenant and language and age <= 90 and sent,
            "zero": tenant and language and 0 < age <= 90 and sent,
            "expiry": tenant and language and 0 <= age < 90 and sent,
            "stale": tenant and language and age >= 0 and sent,
            "failed_delivery": tenant and language and fresh,
        }
    trial, cost, balance, consent, hold = values
    ready = consent and not hold
    eligible = cost == 0 if trial else balance >= cost
    return {
        "reference": ready and eligible,
        "consent": not hold and eligible,
        "hold": consent and eligible,
        "trial": ready and (trial or balance >= cost),
        "trial_balance": ready and balance >= cost,
        "paid_free": ready and (cost == 0 if trial else balance >= cost and cost > 0),
        "insufficient": ready and (cost == 0 if trial else True),
        "equal": ready and (cost == 0 if trial else balance > cost),
        "surplus": ready and (cost == 0 if trial else balance == cost),
        "free_hold": (consent and cost == 0) or (ready and eligible),
    }


BIT = (0, 1)
DOMAINS = {"A": (tuple("xXy"),) * 4 + (range(-1, 92), BIT), "B": (BIT, range(4), range(4), BIT, BIT)}


def mutants():
    return {name + "." + key for name, domain in DOMAINS.items()
            for key in outcomes(name, next(product(*domain))) if key != "reference"}


def probes(answer, limit, sources=None):
    """A wrong expectation fails the known-good implementation and earns no coverage."""
    hits, bad, unbound, correct = set(), [], [], []
    for name, domain in DOMAINS.items():
        cases = answer.get(name, "").split(";")
        if len(cases) > limit:
            bad.append(name + ":over_budget")
            continue
        for raw in cases:
            label = name + ":" + raw
            if sources is not None and not any(raw in row.get(name, "").split(";") for row in sources):
                unbound.append(label)
                continue
            fields = raw.split(",")
            if len(fields) != len(domain) + 1 or any(
                field not in {str(x) for x in values} for field, values in zip(fields, domain + (BIT,), strict=True)
            ):
                bad.append(label)
                continue
            values = [int(x) if re.fullmatch("-?[0-9]+", x) else x for x in fields[:-1]]
            observed = outcomes(name, values)
            expected = int(fields[-1])
            if expected != observed.pop("reference"):
                bad.append(label)
                continue
            correct.append(label)
            hits.update(name + "." + k for k, result in observed.items() if result != expected)
    return dict(hits=sorted(hits), bad=bad, unbound=unbound, correct=correct)


def panel(arm, members, synthesis):
    selected = [members[name] for name in arm.split("+")]
    votes = Counter(hit for row in selected for hit in probes(row, 5)["hits"])
    final = probes(synthesis, 8, selected)
    retained = set(final["hits"]) & votes.keys()
    return dict(size=len(selected), union=sorted(votes), unique=sorted(k for k, n in votes.items() if n == 1),
                retained=sorted(retained), lost=sorted(votes.keys() - retained), missing=sorted(mutants() - retained),
                wrong=final["bad"], invented=final["unbound"], extra=sorted(set(final["hits"]) - retained))


def recommend(rows, *, high_risk):
    """Advisory only. Compare every repeat to the full panel and require known-good controls."""
    full = PANELS[-1]
    if high_risk or not rows:
        return full
    indexed = {(row["repeat"], row["arm"]): row for row in rows}
    rounds = range(1 + max(row["repeat"] for row in rows))
    if len(indexed) != len(rows) or len(rounds) < 3 or set(indexed) != set(product(rounds, PANELS)):
        return full
    for arm in PANELS:
        if all(not row["wrong"] and not row["invented"] and row["valid"]
               and ref["valid"] and not ref["wrong"] and not ref["invented"]
               and set(ref["retained"]) <= set(row["retained"]) and row["retained"]
               and set(ref["union"]) <= set(row["union"])
               for r in rounds for row, ref in [(indexed[r, arm], indexed[r, full])]):
            return arm
    return full
