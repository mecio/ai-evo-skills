"""Small project-owned progression used by conversation boundary tests."""
from pathlib import Path

import yaml


def write_progression(project: Path, *, with_macro_areas: bool = False) -> None:
    config = project / ".ai-evo-prj/skills/config"
    config.mkdir(parents=True, exist_ok=True)
    stations = []
    for number in range(9):
        name = ("demo-recipe-04-implement-github-issue" if number == 4
                else f"demo-recipe-{number:02d}-station")
        skill = project / ".ai-evo-prj/skills/catalog/recipes" / name / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(f"---\nname: {name}\nmetadata:\n  ai-evo-kind: recipe\n---\n")
        station = {"id": f"{number:02d}", "session_prefix": f"{number:02d}-", "recipes": [name]}
        if with_macro_areas:
            station["macro_area"] = ("design" if number <= 3 else "development" if number == 4
                                     else "evaluation" if number <= 6 else "presentation")
        if number == 0:
            station["skip_when"] = {"later_started": True}
        elif number == 1:
            station["skip_when"] = {"completed": "02"}
        elif number == 6:
            station["skip_when"] = {"mode": {"station": "03", "artifact": "issue-{issue}-breakdown.json",
                                             "field": "mode", "equals": "single"}}
        stations.append(station)
    value = {"schema_version": 1,
             "profiles": {"supervised-branch-only": {"target": "07", "label_en": "published branch",
                                                     "label_it": "branch pubblicato"},
                          "supervised-draft-prs": {"target": "08", "label_en": "draft PRs",
                                                   "label_it": "PR draft"}},
             "stations": stations}
    if with_macro_areas:
        value["macro_areas"] = {
            "design": {"label_en": "design", "label_it": "progettazione"},
            "development": {"label_en": "development", "label_it": "sviluppo"},
            "evaluation": {"label_en": "evaluation", "label_it": "valutazione"},
            "presentation": {"label_en": "presentation", "label_it": "presentazione"},
        }
    (config / "progression.yaml").write_text(yaml.safe_dump(value, sort_keys=False))
