"""Recheck selected financial assertions in two frozen, locally held manuscripts."""
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import re
import sys
from xml.etree import ElementTree
from zipfile import ZipFile

if __package__:
    from .verify_bilibili_sources import verify
else:
    from verify_bilibili_sources import verify


def ordered(text, terms):
    return bool(re.search(".*?".join(terms), text))


def inspect(paragraphs, anchor, values, royalties):
    def money(number):
        return r"(?<![\d.])" + re.escape(str(number)) + r"(?![\d.])"

    def triple(numbers):
        return (r"(?:[，、和及与\s]|亿元)*").join(map(money, numbers)) + r"\s*亿元"

    checks = {
        "advertising_anchor_2025_cny_100million":
            lambda p: ordered(p, ["2025年", "广告", money(anchor) + r"\s*亿元"]),
        "low_base_high_values_cny_100million":
            lambda p: ordered(p, [r"低[、，]中[、，]高", triple(values)]),
        "alternative_royalty_scenarios":
            lambda p: ordered(p, ["许可费率", r"0\.5%", r"(?<![\d.])1%", "2%", triple(royalties)]),
    }
    result = {}
    for name, predicate in checks.items():
        matches = []
        for idx, paragraph in enumerate(paragraphs):
            if predicate(paragraph):
                matches.append([idx + 1])
            elif name == "alternative_royalty_scenarios" and idx + 1 < len(paragraphs):
                following = paragraphs[idx + 1]
                if following.startswith("对应结果") and predicate(paragraph + following):
                    matches.append([idx + 1, idx + 2])
        result[name] = {"status": "LOCATED" if matches else "NEEDS_REVIEW",
                        "paragraphs_1based": matches}
    return result


def run(delivery):
    case = delivery / "case"
    frozen = json.loads(Path(__file__).with_name("bilibili-source-reference.v1.json").read_bytes())
    if verify(case) != frozen:
        raise ValueError("frozen case evidence changed")
    spec = json.loads((case / "scenario-inputs.json").read_bytes(), parse_float=D)
    anchor = D(spec["revenue_base"]) / 100000
    s = spec["scenarios"]["base"]
    scale = sum(anchor * (1+s["g"])**t * (1-s["decay"])**(t-1)
                * (1-s["tax"]) / (1+s["r"])**t for t in range(1, s["n"]+1))
    royalties = [(scale*D(rate)).quantize(D(".000001")) for rate in (".005", ".01", ".02")]
    values = [r["value_cny_100million"] for r in frozen["scenario_recalculation"]]
    report = {"scope": "selected positive numeric assertions; other claims and contradictions unscored",
              "royalty_recalculated_cny_100million": list(map(str, royalties)), "papers": {}}
    for name in ("A/A_定稿正文.docx", "delivery/B_正文稿.docx"):
        path = delivery / name
        with ZipFile(path) as archive:
            tree = ElementTree.fromstring(archive.read("word/document.xml"))
        paragraphs = ["".join(node.text or "" for node in p.findall(".//{*}t"))
                      for p in tree.findall(".//{*}p")]
        report["papers"][name] = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                                  "checks": inspect(paragraphs, f"{anchor:.5f}", values, royalties)}
    return report


if __name__ == "__main__":
    result = run(Path(sys.argv[1]))
    with Path(sys.argv[2]).open("x", encoding="utf-8") as out:
        json.dump(result, out, indent=2, ensure_ascii=False)
