import pandas as pd
import pytest

from astock.core.exceptions import StoreError
from astock.data.namechange import is_a_share, inspect_namechange, validate_namechange


def row(ts_code="000001.SZ", name="平安银行", start_date="20200101", end_date=None,
        ann_date="20191230", change_reason="改名"):
    return dict(
        ts_code=ts_code,
        name=name,
        start_date=start_date,
        end_date=end_date,
        ann_date=ann_date,
        change_reason=change_reason,
    )


def test_preserves_pre_st_history_and_nullable_end():
    """捕获错误：校验把 ST 前历史误删，或把空 end_date 写成字符串 nan。"""
    raw = pd.DataFrame([
        dict(ts_code="000005.SZ", name="世纪星源", start_date="20080625",
             end_date="20210505", ann_date="20080624", change_reason="撤销ST"),
        dict(ts_code="000005.SZ", name="ST星源", start_date="20210506",
             end_date=None, ann_date="20210430", change_reason="ST"),
    ])
    result, warnings = validate_namechange(raw)
    assert result["name"].tolist() == ["世纪星源", "ST星源"]
    assert pd.isna(result.iloc[1]["end_date"])
    assert warnings == []


def test_conflicting_same_key_is_not_keep_last():
    """捕获错误：同一 ts_code/start_date 的冲突记录被 keep-last 静默覆盖。"""
    raw = pd.DataFrame([
        dict(ts_code="000001.SZ", name="甲", start_date="20200101",
             end_date=None, ann_date="20191230", change_reason="改名"),
        dict(ts_code="000001.SZ", name="乙", start_date="20200101",
             end_date=None, ann_date="20191230", change_reason="改名"),
    ])
    with pytest.raises(StoreError):
        validate_namechange(raw)


def test_exact_duplicates_are_deduplicated_and_sorted_with_string_dtype():
    """捕获错误：完全重复记录未去重，或结果顺序/空值类型不稳定。"""
    raw = pd.DataFrame([
        row(ts_code="600000.SH", name="浦发银行", start_date="20200102", end_date=None),
        row(ts_code="000001.SZ", name="平安银行", start_date="20200101", end_date="20200131"),
        row(ts_code="000001.SZ", name="平安银行", start_date="20200101", end_date="20200131"),
    ])
    result, warnings = validate_namechange(raw)
    assert result[["ts_code", "start_date"]].values.tolist() == [
        ["000001.SZ", "20200101"],
        ["600000.SH", "20200102"],
    ]
    assert str(result["ts_code"].dtype) == "string"
    assert pd.isna(result.iloc[1]["end_date"])
    assert warnings == []


@pytest.mark.parametrize(
    "bad_row, message",
    [
        (row(start_date="20240230"), "invalid date"),
        (row(name=None), "missing name"),
        (row(name=""), "missing name"),
        (row(start_date="20200110", end_date="20200109"), "end before start"),
        (row(ts_code="../../etc/passwd"), "invalid ts_code"),
        (row(ts_code="900001.SH"), "invalid ts_code"),
        (row(ts_code="200001.SZ"), "invalid ts_code"),
        (row(ts_code="000001.SZ/evil"), "invalid ts_code"),
    ],
)
def test_rejects_invalid_schema_values(bad_row, message):
    """捕获错误：非法日期、空名称、非法/非 A 股代码进入正式表。"""
    with pytest.raises(StoreError, match=message):
        validate_namechange(pd.DataFrame([bad_row]))


def test_rejects_closed_interval_overlap_for_same_stock():
    """捕获错误：同一股票闭区间重叠导致历史名称不可判定。"""
    raw = pd.DataFrame([
        row(start_date="20200101", end_date="20200110", name="甲"),
        row(start_date="20200110", end_date=None, name="乙"),
    ])
    with pytest.raises(StoreError, match="overlap"):
        validate_namechange(raw)


def test_rejects_open_ended_middle_row_for_same_stock():
    """捕获错误：中间历史行 end_date 为空，导致后续区间语义矛盾。"""
    raw = pd.DataFrame([
        row(start_date="20200101", end_date=None, name="甲"),
        row(start_date="20200201", end_date=None, name="乙"),
    ])
    with pytest.raises(StoreError, match="open-ended middle"):
        validate_namechange(raw)


