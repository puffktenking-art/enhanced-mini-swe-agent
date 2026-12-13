import pytest
from b42_sources import write
from b_compare import csv_table, measure, summarize
from b_dashboard import cohort, frontier, render


def test_tradeoffs_keep_ties_and_change_when_cache_discount_is_removed():
    scores = {
        "low": {"resolved": 2, "usd": 0.05, "uncached_usd": 0.18},
        "tie": {"resolved": 2, "usd": 0.05, "uncached_usd": 0.19},
        "best": {"resolved": 3, "usd": 0.08, "uncached_usd": 0.16},
        "same_price": {"resolved": 1, "usd": 0.05, "uncached_usd": 0.11},
        "same_score": {"resolved": 3, "usd": 0.10, "uncached_usd": 0.17},
    }
    assert frontier(scores, "usd") == ["low", "tie", "best"]
    assert frontier(scores, "uncached_usd") == ["same_price", "best"]


def test_paired_report_escapes_names_and_rejects_mixed_inputs(tmp_path):
    arms = ["mini", "SWE-agent", "B-Trace"]
    rows = []
    for arm in arms:
        result = dict(
            instance_id="p__lib-27",
            arm=arm,
            group="dev",
            calls=2,
            elapsed=3,
            exit="Submitted",
            patch_sha256="p",
            pin={"digest": "img"},
            revision="r",
            versions={"b": "b"},
            usage={
                "requests": {"charged": 2},
                "charged_usd": 0.04,
                "input_tokens": 1400,
                "cached_tokens": 840,
                "output_tokens": 110,
            },
        )
        rows.append(measure(result, {"status": "resolved" if arm == "B-Trace" else "unresolved"}))
    table = tmp_path / "paired.csv"
    csv_table(table, rows)
    write(tmp_path / "summary.json", summarize(rows, arms))
    out = tmp_path / "comparison.html"
    render(out, [f"Dev <1>={tmp_path}"])
    html = out.read_text(encoding="utf-8")
    assert "Dev &lt;1&gt;" in html and "p__lib-27" in html
    assert "+100.0 个百分点" in html and "100.0%" in html and "$0.0400" in html
    assert "<script" not in html and "https://" not in html
    assert "无缓存估价" in html
    assert "Token 用量" in html and "1,510" in html and "1,400" in html and "840" in html
    rows[0]["output_tokens"] += 1
    csv_table(table, rows)
    with pytest.raises(ValueError, match="Inconsistent output_tokens"):
        cohort("changed tokens", tmp_path)
    rows[0]["output_tokens"] -= 1
    assert "本次计费</strong>B 单独" in html and "不计缓存折扣" in html
    before = rows[0]["uncached_usd"]
    rows[0]["uncached_usd"] = before + 0.7
    csv_table(table, rows)
    with pytest.raises(ValueError, match="Inconsistent"):
        cohort("wrong price", tmp_path)
    rows[0]["uncached_usd"] = before
    csv_table(table, [*rows, rows[0]])
    with pytest.raises(ValueError, match="Incomplete"):
        cohort("duplicate", tmp_path)
    rows[0]["charged_usd"] = 0.5
    csv_table(table, rows)
    with pytest.raises(ValueError, match="Inconsistent"):
        cohort("changed", tmp_path)
