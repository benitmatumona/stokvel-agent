"""A Python model of the stokvel program's rules, used when Anchor is not installed.

This is NOT the on-chain program. It re-implements the same rules (programs/stokvel/
src/lib.rs) so the safety check still means something on a laptop without the Solana
toolchain, and the report says plainly that it ran in simulation mode.
"""

from agent.spec import GroupSpec


class RuleError(Exception):
    pass


class Group:
    def __init__(self, contribution: int, max_members: int):
        if contribution <= 0:
            raise RuleError("InvalidContribution")
        if not 2 <= max_members <= 20:
            raise RuleError("InvalidMemberLimit")
        self.contribution = contribution
        self.max_members = max_members
        self.members: list[str] = ["creator"]
        self.active = False
        self.completed = False
        self.contributed: dict[str, bool] = {}
        self.payout_index = 0
        self.vault = 0
        self.paid: dict[str, int] = {}

    def join(self, who: str):
        if self.active or self.completed:
            raise RuleError("GroupNotJoinable")
        if len(self.members) >= self.max_members:
            raise RuleError("GroupFull")
        if who in self.members:
            raise RuleError("AlreadyMember")
        self.members.append(who)

    def activate(self, who: str):
        if who != "creator":
            raise RuleError("NotCreator")
        if self.active or self.completed:
            raise RuleError("InvalidGroupState")
        if len(self.members) < 2:
            raise RuleError("NotEnoughMembers")
        self.active = True
        self.contributed = {m: False for m in self.members}

    def contribute(self, who: str):
        if not self.active or self.completed:
            raise RuleError("GroupNotActive")
        if who not in self.members:
            raise RuleError("NotMember")
        if self.contributed[who]:
            raise RuleError("AlreadyContributed")
        self.contributed[who] = True
        self.vault += self.contribution

    def payout(self, recipient: str):
        if not self.active or self.completed:
            raise RuleError("GroupNotActive")
        if not all(self.contributed.values()):
            raise RuleError("ContributionsIncomplete")
        if recipient != self.members[self.payout_index]:
            raise RuleError("WrongRecipient")
        amount = self.contribution * len(self.members)
        if self.vault < amount:
            raise RuleError("InsufficientEscrow")
        self.vault -= amount
        self.paid[recipient] = self.paid.get(recipient, 0) + amount
        self.contributed = {m: False for m in self.members}
        self.payout_index += 1
        if self.payout_index >= len(self.members):
            self.completed = True

    # The program deliberately has no withdraw or update instruction.
    def withdraw(self, who: str):
        raise RuleError("NoSuchInstruction")


def _rejects(label: str, fn, checks: list[dict]):
    try:
        fn()
    except RuleError:
        checks.append({"name": label, "passed": True})
    else:
        checks.append({"name": label, "passed": False})


def run_simulation(spec: GroupSpec) -> dict:
    """Run the group's own numbers through the rules and try the common attacks."""
    checks: list[dict] = []
    n, amount = spec.max_members, spec.contribution_lamports
    people = [f"member{i}" for i in range(1, n)]  # creator + n-1 others

    g = Group(amount, n)
    for p in people:
        g.join(p)
    _rejects("an outsider cannot join a full group", lambda: g.join("outsider"), checks)
    _rejects("a member cannot join twice", lambda: Group(amount, n).join("creator"), checks)
    _rejects("only the creator can activate", lambda: g.activate("member1"), checks)
    _rejects("nobody can contribute before activation", lambda: g.contribute("creator"), checks)
    g.activate("creator")
    _rejects("membership is locked after activation", lambda: g.join("late"), checks)
    _rejects("an outsider cannot contribute", lambda: g.contribute("outsider"), checks)

    g.contribute("creator")
    _rejects("nobody can contribute twice in a round", lambda: g.contribute("creator"), checks)
    _rejects("payout is blocked until everyone has paid", lambda: g.payout("creator"), checks)
    _rejects("the organiser cannot withdraw the pool", lambda: g.withdraw("creator"), checks)

    wrong_ok = True
    try:
        for round_no in range(n):
            for m in g.members:
                if not g.contributed[m]:
                    g.contribute(m)
            if g.vault != amount * n:
                wrong_ok = False
            wrong = g.members[(g.payout_index + 1) % n]
            try:
                g.payout(wrong)
                wrong_ok = False
            except RuleError:
                pass
            g.payout(g.members[g.payout_index])
    except RuleError as exc:
        checks.append({"name": f"a normal round runs to the end (stopped with {exc})", "passed": False})
    checks.append({"name": "payout cannot go to the wrong member", "passed": wrong_ok})
    checks.append({"name": f"all {n} rounds complete", "passed": g.completed})
    checks.append({"name": "every member is paid exactly once", "passed": all(g.paid.get(m) == amount * n for m in g.members)})
    checks.append({"name": "the vault ends at zero (nothing lost or kept back)", "passed": g.vault == 0})

    passed = all(c["passed"] for c in checks)
    failed = [c["name"] for c in checks if not c["passed"]]
    return {"passed": passed, "checks": checks, "failed": failed}
