import pathlib
import tempfile
import unittest

HACK = pathlib.Path(__file__).resolve().parents[1]

# Checkers that only work against live hosts and credentials the gate does not
# have. They stay off STEPS on purpose; every other checker must be reachable
# from hack/check-all.sh.
LIVE_ONLY = frozenset({"check_pihole_parity.py"})


def checkers(hack):
    """Every hack/check-*.sh and hack/check_*.py file in a tree."""
    files = sorted(hack.glob("check-*.sh")) + sorted(hack.glob("check_*.py"))
    return {path.name: path for path in files if path.is_file()}


def reachable_checkers(hack):
    """Checkers named by check-all.sh or by another reachable checker."""
    files = checkers(hack)
    seen = {"check-all.sh"}
    changed = True
    while changed:
        changed = False
        text = "\n".join(
            files[name].read_text(errors="ignore") for name in seen if name in files
        )
        for name in files:
            if name not in seen and name in text:
                seen.add(name)
                changed = True
    return seen


class CheckAllStepsTests(unittest.TestCase):
    def test_every_checker_is_wired_into_the_gate_or_on_the_live_only_allowlist(self):
        unwired = sorted(set(checkers(HACK)) - reachable_checkers(HACK) - LIVE_ONLY)
        self.assertEqual(
            [],
            unwired,
            "checker absent from hack/check-all.sh STEPS and from LIVE_ONLY",
        )

    def test_the_live_only_allowlist_names_real_checkers(self):
        for name in LIVE_ONLY:
            self.assertTrue((HACK / name).is_file(), name)

    def test_an_unwired_checker_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            hack = pathlib.Path(tmp)
            (hack / "check-all.sh").write_text(
                "#!/usr/bin/env bash\nSTEPS=(pytest)\n", encoding="utf-8"
            )
            (hack / "check-foo.sh").write_text(
                "#!/usr/bin/env bash\n", encoding="utf-8"
            )
            self.assertEqual(
                ["check-foo.sh"],
                sorted(set(checkers(hack)) - reachable_checkers(hack) - LIVE_ONLY),
            )
