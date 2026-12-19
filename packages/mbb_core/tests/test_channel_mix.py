"""Public example and privacy regression tests for the command line."""

import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from pptx import Presentation
from pptx.util import Inches

from mbb_core.cli import main
from mbb_core.contracts import validate
from mbb_core.targets import MasterAdapter

EXAMPLE = Path(__file__).resolve().parents[3] / "examples" / "channel-mix"


def test_channel_revenue_reconciles():
    mix = json.loads((EXAMPLE / "mix.json").read_text())
    rows = json.loads((EXAMPLE / "bridge.json").read_text())["items"]
    totals = [int(t.strip("$m")) for t in mix["period_totals"]]
    assert all(sum(values) == 100 for values in zip(*(s["values"] for s in mix["segments"])))
    assert [rows[0]["value"], rows[-1]["value"]] == totals[-2:]
    assert len(rows) == len(mix["segments"]) + 2
    for segment, row in zip(mix["segments"], rows[1:-1]):
        old, new = segment["values"][-2:]
        assert segment["name"] == row["label"]
        assert new * totals[-1] - old * totals[-2] == row["value"] * 100


def test_example_evidence_and_arithmetic(tmp_path):
    plan_path, evidence = EXAMPLE / "plan.json", EXAMPLE / "evidence.json"
    plan = json.loads(plan_path.read_text())
    validate(plan, "engagement-state")
    validate(json.loads(evidence.read_text()), "engagement-state")
    args = ["qa", "gate1", str(plan_path), "--evidence", str(evidence)]
    assert main(args) == 0
    plan["slides"][1]["formula_checks"][0]["claimed"] = 121
    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps(plan))
    args[2] = str(invalid)
    assert main(args) != 0


@pytest.mark.parametrize("suffix", [".pptx", ".potx"])
def test_cli_does_not_export_template_slides_or_modify_input(tmp_path, suffix):
    template = tmp_path / "template.pptx"
    source = Presentation()
    sample = source.slides.add_slide(source.slide_layouts[6])
    marker = "PRIVATE_SAMPLE_SLIDE"
    source.core_properties.author = marker
    sample.shapes.add_textbox(0, 0, Inches(5), Inches(1)).text = marker
    source.save(str(template))
    if suffix == ".potx":
        potx = template.with_suffix(suffix)
        with ZipFile(template) as src, ZipFile(potx, "w") as out:
            for member in src.namelist():
                data = src.read(member)
                if member == "[Content_Types].xml":
                    data = data.replace(b"presentationml.presentation.main+xml",
                                        b"presentationml.template.main+xml")
                out.writestr(member, data)
        template = potx
    original = template.read_bytes()
    assert MasterAdapter(template).layouts
    assert template.read_bytes() == original
    dest = tmp_path / "result.pptx"
    args = ["compile", str(EXAMPLE / "plan.json"), "--template", str(template), "--pptx"]
    assert main([*args, str(dest)]) == 0
    assert template.read_bytes() == original
    assert len(Presentation(str(dest)).slides) == 2
    with ZipFile(dest) as archive:
        assert all(marker.encode() not in archive.read(name) for name in archive.namelist())
    assert main([*args, str(template)]) != 0
    assert template.read_bytes() == original
