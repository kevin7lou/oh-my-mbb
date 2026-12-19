"""Ship runtime resources in both source and wheel distributions."""

from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version, build_data):
        if version == "editable":
            return
        root = Path(self.root)
        package = root / "src" / "mbb_core"
        if (package / "schemas" / "engagement-state.schema.json").exists():
            # A wheel built from the sdist already has these resources.
            return
        repository = root.parent.parent
        target = Path("src/mbb_core" if self.target_name == "sdist" else "mbb_core")
        # Only ship public resources. Generated SOPs stay in the working tree.
        for pattern in (
            "schemas/*.schema.json",
            "knowledge/frameworks/*.yaml",
            "knowledge/frameworks/index.json",
            "knowledge/chart-archetypes/catalog.yaml",
            "knowledge/methods/channel-mix.md",
            "THIRD_PARTY_NOTICES.md",
        ):
            matches = sorted(repository.glob(pattern))
            if not matches:
                raise FileNotFoundError(f"Missing package resource: {pattern}")
            for path in matches:
                if path.resolve() != path:
                    raise ValueError(f"Refusing symlinked resource: {path.name}")
                relative = path.relative_to(repository)
                build_data["force_include"][str(path)] = (target / relative).as_posix()