def test_warns_for_ann_date_quality_issues_and_history_gap():
    """捕获错误：公告日缺失/晚于生效日、历史区间间隙没有被聚合为 WARN。"""
    raw = pd.DataFrame([
        row(start_date="20200101", end_date="20200110", ann_date=None, name="甲"),
        row(start_date="20200112", end_date="20200120", ann_date="20200113", name="乙"),
    ])
    result, warnings = validate_namechange(raw)
    assert len(result) == 2
    assert warnings == [
        "ann_date_missing: 1 rows [000001.SZ]",
        "ann_date_after_start: 1 rows [000001.SZ]",
        "history_gap: 1 intervals [000001.SZ:20200110->20200112]",
    ]


def test_rejects_missing_required_columns():
    """捕获错误：缺少 6 列 schema 时仍然发布数据。"""
    raw = pd.DataFrame([row()]).drop(columns=["change_reason"])
    with pytest.raises(StoreError, match="missing columns"):
        validate_namechange(raw)


def test_inspect_preserves_real_300132_conflicts_but_strict_validate_rejects():
    """捕获错误：真实冲突样例被采集端丢行/改日期，或严格消费者误放行。"""
    raw = pd.DataFrame([
        row(ts_code="300132.SZ", name="青松股份", start_date="20101026", end_date="20260810", ann_date="20101026", change_reason="其他"),
        row(ts_code="300132.SZ", name="诺斯贝尔", start_date="20260718", end_date=None, ann_date="20260718", change_reason="其他"),
        row(ts_code="300132.SZ", name="诺斯贝尔", start_date="20260811", end_date=None, ann_date="20260718", change_reason="其他"),
    ])

    normalized, warnings, conflicts = inspect_namechange(raw)

    assert len(normalized) == 3
    assert normalized["name"].tolist() == ["青松股份", "诺斯贝尔", "诺斯贝尔"]
    assert normalized["start_date"].tolist() == ["20101026", "20260718", "20260811"]
    assert normalized["end_date"].tolist()[0] == "20260810"
    assert pd.isna(normalized["end_date"].tolist()[1])
    assert pd.isna(normalized["end_date"].tolist()[2])
    assert warnings == []
    assert {conflict["type"] for conflict in conflicts} >= {"overlap", "open_ended_middle"}
    assert all(conflict["ts_code"] == "300132.SZ" for conflict in conflicts)
    assert all("records" in conflict and len(conflict["records"]) >= 2 for conflict in conflicts)
    with pytest.raises(StoreError, match="namechange semantic conflicts"):
        validate_namechange(raw)


def test_inspect_preserves_same_key_different_records_as_conflict():
    """捕获错误：同键不同内容被 keep-last 或 strict validator 复用 inspect 后误放行。"""
    raw = pd.DataFrame([
        row(name="甲", start_date="20200101", end_date=None),
        row(name="乙", start_date="20200101", end_date=None),
    ])

    normalized, _, conflicts = inspect_namechange(raw)

    assert len(normalized) == 2
    assert normalized["name"].tolist() == ["甲", "乙"]
    assert [conflict["type"] for conflict in conflicts].count("conflicting_same_key") == 1
    assert conflicts[0]["records"] == normalized.to_dict("records")
    with pytest.raises(StoreError, match="namechange semantic conflicts"):
        validate_namechange(raw)


def test_inspect_detects_non_adjacent_containment_and_overlap():
    """捕获错误：只比较紧邻前一行，漏掉长区间包含短区间后的非相邻重叠。"""
    raw = pd.DataFrame([
        row(name="A", start_date="20200101", end_date="20201231"),
        row(name="B", start_date="20200301", end_date="20200331"),
        row(name="C", start_date="20200601", end_date="20200630"),
    ])

    _, _, conflicts = inspect_namechange(raw)

    overlaps = [conflict for conflict in conflicts if conflict["type"] == "overlap"]
    conflict_pairs = {tuple(record["name"] for record in conflict["records"]) for conflict in overlaps}
    assert ("A", "B") in conflict_pairs
    assert ("A", "C") in conflict_pairs


def test_inspect_records_end_before_start_as_semantic_conflict():
    """捕获错误：采集端因 end_date 早于 start_date 停止全量拉取。"""
    raw = pd.DataFrame([row(start_date="20200110", end_date="20200109")])

    normalized, _, conflicts = inspect_namechange(raw)

    assert len(normalized) == 1
    assert conflicts[0]["type"] == "end_before_start"
    assert conflicts[0]["start_date"] == "20200110"
    assert conflicts[0]["end_date"] == "20200109"
    with pytest.raises(StoreError, match="end before start"):
        validate_namechange(raw)


