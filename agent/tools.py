import json
import os
import shutil
import subprocess

from agent import config
from agent.session import AgentSession, SessionState
from agent.simulation import run_simulation

# Test mode: tool calls are recorded instead of executed, so automated
# tests can never run a validator or touch a network.
RECORDED_CALLS: list[dict] = []


_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _clean_error(text: str) -> str:
    """The useful tail of a tool's error output, without library noise."""
    lines = [ln.strip() for ln in (text or "").splitlines()
             if ln.strip() and "Failed to load bindings" not in ln]
    return " ".join(lines)[-500:] or "the deploy command gave no details"


class GateError(Exception):
    pass


def deployment_allowed(
    explicit_approval: bool,
    tests_passed: bool,
) -> bool:
    """
    Deployment requires both explicit user approval
    and successful tests.
    """
    return explicit_approval and tests_passed


def toolchain_missing(command: str) -> str | None:
    """Name of the first program in `command` that is not installed, else None."""
    program = command.split()[0] if command.split() else ""
    return program if program and shutil.which(program) is None else None


def run_attack_tests(session: AgentSession) -> dict:
    """Run the attack tests for an approved session.

    Real Anchor tests when the Solana toolchain is installed. Otherwise a Python
    simulation of the program's rules, clearly labelled. It never raises for a
    missing tool: the person gets a report they can read.
    """
    if session.state != SessionState.APPROVED or not session.explicit_approval:
        raise GateError("Tests run only after explicit approval.")

    if config.TEST_MODE:
        RECORDED_CALLS.append({"tool": "run_attack_tests", "session": session.session_id})
        report = {"passed": True, "mode": "recorded", "output": ""}
    elif toolchain_missing(config.ANCHOR_TEST_COMMAND) is None:
        try:
            proc = subprocess.run(
                config.ANCHOR_TEST_COMMAND.split(),
                capture_output=True, text=True, timeout=900,
            )
            report = {
                "passed": proc.returncode == 0,
                "mode": "local-validator",
                "output": (proc.stdout + proc.stderr)[-4000:],
            }
        except subprocess.TimeoutExpired:
            report = {"passed": False, "mode": "local-validator",
                      "output": "The Anchor tests took longer than 15 minutes and were stopped."}
        except OSError as exc:
            report = {"passed": False, "mode": "local-validator", "output": f"Could not start the tests: {exc}"}
    else:
        sim = run_simulation(session.spec)
        report = {
            "passed": sim["passed"],
            "mode": "simulation",
            "output": (
                f"'{toolchain_missing(config.ANCHOR_TEST_COMMAND)}' is not installed, so the rules were "
                "checked in a simulation instead of on a local validator. "
                + ("All %d checks passed." % len(sim["checks"]) if sim["passed"]
                   else "Failed: " + "; ".join(sim["failed"]))
            ),
            "checks": sim["checks"],
        }

    session.test_report = report
    session.tests_passed = report["passed"]
    session.tests_rules_hash = (
        session.spec.rules_hash() if report["passed"] else None
    )
    return report


def deploy_group(session: AgentSession) -> dict:
    """Create the group on devnet. Refused in code unless the gate is open."""
    if not (session.can_deploy and deployment_allowed(
        session.explicit_approval, session.tests_passed
    )):
        raise GateError("Deployment requires approval and passing tests.")

    spec = session.spec
    call = {
        "tool": "deploy_group",
        "group_id": spec.group_id,
        "contribution_lamports": spec.contribution_lamports,
        "max_members": spec.max_members,
        "rules_hash": spec.rules_hash(),
        "cluster": "devnet",
    }

    if config.TEST_MODE:
        RECORDED_CALLS.append(call)
        result = {**call, "signature": "recorded", "mode": "recorded"}
    else:
        missing = toolchain_missing(config.DEPLOY_COMMAND)
        if missing:
            raise RuntimeError(
                f"Deploying needs '{missing}', which is not installed on the server. "
                "Install Node/Yarn and the Solana tools (see the README), then try again."
            )
        if "deploy_group.mjs" in config.DEPLOY_COMMAND and not os.path.exists(
            os.path.join(_ROOT, "node_modules", "@solana", "web3.js")
        ):
            raise RuntimeError(
                "The Solana libraries are not installed on the server. Run `yarn install` in the "
                "project folder (on Render, add it to the build command), then try again."
            )
        try:
            proc = subprocess.run(
                config.DEPLOY_COMMAND.split() + [
                    spec.group_id,
                    str(spec.contribution_lamports),
                    str(spec.max_members),
                    spec.rules_hash(),
                ],
                capture_output=True, text=True, timeout=180, cwd=_ROOT, env=os.environ.copy(),
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("Deploy timed out after 3 minutes. Nothing was recorded.")
        except OSError as exc:
            raise RuntimeError(f"Could not start the deploy command: {exc}")
        if proc.returncode != 0:
            raise RuntimeError(f"Deploy failed: {_clean_error(proc.stderr or proc.stdout)}")
        try:
            result = {**call, **json.loads(proc.stdout.strip().splitlines()[-1]), "mode": "devnet"}
        except (ValueError, IndexError):
            raise RuntimeError("Deploy ran but did not return a transaction. Check the server log.")

    session.deployment = result
    session.state = SessionState.DEPLOYED
    return result
