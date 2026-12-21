from cleanup_symbols import contains_identifier, replacements


def test_requires_matching_history_for_every_event():
    history = {"1": ("AAA000000", "ABC")}
    for symbol in ("AAA000000", "_AAA000000"):
        doc = {"symbol": symbol, "events": [{"accession": "1"}]}
        assert replacements(doc, history) == {"ABC"}
        assert not replacements(doc, {"1": ("AAA000000", symbol)})
        assert not replacements(doc, {"1": ("BBB000000", "ABC")})
        doc["events"].append({"accession": "unknown"})
        assert not replacements(doc, history)
    assert not replacements({"events": []}, history)


def test_archives_check_nested_rows_and_prose():
    known = {"AAA000000"}
    assert contains_identifier({"rows": [{"symbol": "_AAA000000"}]}, known)
    assert contains_identifier({"headline": "Changes to AAA000000."}, known)
    assert not contains_identifier({"symbol": "AAA", "other": "_SECAAA000000FFFFFFFFFFFFFFF"}, known)