def test_inspect_rejects_bad_schema_and_invalid_date_before_semantic_conflicts():
    """捕获错误：采集端 inspect 把 schema/日期硬错误降级为语义冲突。"""
    with pytest.raises(StoreError, match="missing columns"):
        inspect_namechange(pd.DataFrame([row()]).drop(columns=["ann_date"]))
    with pytest.raises(StoreError, match="invalid date"):
        inspect_namechange(pd.DataFrame([row(start_date="20201301")]))


@pytest.mark.parametrize(
    "ts_code",
    ["600000.SH", "688001.SH", "000001.SZ", "300001.SZ", "430001.BJ", "830001.BJ", "920001.BJ"],
)
def test_is_a_share_accepts_supported_a_share_segments(ts_code):
    """捕获错误：合法沪深北 A 股号段被错误排除。"""
    assert is_a_share(ts_code)


@pytest.mark.parametrize(
    "ts_code",
    ["900001.SH", "200001.SZ", "700001.SH", "100001.SZ", "ABC001.SZ", "000001", "000001.HK", "000001.SZ/evil"],
)
def test_is_a_share_rejects_non_a_share_or_unsafe_codes(ts_code):
    """捕获错误：B 股、非 6 位数字、错误后缀或路径字符被接纳。"""
    assert not is_a_share(ts_code)


