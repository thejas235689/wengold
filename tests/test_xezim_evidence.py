import json
import pytest
from wengold.debug.xezim_evidence import EvidenceError, import_coverage, parse_vcd, correlate_coverage_waveform

def test_import_does_not_invent_unhit_bins(tmp_path):
    p=tmp_path/"cov.json"; p.write_text(json.dumps({"sim_time":80,"assertion_pass_total":4,"assertion_fail_total":1,
      "assertions":[{"name":"a_req_gnt","pass":4,"fail":1}],"covergroups":[{"name":"axi_cg","bins":{"read":3,"write":0}}]}))
    r=import_coverage(p); assert r["functional_hit_count"]==3 and r["coverage_percent"] is None
    assert r["assertion_fail_total"]==1

def test_vcd_preserves_xz_and_timestamps(tmp_path):
    p=tmp_path/"x.vcd"; p.write_text("$timescale 1ns $end\n$scope module tb $end\n$var wire 1 ! req $end\n$var wire 4 # data [3:0] $end\n$upscope $end\n$enddefinitions $end\n#0\n0!\nbxxxx #\n#12\n1!\nb10z1 #\n")
    r=parse_vcd(p); assert r["change_count"]==4 and r["changes"][1]["value"]=="xxxx"
    assert r["changes"][3]["value"]=="10z1" and r["changes"][2]["time"]==12

def test_vcd_limit_and_missing_file(tmp_path):
    p=tmp_path/"x.vcd"; p.write_text("$var wire 1 ! req $end\n$enddefinitions $end\n#0\n0!\n#1\n1!\n")
    with pytest.raises(EvidenceError, match="change limit"): parse_vcd(p,max_changes=1)
    with pytest.raises(EvidenceError): import_coverage(tmp_path/"missing.json")

def test_correlation_never_claims_causality():
    c={"sim_time":10,"functional_observed_bins":[{"group":"g","bin_name":"b","hits":1}]}
    w={"changes":[{"time":10,"signal":"req","value":"1"}]}
    r=correlate_coverage_waveform(c,w); assert r["causal_claim"] is False

def test_abbreviated_vectors_pad_with_unknown_not_zero(tmp_path):
    path = tmp_path / "abbr.vcd"
    path.write_text("$timescale\n 1 ps\n$end\n$var wire 4 ! d $end\n"
                    "$enddefinitions $end\n#2\nbx !\nbz !\nb1 !\n")
    result = parse_vcd(path)
    assert result["timescale"] == "1 ps"
    assert [change["value"] for change in result["changes"]] == ["xxxx", "zzzz", "0001"]


def test_run_end_is_not_attributed_to_a_bin_hit():
    coverage = {"sim_time": 10, "functional_observed_bins": [{"hits": 4}]}
    waveform = {"changes": [{"time": 5}, {"time": 10}]}
    result = correlate_coverage_waveform(coverage, waveform)
    assert result["observations"][0]["relationship"] == "aggregate_count_only"
    assert "nearby_waveform_changes" not in result["observations"][0]
    assert result["waveform_context"]["changes"] == [{"time": 10}]
    assert not result["waveform_context"]["time_units_confirmed"]
