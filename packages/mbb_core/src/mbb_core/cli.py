"""Unified ``mbb`` CLI entrypoint.

Subcommands::

    mbb compile   Compile Scene-Graph IR JSON into PPTX / SVG / offline HTML
    mbb etl       Profile sources, run deterministic ETL, verify formulas
    mbb qa        Run Gate 1 / Gate 2 / Gate 3 / combined QA report
    mbb sop       Crystallize, list, or roll back local SOP skills
    mbb distill   Reverse-engineer reference exhibits

Subcommand dependencies are loaded on demand.
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

__all__ = ["main", "build_parser"]

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _version() -> str:
    if __package__:
        from . import __version__

        return __version__

    # Direct invocation from the source tree has no package context.
    import tomllib

    manifest = Path(__file__).resolve().parents[2] / "pyproject.toml"
    if not manifest.is_file():
        return "unknown"
    with manifest.open("rb") as stream:
        return tomllib.load(stream)["project"]["version"]


def _load_json(path: str | Path) -> Any:
    target = Path(path).expanduser()
    if not target.is_file():
        raise FileNotFoundError(f"JSON input not found: {target}")
    return json.loads(target.read_text(encoding="utf-8"))


def _write_json(path: str | Path, payload: Any) -> Path:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    return target


def _emit_result(
    result: Any,
    *,
    as_json: bool = False,
    out_path: str | Path | None = None,
    summary_lines: Iterable[str] | None = None,
) -> None:
    payload = result.to_dict() if hasattr(result, "to_dict") else result
    if out_path:
        written = _write_json(out_path, payload)
        if not as_json:
            print(f"Wrote {written}")
    if as_json or not out_path:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    elif summary_lines:
        for line in summary_lines:
            print(line)


def _missing_module(module_name: str, feature: str) -> int:
    print(
        f"mbb: {feature} requires module {module_name!r}, which is not available in this checkout yet. "
        "Run 'mbb --help' for available commands.",
        file=sys.stderr,
    )
    return 1


def _import_lazy(module_name: str, *, feature: str) -> Any | None:
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        missing = exc.name or module_name
        if missing == module_name or module_name.startswith(missing + ".") or missing.startswith(module_name):
            _missing_module(module_name, feature)
            return None
        raise
    except Exception as exc:
        print(f"mbb: failed to import {module_name!r} for {feature}: {exc}", file=sys.stderr)
        return None


def _find_callable(
    module_names: Iterable[str],
    attr_names: Iterable[str],
    *,
    feature: str,
) -> tuple[Callable[..., Any] | None, Any | None]:
    for module_name in module_names:
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError:
            continue
        except Exception:
            continue
        for attr in attr_names:
            candidate = getattr(module, attr, None)
            if callable(candidate):
                return candidate, module
    return None, None


def _call_with_supported_kwargs(
    fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]
) -> Any:
    """Call *fn* passing only kwargs its signature accepts (and no required omissions)."""
    import inspect

    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*args, **kwargs)
    accepts_var_kw = any(
        param.kind == inspect.Parameter.VAR_KEYWORD
        for param in signature.parameters.values()
    )
    if accepts_var_kw:
        return fn(*args, **kwargs)
    filtered = {
        key: value
        for key, value in kwargs.items()
        if key in signature.parameters
        and value is not None
        and signature.parameters[key].kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return fn(*args, **filtered)


# ---------------------------------------------------------------------------
# compile
# ---------------------------------------------------------------------------


def _cmd_compile(args: argparse.Namespace) -> int:
    parser = getattr(args, "_parser", None)
    input_arg = args.input or getattr(args, "input_pos", None)
    if not input_arg:
        if parser is not None:
            parser.print_help()
        return 0
    args.input = input_arg
    if args.profile:
        tokens = _import_lazy("mbb_core.tokens", feature="mbb compile --profile")
        if tokens is None:
            return 1
        try:
            tokens.get_profile(args.profile)
        except Exception as exc:
            available = ", ".join(sorted(getattr(tokens, "STYLE_PROFILES", {}).keys()))
            print(f"mbb compile: unknown profile {args.profile!r}: {exc}; available: {available}", file=sys.stderr)
            return 1
    if args.brand_color and not _HEX_RE.match(args.brand_color):
        print(
            f"mbb compile: --brand-color must be #RRGGBB, got {args.brand_color!r}",
            file=sys.stderr,
        )
        return 1
    data = _load_json(args.input)
    input_path = Path(args.input).expanduser().resolve()
    is_plan = isinstance(data, dict) and (
        data.get("artifact_kind") == "slide-compilation-plan"
        or (
            isinstance(data.get("slides"), list)
            and "canvas" not in data
            and data.get("schema_version") in (None, "oh-my-mbb.engagement.v1")
        )
    )
    if is_plan:
        compiler = _import_lazy("mbb_core.compiler", feature="mbb compile 04-slides.json")
        if compiler is None:
            return 1
        compile_plan_to_deck = getattr(compiler, "compile_plan_to_deck", None)
        if not callable(compile_plan_to_deck):
            return _missing_module(
                "mbb_core.compiler.compile_plan_to_deck",
                "mbb compile 04-slides.json",
            )
        base_dir_arg = getattr(args, "base_dir", None)
        base_dir = (
            Path(base_dir_arg).expanduser().resolve()
            if base_dir_arg
            else input_path.parent
        )
        try:
            deck = _call_with_supported_kwargs(
                compile_plan_to_deck,
                (data,),
                {
                    "base_dir": str(base_dir),
                    "profile_id": args.profile,
                    "brand_color": args.brand_color,
                    "aspect_ratio": args.aspect_ratio,
                },
            )
        except Exception as exc:
            print(f"mbb compile: semantic plan compilation failed: {exc}", file=sys.stderr)
            return 1
    else:
        ir_module = _import_lazy("mbb_core.ir.nodes", feature="mbb compile")
        if ir_module is None:
            return 1
        try:
            deck = ir_module.SceneDeck.from_dict(data)
        except Exception as exc:
            print(
                "mbb compile: input must be Scene-Graph IR JSON "
                f"(schema oh-my-mbb.scene-graph.v1) or 04-slides.json: {exc}",
                file=sys.stderr,
            )
            return 1
    try:
        deck.validate()
    except Exception as exc:
        print(f"mbb compile: Scene-Graph IR validation failed: {exc}", file=sys.stderr)
        return 1

    targets = _import_lazy("mbb_core.targets", feature="mbb compile")
    if targets is None:
        return 1
    out_dir = Path(args.out_dir).expanduser() if args.out_dir else None
    if out_dir is None and not (args.pptx or args.html or args.svg_dir):
        out_dir = input_path.parent / "build"
    pptx_path = Path(args.pptx).expanduser() if args.pptx else (
        (out_dir / "deck.pptx") if out_dir else None
    )
    html_path = Path(args.html).expanduser() if args.html else (
        (out_dir / "deck.html") if out_dir else None
    )
    svg_dir = Path(args.svg_dir).expanduser() if args.svg_dir else (
        (out_dir / "svg") if out_dir else None
    )

    outputs: dict[str, Any] = {}
    try:
        if not args.no_pptx and pptx_path is not None:
            compile_pptx = getattr(targets, "compile_pptx", None) or getattr(targets, "emit_pptx", None)
            if not callable(compile_pptx):
                return _missing_module("mbb_core.targets.pptx_target", "mbb compile --pptx")
            pptx_kwargs: dict[str, Any] = {}
            if args.template:
                pptx_kwargs["template_path"] = args.template
            produced = _call_with_supported_kwargs(compile_pptx, (deck, str(pptx_path)), pptx_kwargs)
            outputs["pptx"] = str(produced or pptx_path)
        if not args.no_svg and svg_dir is not None:
            compile_svg = getattr(targets, "compile_svg", None)
            if not callable(compile_svg):
                return _missing_module("mbb_core.targets.svg_html_target", "mbb compile --svg-dir")
            produced = compile_svg(deck, str(svg_dir))
            outputs["svg_dir"] = str(svg_dir)
            outputs["svg_count"] = len(produced) if isinstance(produced, list) else None
        if not args.no_html and html_path is not None:
            compile_html = getattr(targets, "compile_html", None)
            if not callable(compile_html):
                return _missing_module("mbb_core.targets.svg_html_target", "mbb compile --html")
            html_kwargs = {"article": bool(args.article), "title": deck.deck_id}
            produced = _call_with_supported_kwargs(compile_html, (deck, str(html_path)), html_kwargs)
            outputs["html"] = str(produced or html_path)
    except Exception as exc:
        print(f"mbb compile: failed: {exc}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "passed": True,
                "deck_id": deck.deck_id,
                "input_kind": "slide-compilation-plan" if is_plan else "scene-graph-ir",
                "profile": args.profile,
                "brand_color": args.brand_color,
                "aspect_ratio": args.aspect_ratio,
                "outputs": outputs,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )
    return 0


# ---------------------------------------------------------------------------
# etl
# ---------------------------------------------------------------------------


def _cmd_etl_profile(args: argparse.Namespace) -> int:
    if not args.paths:
        parser = getattr(args, "_parser", None)
        if parser is not None:
            parser.print_help()
        return 0
    etl = _import_lazy("mbb_core.etl", feature="mbb etl profile")
    if etl is None:
        return 1
    result = etl.profile_sources(args.paths)
    if args.out:
        written = _write_json(args.out, result)
        print(f"Wrote {written}")
    if args.json or not args.out:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


def _cmd_etl_run(args: argparse.Namespace) -> int:
    if not args.spec:
        parser = getattr(args, "_parser", None)
        if parser is not None:
            parser.print_help()
        return 0
    spec_path = Path(args.spec).expanduser().resolve()
    spec = _load_json(spec_path)
    if not isinstance(spec, dict):
        print("mbb etl run: spec JSON must be an object", file=sys.stderr)
        return 1
    sources = spec.get("sources")
    fetch_spec = spec.get("fetch_spec")
    screening_spec = spec.get("screening_spec")
    if sources is None or fetch_spec is None:
        print("mbb etl run: spec JSON requires 'sources' and 'fetch_spec'", file=sys.stderr)
        return 1
    # Resolve relative source paths against the spec file directory.
    resolved_sources: dict[str, Any] = {}
    for alias, value in sources.items():
        if isinstance(value, dict):
            new_value = dict(value)
            for key in ("path", "file", "file_path"):
                if isinstance(new_value.get(key), str) and not Path(new_value[key]).is_absolute():
                    new_value[key] = str((spec_path.parent / new_value[key]).resolve())
            resolved_sources[alias] = new_value
        elif isinstance(value, str) and not Path(value).is_absolute():
            resolved_sources[alias] = str((spec_path.parent / value).resolve())
        else:
            resolved_sources[alias] = value
    etl = _import_lazy("mbb_core.etl", feature="mbb etl run")
    if etl is None:
        return 1
    result = etl.run_pipeline(resolved_sources, fetch_spec, screening_spec)
    payload = result.to_dict()
    if args.replay_script:
        written = etl.emit_replay_script(
            args.replay_script, resolved_sources, fetch_spec, screening_spec
        )
        payload["replay_script"] = str(written)
    if args.out:
        written = _write_json(args.out, payload)
        print(f"Wrote {written}")
    if args.json or not args.out:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


def _cmd_etl_verify(args: argparse.Namespace) -> int:
    if not args.spec:
        parser = getattr(args, "_parser", None)
        if parser is not None:
            parser.print_help()
        return 0
    spec = _load_json(args.spec)
    checks = spec.get("checks") if isinstance(spec, dict) else spec
    if not isinstance(checks, list):
        print("mbb etl verify: spec JSON requires a 'checks' list", file=sys.stderr)
        return 1
    etl = _import_lazy("mbb_core.etl", feature="mbb etl verify")
    if etl is None:
        return 1
    report = etl.verify_formulas(checks, tolerance=args.tolerance)
    payload = report.to_dict() if hasattr(report, "to_dict") else report
    if args.out:
        written = _write_json(args.out, payload)
        print(f"Wrote {written}")
    if args.json or not args.out:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    passed = bool(payload.get("passed", False)) if isinstance(payload, dict) else False
    return 0 if passed else 1


# ---------------------------------------------------------------------------
# qa
# ---------------------------------------------------------------------------


def _qa_emit(result: Any, args: argparse.Namespace) -> int:
    payload = result.to_dict()
    if args.out:
        written = _write_json(args.out, payload)
        if not args.json:
            print(f"Wrote {written}")
    if args.json or not args.out:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    elif not args.out:
        print(f"{result.gate}: {'PASS' if result.passed else 'FAIL'} "
              f"({len(result.issues)} issues, {result.checked_slides} slides)")
    return 0 if result.passed else 1


def _cmd_qa_gate1(args: argparse.Namespace) -> int:
    if not args.slides:
        parser = getattr(args, "_parser", None)
        if parser is not None:
            parser.print_help()
        return 0
    qa = _import_lazy("mbb_core.qa", feature="mbb qa gate1")
    if qa is None:
        return 1
    ledger = _load_json(args.evidence) if args.evidence else None
    slides_data = _load_json(args.slides)
    result = qa.run_epistemic_gate(
        slides_data,
        ledger,
        require_unit_line=not args.no_require_unit_line,
    )
    code = _qa_emit(result, args)
    if not args.out and not args.json:
        print(f"mbb qa gate1: {'PASS' if result.passed else 'FAIL'} "
              f"({len(result.issues)} issues, {result.checked_slides} slides)")
    return code


def _cmd_qa_gate2(args: argparse.Namespace) -> int:
    if not args.target and not args.pptx:
        parser = getattr(args, "_parser", None)
        if parser is not None:
            parser.print_help()
        return 0
    qa = _import_lazy("mbb_core.qa", feature="mbb qa gate2")
    if qa is None:
        return 1
    if args.target:
        target_path = Path(args.target).expanduser()
        if target_path.suffix.lower() == ".pptx":
            target: Any = {"pptx_path": str(target_path.resolve())}
        else:
            target = _load_json(target_path)
    else:
        target = {"pptx_path": str(Path(args.pptx).expanduser().resolve())}
    result = qa.run_geometry_gate(
        target,
        tolerance=args.tolerance,
        pptx_path=args.pptx,
    )
    code = _qa_emit(result, args)
    if not args.out and not args.json:
        print(f"mbb qa gate2: {'PASS' if result.passed else 'FAIL'} "
              f"({len(result.issues)} issues, {result.checked_slides} slides)")
    return code


def _cmd_qa_gate3(args: argparse.Namespace) -> int:
    if not args.pptx:
        parser = getattr(args, "_parser", None)
        if parser is not None:
            parser.print_help()
        return 0
    qa = _import_lazy("mbb_core.qa", feature="mbb qa gate3")
    if qa is None:
        return 1
    ir_deck = _load_json(args.ir) if args.ir else None
    result = qa.run_gate3(
        args.pptx,
        ir_deck=ir_deck,
        renders_dir=args.renders_dir,
        contact_sheet_path=args.contact_sheet,
        include_renders=not args.no_renders,
        keep_resident=args.keep_resident,
        columns=args.columns,
        dpi=args.dpi,
        renderer=args.renderer,
    )
    code = _qa_emit(result, args)
    if not args.out and not args.json:
        print(f"mbb qa gate3: {'PASS' if result.passed else 'FAIL'} "
              f"({len(result.issues)} issues, total {result.metrics.get('total_ms')} ms)")
    return code


def _cmd_qa_run(args: argparse.Namespace) -> int:
    if not (
        args.slides
        or args.scene
        or args.pptx
        or args.evidence
    ):
        parser = getattr(args, "_parser", None)
        if parser is not None:
            parser.print_help()
        return 0
    qa = _import_lazy("mbb_core.qa", feature="mbb qa run")
    if qa is None:
        return 1
    gates: dict[str, Any] = {}
    combined_issues: list[dict[str, Any]] = []
    checked_slides = 0
    all_passed = True
    slides_data = _load_json(args.slides) if args.slides else None
    ledger = _load_json(args.evidence) if args.evidence else None
    scene_data = _load_json(args.scene) if args.scene else None
    if slides_data is not None:
        g1 = qa.run_epistemic_gate(slides_data, ledger)
        gates["gate1_epistemic"] = g1.to_dict()
        combined_issues.extend(issue.to_dict() for issue in g1.issues)
        checked_slides += g1.checked_slides
        all_passed = all_passed and g1.passed
    geometry_target = scene_data if scene_data is not None else (
        slides_data if isinstance(slides_data, dict) and "slides" in slides_data and any(
            isinstance(s, dict) and "nodes" in s for s in (slides_data.get("slides") or [])
        ) else None
    )
    if geometry_target is not None:
        g2 = qa.run_geometry_gate(geometry_target, pptx_path=args.pptx)
        gates["gate2_geometry"] = g2.to_dict()
        combined_issues.extend(issue.to_dict() for issue in g2.issues)
        checked_slides += g2.checked_slides
        all_passed = all_passed and g2.passed
    if args.pptx:
        g3 = qa.run_gate3(
            args.pptx,
            ir_deck=scene_data,
            renders_dir=args.renders_dir,
            contact_sheet_path=args.contact_sheet,
            include_renders=not args.no_renders,
        )
        gates["gate3_officecli"] = g3.to_dict()
        combined_issues.extend(issue.to_dict() for issue in g3.issues)
        checked_slides = max(checked_slides, g3.checked_slides)
        all_passed = all_passed and g3.passed
    gates["gate4_partner_critic"] = {
        "status": "not-run",
        "required_for_release": True,
        "note": "Gate 4 is the isolated blank-context VLM PartnerCritic stage; run externally with only 200dpi PNGs and 02-evidence.json.",
    }
    report = {
        "schema_version": "oh-my-mbb.qa-final-gate.v1",
        "passed": bool(all_passed),
        "four_gate_complete": False,
        "checked_slides": checked_slides,
        "gates": gates,
        "issues": combined_issues,
        "issue_count": len(combined_issues),
    }
    out_path = args.out
    if out_path:
        _write_json(out_path, report)
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if all_passed else 1


# ---------------------------------------------------------------------------
# sop / distill
# ---------------------------------------------------------------------------


def _cmd_sop(args: argparse.Namespace) -> int:
    action = getattr(args, "sop_command", None)
    if not action:
        parser = getattr(args, "_parser", None)
        if parser is not None:
            parser.print_help()
        return 0
    feature = f"mbb sop {action}"
    knowledge_root = getattr(args, "knowledge_root", None) or getattr(
        args, "knowledge_dir", None
    )
    if action in ("compile", "crystallize"):
        compiler_mod = _import_lazy(
            "mbb_core.crystallizer.sop_compiler", feature=feature
        )
        if compiler_mod is None:
            return 1
        slug = args.slug or getattr(args, "slug_pos", None)
        if not slug:
            print("mbb sop compile: --slug is required", file=sys.stderr)
            return 1
        version = args.version or "v1.0.0"
        contract_path = args.contract or args.input
        if args.contract_json:
            try:
                contract_data = json.loads(args.contract_json)
            except json.JSONDecodeError as exc:
                print(f"mbb sop compile: invalid --contract-json: {exc}", file=sys.stderr)
                return 1
        elif contract_path:
            contract_data = _load_json(contract_path)
            if (
                isinstance(contract_data, dict)
                and contract_data.get("artifact_kind") == "sop-contract"
                and isinstance(contract_data.get("sop"), dict)
            ):
                contract_data = contract_data["sop"]
        else:
            print(
                "mbb sop compile: --contract <contract.json> or --contract-json required",
                file=sys.stderr,
            )
            return 1
        if not isinstance(contract_data, dict):
            print("mbb sop compile: contract must be a JSON object", file=sys.stderr)
            return 1
        deltas: list[Any] = []
        if args.deltas:
            raw_deltas = _load_json(args.deltas)
            if isinstance(raw_deltas, dict) and isinstance(raw_deltas.get("deltas"), list):
                raw_deltas = raw_deltas["deltas"]
            if isinstance(raw_deltas, list):
                deltas = [
                    compiler_mod.EditDelta(**item) if isinstance(item, dict) else item
                    for item in raw_deltas
                ]
        if args.tuning_log:
            deltas.extend(
                compiler_mod.extract_deltas_from_tuning_log(args.tuning_log)
            )
        sources_map: dict[str, str | Path] | None = None
        if args.sources:
            raw_sources = _load_json(args.sources)
            if not isinstance(raw_sources, dict):
                print("mbb sop compile: --sources must be a JSON object", file=sys.stderr)
                return 1
            sources_map = raw_sources
        if args.source:
            sources_map = dict(sources_map or {})
            for item in args.source:
                if "=" in item:
                    alias, path = item.split("=", 1)
                else:
                    alias, path = "data", item
                sources_map[alias.strip() or "data"] = path.strip()
        result = compiler_mod.compile_sop(
            slug,
            version,
            contract_data,
            deltas=deltas,
            knowledge_root=knowledge_root,
            parent_version=args.parent_version,
            epistemic_status=args.epistemic_status,
            sources=sources_map,
            scope=args.scope,
        )
        payload = {
            "slug": slug,
            "version": result.version,
            "directory": str(result.directory),
            "manifest": result.manifest,
            "contract": result.contract,
            "files": sorted(p.name for p in result.directory.iterdir() if p.is_file()),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return 0
    if action == "replay":
        compiler_mod = _import_lazy(
            "mbb_core.crystallizer.sop_compiler", feature=feature
        )
        if compiler_mod is None:
            return 1
        positional = list(getattr(args, "positional", None) or [])
        slug = args.slug
        if not slug and positional:
            slug = positional.pop(0)
        if not slug:
            print("mbb sop replay: --slug is required", file=sys.stderr)
            return 1
        data_items: list[str] = list(getattr(args, "data", None) or [])
        data_items.extend(positional)
        if not data_items:
            print("mbb sop replay: --data <new-period file> is required", file=sys.stderr)
            return 1
        data_arg: Any
        if len(data_items) == 1 and "=" not in data_items[0]:
            data_arg = data_items[0]
        else:
            data_arg = {}
            for item in data_items:
                if "=" in item:
                    alias, path = item.split("=", 1)
                else:
                    alias, path = "data", item
                data_arg[alias.strip() or "data"] = path.strip()
        params: dict[str, Any] = {}
        if args.parameters:
            raw_params = args.parameters
            if Path(raw_params).expanduser().is_file():
                raw_params = Path(raw_params).expanduser().read_text(encoding="utf-8")
            try:
                parsed = json.loads(raw_params)
            except json.JSONDecodeError as exc:
                print(f"mbb sop replay: invalid --parameters JSON: {exc}", file=sys.stderr)
                return 1
            if not isinstance(parsed, dict):
                print("mbb sop replay: --parameters must be a JSON object", file=sys.stderr)
                return 1
            params = parsed
        result = compiler_mod.replay_sop(
            slug,
            data=data_arg,
            knowledge_root=knowledge_root,
            version=args.version,
            output_dir=args.output_dir or args.out_dir,
            parameters=params,
        )
        payload = result.to_dict()
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        # The replay completed and its QA report records any gate findings;
        # exit successfully so automation can inspect the structured report.
        return 0
    if action == "rollback":
        compiler_mod = _import_lazy(
            "mbb_core.crystallizer.sop_compiler", feature=feature
        )
        if compiler_mod is None:
            return 1
        slug = args.slug or getattr(args, "sop", None)
        if not slug or not args.version:
            print("mbb sop rollback: --slug and --version are required", file=sys.stderr)
            return 1
        directory = compiler_mod.rollback(
            slug, args.version, knowledge_root=knowledge_root
        )
        print(
            json.dumps(
                {
                    "slug": slug,
                    "version": args.version,
                    "directory": str(directory),
                    "active_version": compiler_mod.active_version(
                        slug, knowledge_root=knowledge_root
                    ),
                },
                ensure_ascii=False,
                indent=2,
                default=str,
            )
        )
        return 0
    if action == "list":
        compiler_mod = _import_lazy(
            "mbb_core.crystallizer.sop_compiler", feature=feature
        )
        if compiler_mod is None:
            return 1
        slug = args.slug or getattr(args, "sop", None)
        root = (
            Path(knowledge_root).expanduser()
            if knowledge_root
            else Path(compiler_mod._default_knowledge_root())  # noqa: SLF001
        )
        sops_root = root / "sops"
        if slug:
            versions = compiler_mod.list_versions(slug, knowledge_root=knowledge_root)
            payload: Any = {
                "slug": slug,
                "versions": versions,
                "active": compiler_mod.active_version(
                    slug, knowledge_root=knowledge_root
                ),
            }
        else:
            payload = []
            if sops_root.is_dir():
                for entry in sorted(sops_root.iterdir()):
                    if not entry.is_dir():
                        continue
                    payload.append(
                        {
                            "slug": entry.name,
                            "versions": compiler_mod.list_versions(
                                entry.name, knowledge_root=knowledge_root
                            ),
                            "active": compiler_mod.active_version(
                                entry.name, knowledge_root=knowledge_root
                            ),
                        }
                    )
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return 0
    if action == "taste":
        ledger_mod = _import_lazy(
            "mbb_core.crystallizer.taste_ledger", feature=feature
        )
        if ledger_mod is None:
            return 1
        ledger = ledger_mod.TasteLedger(args.ledger)
        taste_action = args.taste_action or args.action or "query"
        if taste_action == "add":
            if not args.scope or not args.rule or not args.verbatim_quote:
                print(
                    "mbb sop taste add: --scope, --rule and --verbatim-quote are required",
                    file=sys.stderr,
                )
                return 1
            entry = ledger.add(
                args.scope,
                args.rule,
                args.verbatim_quote,
                status=args.status,
                expires_at=args.expires_at,
                supersedes=args.supersedes,
            )
            print(json.dumps(entry.to_dict(), ensure_ascii=False, indent=2))
            return 0
        if taste_action == "promote":
            if not args.id:
                print("mbb sop taste promote: --id is required", file=sys.stderr)
                return 1
            entry = ledger.promote(args.id)
            print(json.dumps(entry.to_dict(), ensure_ascii=False, indent=2))
            return 0
        if taste_action == "supersede":
            if not args.id or not args.rule or not args.verbatim_quote:
                print(
                    "mbb sop taste supersede: --id, --rule and --verbatim-quote are required",
                    file=sys.stderr,
                )
                return 1
            entry = ledger.supersede(
                args.id,
                args.rule,
                args.verbatim_quote,
                status=args.status,
            )
            print(json.dumps(entry.to_dict(), ensure_ascii=False, indent=2))
            return 0
        entries = ledger.query(
            args.scope,
            include_expired=args.include_expired,
            include_superseded=args.include_superseded,
            strict=args.strict,
        )
        print(
            json.dumps(
                [entry.to_dict() for entry in entries],
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    return 0


def _cmd_distill(args: argparse.Namespace) -> int:
    input_arg = args.input or getattr(args, "input_pos", None)
    if input_arg:
        args.input = input_arg
    if not args.input:
        parser = getattr(args, "_parser", None)
        if parser is not None:
            parser.print_help()
        return 0
    if args.input:
        input_path = Path(args.input).expanduser()
        if input_path.suffix.lower() in (".pptx", ".potx", ".pdf", ".png", ".jpg", ".jpeg", ".webp"):
            distiller_mod = _import_lazy(
                "mbb_core.crystallizer.distiller", feature="mbb distill"
            )
            if distiller_mod is None:
                return 1
            result = distiller_mod.distill_reference(
                input_path,
                output_dir=args.output,
                page=args.page,
                title=args.title,
                slug=args.slug,
            )
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str))
            return 0
    fn, module = _find_callable(
        (
            "mbb_core.crystallizer.distiller",
            "mbb_core.crystallizer.reference_distiller",
            "mbb_core.crystallizer",
        ),
        ("distill_reference", "distill_exhibit", "run_distill", "distill"),
        feature="mbb distill",
    )
    if fn is None:
        return _missing_module("mbb_core.crystallizer.distiller", "mbb distill")
    result = _call_with_supported_kwargs(
        fn,
        (),
        {
            "input_path": args.input,
            "path": args.input,
            "output_dir": args.output,
            "page": args.page,
            "title": getattr(args, "title", None),
            "slug": getattr(args, "slug", None),
        },
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


# ---------------------------------------------------------------------------
# Parser construction
# ---------------------------------------------------------------------------


def _add_common_json_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON to stdout.")
    parser.add_argument("--out", default=None, help="Write JSON result to this path.")


def _build_compile_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "compile",
        help="Compile Scene-Graph IR JSON into editable PPTX, SVG and offline HTML.",
        description=(
            "Compile a validated Scene-Graph IR JSON document into editable PPTX, "
            "per-slide SVG, and a self-contained offline HTML deck."
        ),
    )
    parser.add_argument("--input", "-i", default=None, help="Scene-Graph IR JSON input path.")
    parser.add_argument("input_pos", nargs="?", default=None, help="Optional positional input path (Scene-Graph IR or 04-slides.json).")
    parser.add_argument("--base-dir", default=None, help="Base directory for 04-slides.json data_ref resolution (default: input directory).")
    parser.add_argument("--out-dir", "-o", default=None, help="Output directory (default: <input dir>/build).")
    parser.add_argument("--pptx", default=None, help="Output .pptx path override.")
    parser.add_argument("--svg-dir", default=None, help="Output directory for per-slide SVG files.")
    parser.add_argument("--html", default=None, help="Output offline HTML path override.")
    parser.add_argument("--profile", default=None, help="Style profile id to validate against tokens/profiles.py.")
    parser.add_argument("--brand-color", default=None, help="Optional #RRGGBB brand seed color.")
    parser.add_argument("--aspect-ratio", choices=["16:9", "4:3", "1:1"], default=None, help="Target canvas aspect ratio.")
    parser.add_argument("--template", default=None, help="Optional client .pptx/.potx master template path.")
    parser.add_argument("--article", action="store_true", help="Compile HTML in article reading mode.")
    parser.add_argument("--no-pptx", action="store_true", help="Skip PPTX output.")
    parser.add_argument("--no-svg", action="store_true", help="Skip per-slide SVG output.")
    parser.add_argument("--no-html", action="store_true", help="Skip HTML output.")
    parser.set_defaults(_handler=_cmd_compile, _parser=parser)


def _build_etl_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "etl",
        help="Profile sources, run deterministic ETL pipelines, and verify formulas.",
        description="Buildmbb deterministic ETL sandbox commands.",
    )
    nested = parser.add_subparsers(dest="etl_command")
    profile = nested.add_parser("profile", help="Profile one or more local XLSX/CSV/Parquet/DuckDB/PDF/DOCX sources.")
    profile.add_argument("paths", nargs="*", help="Source files to profile.")
    profile.add_argument("--out", default=None, help="Write catalog JSON to this path.")
    profile.add_argument("--json", action="store_true", help="Print JSON to stdout.")
    profile.set_defaults(_handler=_cmd_etl_profile, _parser=profile)

    run = nested.add_parser("run", help="Run a declarative fetch_spec + screening_spec pipeline.")
    run.add_argument("--spec", required=False, help="JSON spec with sources, fetch_spec, screening_spec.")
    run.add_argument("--out", default=None, help="Write pipeline result JSON to this path.")
    run.add_argument("--replay-script", default=None, help="Also emit a standalone replay script.")
    run.add_argument("--json", action="store_true", help="Print JSON to stdout.")
    run.set_defaults(_handler=_cmd_etl_run, _parser=run)

    verify = nested.add_parser("verify", help="Independently recompute formula checks.")
    verify.add_argument("--spec", required=False, help="JSON spec with a checks list.")
    verify.add_argument("--tolerance", type=float, default=1e-6, help="Numeric tolerance (default 1e-6).")
    verify.add_argument("--out", default=None, help="Write verification report JSON to this path.")
    verify.add_argument("--json", action="store_true", help="Print JSON to stdout.")
    verify.set_defaults(_handler=_cmd_etl_verify, _parser=verify)
    parser.set_defaults(_handler=None, _parser=parser)


def _build_qa_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "qa",
        help="Run Gate 1 epistemic, Gate 2 geometry/slop, Gate 3 officecli, or combined QA.",
        description=(
            "4-Gate QA engine: Gate 1 epistemic/copy lint, Gate 2 deterministic "
            "geometry + 25-rule anti-slop, Gate 3 warm officecli + text-loss + contact sheet."
        ),
    )
    nested = parser.add_subparsers(dest="qa_command")

    gate1 = nested.add_parser("gate1", help="Run Gate 1 epistemic, T8 traceability, B-05, unit-line & meta-leak checks.")
    gate1.add_argument("slides", nargs="?", default=None, help="Slides JSON (list, 04-slides.json, or engagement-state).")
    gate1.add_argument("--evidence", default=None, help="Evidence ledger JSON (02-evidence.json).")
    gate1.add_argument("--no-require-unit-line", action="store_true", help="Disable mandatory unit_line check.")
    _add_common_json_args(gate1)
    gate1.set_defaults(_handler=_cmd_qa_gate1, _parser=gate1)

    gate2 = nested.add_parser("gate2", help="Run Gate 2 geometry, Lie Factor, empty-belly & 25-rule slop checks.")
    gate2.add_argument("target", nargs="?", default=None, help="Scene-Graph IR / slide JSON (or .pptx for slop-only scan).")
    gate2.add_argument("--pptx", default=None, help="Optional local .pptx for OOXML slop checks.")
    gate2.add_argument("--tolerance", type=float, default=0.05, help="Lie Factor tolerance (default 0.05).")
    _add_common_json_args(gate2)
    gate2.set_defaults(_handler=_cmd_qa_gate2, _parser=gate2)

    gate3 = nested.add_parser("gate3", help="Run Gate 3 warm officecli validate/issues, text-loss oracle & contact sheet.")
    gate3.add_argument("pptx", nargs="?", default=None, help="Local .pptx deck path.")
    gate3.add_argument("--ir", default=None, help="Scene-Graph IR JSON for the text-loss oracle.")
    gate3.add_argument("--renders-dir", default=None, help="Directory for per-slide PNG renders.")
    gate3.add_argument("--contact-sheet", default=None, help="Output path for 4-column contact-sheet.png.")
    gate3.add_argument("--no-renders", action="store_true", help="Skip PNG render/contact sheet.")
    gate3.add_argument("--keep-resident", action="store_true", help="Keep officecli resident warm after the gate.")
    gate3.add_argument("--columns", type=int, default=4, help="Contact-sheet columns (default 4).")
    gate3.add_argument("--dpi", type=int, default=200, help="Slide PNG DPI (default 200).")
    gate3.add_argument("--renderer", choices=["pillow", "officecli", "auto"], default="pillow", help="Contact-sheet renderer (default offline Pillow).")
    _add_common_json_args(gate3)
    gate3.set_defaults(_handler=_cmd_qa_gate3, _parser=gate3)

    run = nested.add_parser("run", help="Run available gates 1-3 and write a combined QA report (Gate 4 stays external).")
    run.add_argument("--slides", default=None, help="Semantic slides JSON for Gate 1.")
    run.add_argument("--scene", default=None, help="Scene-Graph IR JSON for Gate 2 / Gate 3 oracle.")
    run.add_argument("--evidence", default=None, help="Evidence ledger JSON for Gate 1.")
    run.add_argument("--pptx", default=None, help="PPTX deck for Gate 3.")
    run.add_argument("--renders-dir", default=None, help="Directory for Gate 3 PNG renders.")
    run.add_argument("--contact-sheet", default=None, help="Output path for Gate 3 contact sheet.")
    run.add_argument("--no-renders", action="store_true", help="Skip Gate 3 rendering.")
    run.add_argument("--out", default=None, help="Write combined qa/final-gate.json report to this path.")
    run.add_argument("--json", action="store_true", help="Print JSON (always JSON for combined report).")
    run.set_defaults(_handler=_cmd_qa_run, _parser=run)
    parser.set_defaults(_handler=None, _parser=parser)


def _build_sop_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "sop",
        help="Compile, replay, list, roll back or manage taste for local SOP skill versions.",
        description=(
            "Step 6 '做一次，会一生' SOP compile/replay/rollback and scoped local taste ledger."
        ),
    )
    nested = parser.add_subparsers(dest="sop_command")

    compile_p = nested.add_parser(
        "compile",
        aliases=["crystallize"],
        help="Compile a versioned SOP bundle from a contract plus optional deltas/tuning log.",
    )
    compile_p.add_argument("--slug", required=False, help="SOP slug id (e.g. monthly-qbr).")
    compile_p.add_argument("slug_pos", nargs="?", default=None, help="Optional positional SOP slug id.")
    compile_p.add_argument("--version", default="v1.0.0", help="SOP version string (default v1.0.0).")
    compile_p.add_argument("--contract", default=None, help="SOP contract JSON path.")
    compile_p.add_argument("--input", default=None, help="Alias for --contract.")
    compile_p.add_argument("--contract-json", default=None, help="Inline SOP contract JSON.")
    compile_p.add_argument("--deltas", default=None, help="JSON list of edit deltas.")
    compile_p.add_argument("--tuning-log", default=None, help="JSONL tuning log to extract deltas from.")
    compile_p.add_argument("--sources", default=None, help="JSON mapping alias -> source path.")
    compile_p.add_argument("--source", action="append", default=[], help="Repeatable alias=path source binding.")
    compile_p.add_argument("--parent-version", default=None, help="Parent SOP version.")
    compile_p.add_argument("--epistemic-status", default="candidate", choices=["candidate", "verified", "superseded"], help="Epistemic status.")
    compile_p.add_argument("--scope", default=None, help="SOP scope (default sop:<slug>).")
    compile_p.add_argument("--knowledge-root", "--knowledge-dir", dest="knowledge_root", default=None, help="Knowledge root directory.")
    compile_p.set_defaults(_handler=_cmd_sop, _parser=compile_p)

    replay = nested.add_parser(
        "replay",
        help="Step 7 zero-touch replay on new-period data (ETL + verdict revision + deck/workbook/Gates 1-3).",
    )
    replay.add_argument("positional", nargs="*", help="Optional positional [slug] [new-period data path(s)].")
    replay.add_argument("--slug", default=None, help="SOP slug id.")
    replay.add_argument("--version", default=None, help="SOP version (default active version).")
    replay.add_argument("--data", action="append", default=[], help="New-period data path (or alias=path).")
    replay.add_argument("--parameters", default=None, help="JSON object or JSON file of template parameters.")
    replay.add_argument("--output-dir", "--out-dir", dest="output_dir", default=None, help="Output directory for replay artifacts.")
    replay.add_argument("--knowledge-root", "--knowledge-dir", dest="knowledge_root", default=None, help="Knowledge root directory.")
    replay.set_defaults(_handler=_cmd_sop, _parser=replay)

    rollback = nested.add_parser("rollback", help="Restore a prior SOP version and verify snapshot integrity.")
    rollback.add_argument("--slug", "--sop", dest="slug", default=None, help="SOP slug id.")
    rollback.add_argument("--version", "--target-version", dest="version", default=None, help="Target version (e.g. v1.0.0).")
    rollback.add_argument("--knowledge-root", "--knowledge-dir", dest="knowledge_root", default=None, help="Knowledge root directory.")
    rollback.set_defaults(_handler=_cmd_sop, _parser=rollback)

    lst = nested.add_parser("list", help="List crystallized SOP versions.")
    lst.add_argument("--slug", "--sop", dest="slug", default=None, help="Optional SOP slug filter.")
    lst.add_argument("--knowledge-root", "--knowledge-dir", dest="knowledge_root", default=None, help="Knowledge root directory.")
    lst.set_defaults(_handler=_cmd_sop, _parser=lst)

    taste = nested.add_parser("taste", help="Inspect or update the scoped local taste ledger.")
    taste.add_argument("taste_action", nargs="?", choices=["add", "list", "query", "promote", "supersede"], default=None, help="Taste ledger action.")
    taste.add_argument("--action", choices=["add", "list", "query", "promote", "supersede"], default=None, help="Taste ledger action.")
    taste.add_argument("--ledger", default=None, help="Taste ledger JSONL path.")
    taste.add_argument("--scope", default=None, help="Scope: sop:<slug> | domain:<x> | global-user-taste.")
    taste.add_argument("--rule", default=None, help="Preference rule text.")
    taste.add_argument("--verbatim-quote", "--quote", dest="verbatim_quote", default=None, help="Verbatim user quote (required for add/supersede).")
    taste.add_argument("--status", default="candidate", choices=["candidate", "verified", "superseded"], help="Epistemic status.")
    taste.add_argument("--expires-at", default=None, help="Optional ISO expiry date.")
    taste.add_argument("--supersedes", default=None, help="Entry id to supersede (add).")
    taste.add_argument("--id", default=None, help="Taste entry id (promote/supersede).")
    taste.add_argument("--include-expired", action="store_true", help="Include expired entries in query.")
    taste.add_argument("--include-superseded", action="store_true", help="Include superseded entries in query.")
    taste.add_argument("--strict", action="store_true", help="Do not include global-user-taste in scoped query.")
    taste.set_defaults(_handler=_cmd_sop, _parser=taste)
    parser.set_defaults(_handler=None, _parser=parser)


def _build_distill_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "distill",
        help="Describe the structure of a local reference exhibit.",
    )
    parser.add_argument("--input", "-i", default=None, help="Reference PDF, image or presentation path.")
    parser.add_argument("input_pos", nargs="?", default=None, help="Optional positional reference PDF/PNG/PPTX path.")
    parser.add_argument("--output", "-o", default=None, help="Output directory for the 3-layer distillation bundle.")
    parser.add_argument("--page", type=int, default=None, help="Source page/slide number to distill.")
    parser.add_argument("--title", default=None, help="Optional display title for the distillation bundle.")
    parser.add_argument("--slug", default=None, help="Optional slug for the skeleton proposal id.")
    parser.set_defaults(_handler=_cmd_distill, _parser=parser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mbb",
        description=(
            "oh-my-mbb deterministic consulting deck compiler, ETL sandbox, 4-gate QA engine, "
            "and SOP knowledge evolution CLI. 100% local-offline."
        ),
    )
    parser.add_argument("--version", action="version", version=f"mbb {_version()}")
    subparsers = parser.add_subparsers(dest="command")
    _build_compile_parser(subparsers)
    _build_etl_parser(subparsers)
    _build_qa_parser(subparsers)
    _build_sop_parser(subparsers)
    _build_distill_parser(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    handler = getattr(args, "_handler", None)
    if handler is None:
        subparser = getattr(args, "_parser", None)
        if subparser is not None:
            subparser.print_help()
        else:
            parser.print_help()
        return 0
    try:
        return int(handler(args) or 0)
    except FileNotFoundError as exc:
        print(f"mbb {args.command}: {exc}", file=sys.stderr)
        return 1
    except ModuleNotFoundError as exc:
        print(
            f"mbb {args.command}: required module {exc.name!r} is not available yet in this checkout. "
            "Check the local installation and dependencies.",
            file=sys.stderr,
        )
        return 1
    except Exception as exc:
        print(f"mbb {args.command}: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