def test_apply_corrections_resolves_real_conflicts_and_preserves_raw_evidence():
    """捕获错误：人工核验证据修正直接覆盖 raw，或 clean 结果仍保留重叠区间。"""
    from astock.data.namechange_corrections import apply_namechange_corrections

    raw = pd.DataFrame([
        row(ts_code="300132.SZ", name="青松股份", start_date="20101026", end_date="20260810", ann_date="20101026", change_reason="其他"),
        row(ts_code="300132.SZ", name="诺斯贝尔", start_date="20260718", end_date=None, ann_date="20260718", change_reason="其他"),
        row(ts_code="300132.SZ", name="诺斯贝尔", start_date="20260811", end_date=None, ann_date="20260718", change_reason="其他"),
        row(ts_code="600388.SH", name="龙净环保", start_date="20230717", end_date="20260816", ann_date="20230714", change_reason="撤销ST"),
        row(ts_code="600388.SH", name="紫金龙净", start_date="20260422", end_date=None, ann_date="20260422", change_reason="其他"),
        row(ts_code="600388.SH", name="紫金龙净", start_date="20260817", end_date=None, ann_date="20260422", change_reason="其他"),
        row(ts_code="600768.SH", name="宁波富邦", start_date="20061226", end_date="20260817", ann_date="20061221", change_reason="其他"),
        row(ts_code="600768.SH", name="富邦新材", start_date="20260725", end_date=None, ann_date="20260725", change_reason="其他"),
        row(ts_code="600768.SH", name="富邦新材", start_date="20260818", end_date=None, ann_date="20260725", change_reason="其他"),
        row(ts_code="689009.SH", name="九号公司-UWD", start_date="20201029", end_date="20210418", ann_date=None, change_reason="其他"),
        row(ts_code="689009.SH", name="九号公司-WD", start_date="20210419", end_date=None, ann_date="20210416", change_reason="其他"),
    ])
    corrections = {
        "schema_version": 1,
        "corrections": [
            {
                "action": "drop",
                "match": {"ts_code": "300132.SZ", "name": "诺斯贝尔", "start_date": "20260718", "end_date": None, "ann_date": "20260718", "change_reason": "其他"},
                "evidence_urls": ["https://static.cninfo.com.cn/finalpage/2026-08-10/1225466903.PDF"],
                "reason": "公告确认证券简称自 2026-08-11 起变更。",
            },
            {
                "action": "drop",
                "match": {"ts_code": "600388.SH", "name": "紫金龙净", "start_date": "20260422", "end_date": None, "ann_date": "20260422", "change_reason": "其他"},
                "evidence_urls": ["https://stockmc.xueqiu.com/202608/600388_20260812_WFT3.pdf"],
                "reason": "公告确认证券简称自 2026-08-17 起变更。",
            },
            {
                "action": "drop",
                "match": {"ts_code": "600768.SH", "name": "富邦新材", "start_date": "20260725", "end_date": None, "ann_date": "20260725", "change_reason": "其他"},
                "evidence_urls": ["https://stockmc.xueqiu.com/202608/600768_20260813_5A6V.pdf"],
                "reason": "公告确认证券简称自 2026-08-18 起变更。",
            },
            {
                "action": "update",
                "match": {"ts_code": "300132.SZ", "name": "诺斯贝尔", "start_date": "20260811", "end_date": None, "ann_date": "20260718", "change_reason": "其他"},
                "values": {"ann_date": "20260810"},
                "evidence_urls": ["https://static.cninfo.com.cn/finalpage/2026-08-10/1225466903.PDF"],
                "reason": "证券简称变更实施公告日期为 2026-08-10。",
            },
            {
                "action": "update",
                "match": {"ts_code": "600388.SH", "name": "紫金龙净", "start_date": "20260817", "end_date": None, "ann_date": "20260422", "change_reason": "其他"},
                "values": {"ann_date": "20260812"},
                "evidence_urls": ["https://stockmc.xueqiu.com/202608/600388_20260812_WFT3.pdf"],
                "reason": "证券简称变更实施公告日期为 2026-08-12。",
            },
            {
                "action": "update",
                "match": {"ts_code": "600768.SH", "name": "富邦新材", "start_date": "20260818", "end_date": None, "ann_date": "20260725", "change_reason": "其他"},
                "values": {"ann_date": "20260813"},
                "evidence_urls": ["https://stockmc.xueqiu.com/202608/600768_20260813_5A6V.pdf"],
                "reason": "证券简称变更实施公告日期为 2026-08-13。",
            },
            {
                "action": "update",
                "match": {"ts_code": "689009.SH", "name": "九号公司-UWD", "start_date": "20201029", "end_date": "20210418", "ann_date": None, "change_reason": "其他"},
                "values": {"ann_date": "20201028"},
                "evidence_urls": ["https://static.cninfo.com.cn/finalpage/2020-10-28/1208634455.PDF"],
                "reason": "上市公告书发布日期为 2020-10-28。",
            },
        ],
    }

    clean = apply_namechange_corrections(raw, corrections)

    assert len(raw) == 11
    assert len(clean) == 8
    assert clean[clean["ts_code"].eq("300132.SZ")]["start_date"].tolist() == ["20101026", "20260811"]
    assert clean[clean["ts_code"].eq("600388.SH")]["start_date"].tolist() == ["20230717", "20260817"]
    assert clean[clean["ts_code"].eq("600768.SH")]["start_date"].tolist() == ["20061226", "20260818"]
    assert clean.loc[clean["ts_code"].eq("300132.SZ") & clean["start_date"].eq("20260811"), "ann_date"].item() == "20260810"
    assert clean.loc[clean["ts_code"].eq("600388.SH") & clean["start_date"].eq("20260817"), "ann_date"].item() == "20260812"
    assert clean.loc[clean["ts_code"].eq("600768.SH") & clean["start_date"].eq("20260818"), "ann_date"].item() == "20260813"
    assert clean.loc[clean["ts_code"].eq("689009.SH") & clean["start_date"].eq("20201029"), "ann_date"].item() == "20201028"
    normalized, warnings = validate_namechange(clean)
    assert len(normalized) == 8
    assert warnings == []


def test_apply_corrections_rejects_unmatched_or_unaudited_corrections():
    """捕获错误：修正记录没有证据 URL，或 match 未命中时静默生成 clean 表。"""
    from astock.data.namechange_corrections import apply_namechange_corrections

    raw = pd.DataFrame([row()])
    no_evidence = {"schema_version": 1, "corrections": [{"action": "drop", "match": row(), "reason": "test"}]}
    with pytest.raises(StoreError, match="evidence_urls"):
        apply_namechange_corrections(raw, no_evidence)

    unmatched = {
        "schema_version": 1,
        "corrections": [{
            "action": "drop",
            "match": row(ts_code="000002.SZ"),
            "evidence_urls": ["https://example.com/evidence.pdf"],
            "reason": "test",
        }],
    }
    with pytest.raises(StoreError, match="matched 0 rows"):
        apply_namechange_corrections(raw, unmatched)
