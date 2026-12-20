"""The optimize solver must stay exact while scaling past brute force."""

import tempfile
import unittest
from pathlib import Path

from skillock.engine import Options, discover, estimate_tokens, load_skill
from skillock.graph import Edge, Graph
from skillock.solve import solve


def _skills(root, specs):
    for name, description in specs:
        directory = root / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {description}\n---\n\nbody\n",
            encoding="utf-8",
        )
    return [load_skill(path) for path in discover([root])]


class SolverTest(unittest.TestCase):
    def test_budget_picks_the_cheapest_skills_among_many(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            specs = [(f"s{i:03d}", "j" * (4 * (5 + (i % 10)))) for i in range(40)]
            skills = _skills(root, specs)
            budget = 100
            ranked = sorted(
                (
                    estimate_tokens(skill.name) + estimate_tokens(skill.description),
                    str(skill.path),
                    skill.name,
                )
                for skill in skills
            )
            spent = 0
            expected = []
            for cost, _path, name in ranked:
                if spent + cost > budget:
                    break
                spent += cost
                expected.append(name)

            plan = solve(skills, Options(startup_budget=budget))

            self.assertEqual(len(plan.kept), len(expected))
            self.assertEqual(plan.startup_tokens, spent)
            self.assertEqual(sorted(skill.name for skill in plan.kept), sorted(expected))

    def test_hard_conflicts_keep_one_skill_per_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            specs = [(f"s{i:03d}", "use " + "k" * 40) for i in range(30)]
            skills = _skills(root, specs)
            edges = [Edge("pin-conflict", True, 2 * k, 2 * k + 1, f"pair {k}") for k in range(15)]

            plan = solve(skills, Options(startup_budget=10_000), graph=Graph(edges=edges))

            self.assertEqual(len(plan.kept), 15)
            self.assertEqual({skill.name for skill in plan.kept}, {f"s{2 * k:03d}" for k in range(15)})


if __name__ == "__main__":
    unittest.main()
