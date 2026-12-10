"""Read only current-turn recipe receipts; recompute before presenting to a human."""
import json
from pathlib import Path
from .recipe_runtime import advance_recipe
from .execution import ExecutionError


def recipe_presentations(directory: Path, *, include_host=False) -> list[str]:
    directories = sorted(directory.glob('host-recipe-*')) if include_host else [directory]
    presentations = []
    for folder in directories:
        if folder.is_symlink() or not folder.is_dir():
            continue
        paths = [folder / name for name in ('plan.json', 'results.json', 'complete.json')]
        if any(path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024 for path in paths):
            continue
        try:
            plan, journal, receipt = [json.loads(path.read_text(encoding='utf-8')) for path in paths]
            transition = advance_recipe({'plan': plan, 'results': journal['results']})
            if transition['status'] != 'complete' or receipt.get('status') != 'complete' or receipt.get('output') != transition['output']:
                continue
            text = transition.get('presentations', {}).get('discord')
            if isinstance(text, str) and text.strip():
                presentations.append(text.strip())
        except (OSError, ValueError, KeyError, TypeError, ExecutionError):
            continue
    return presentations
