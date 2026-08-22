from ai_analyzer import analyze_notice


def test_analysis_falls_back_without_key():
    result = analyze_notice("Ref No: ABC/2026/44 This is a leave application.", "leave.pdf", api_key="")
    assert result["reference_number"] == "ABC/2026/44"
    assert result["analysis_mode"] == "heuristic-fallback"
    assert 0 <= result["confidence"] <= 1
