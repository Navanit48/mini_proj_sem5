from datetime import date

from app.services.eligibility_engine import (
    _age_from_date_of_birth,
    evaluate_eligibility,
)

SUKANYA = {
    "operator": "and",
    "conditions": [
        {"field": "gender", "op": "eq", "value": "female", "label": "Account is for a girl child"},
        {"field": "age", "op": "lte", "value": 10, "label": "Girl child is 10 years old or younger"},
    ],
}
FASAL_BIMA = {
    "operator": "and",
    "conditions": [{"field": "occupation", "op": "eq", "value": "farmer", "label": "Applicant is a farmer"}],
}
INTERNSHIP = {
    "operator": "and",
    "conditions": [
        {"field": "occupation", "op": "eq", "value": "student", "label": "Applicant is a student"},
        {"field": "age", "op": "gte", "value": 18, "label": "Applicant is 18 or older"},
    ],
}


def _rule(scheme_id, definition):
    return {"scheme_id": scheme_id, "rule_definition": definition, "schemes": {"name": scheme_id, "is_active": True}}


def _result(results, scheme_id):
    return next(item for item in results if item["scheme_id"] == scheme_id)


def test_age_is_derived_from_date_of_birth():
    assert _age_from_date_of_birth("2016-12-01", today=date(2026, 11, 29)) == 9
    assert _age_from_date_of_birth("2016-11-29", today=date(2026, 11, 29)) == 10
    assert _age_from_date_of_birth("not a date") is None
    assert _age_from_date_of_birth("2030-01-01", today=date(2026, 11, 29)) is None


def test_sukanya_rule_uses_derived_age():
    young_girl = {"gender": "female", "date_of_birth": "2020-01-01"}
    adult = {"gender": "female", "date_of_birth": "1990-01-01"}
    rules = [_rule("sukanya", SUKANYA)]
    assert _result(evaluate_eligibility(young_girl, rules), "sukanya")["match_percentage"] == 100.0
    failed = _result(evaluate_eligibility(adult, rules), "sukanya")
    assert failed["match_percentage"] == 50.0
    assert any("10 years old or younger" in reason for reason in failed["failed_rules"])


def test_missing_date_of_birth_fails_age_rule_with_reason():
    result = _result(evaluate_eligibility({"gender": "female"}, [_rule("sukanya", SUKANYA)]), "sukanya")
    assert any("Missing in profile" in reason for reason in result["failed_rules"])


def test_fasal_bima_needs_farmer():
    rules = [_rule("fasal", FASAL_BIMA)]
    assert _result(evaluate_eligibility({"occupation": "farmer"}, rules), "fasal")["match_percentage"] == 100.0
    assert _result(evaluate_eligibility({"occupation": "salaried"}, rules), "fasal")["match_percentage"] == 0.0


def test_internship_needs_adult_student():
    rules = [_rule("intern", INTERNSHIP)]
    ok = {"occupation": "student", "date_of_birth": "2004-03-10"}
    minor = {"occupation": "student", "date_of_birth": "2015-03-10"}
    assert _result(evaluate_eligibility(ok, rules), "intern")["match_percentage"] == 100.0
    assert _result(evaluate_eligibility(minor, rules), "intern")["match_percentage"] == 50.0


def test_rules_without_label_keep_the_original_wording():
    rule = _rule("plain", {"operator": "and", "conditions": [{"field": "annual_income", "op": "lte", "value": 100}]})
    result = _result(evaluate_eligibility({"annual_income": 500}, [rule]), "plain")
    assert result["failed_rules"] == ["annual_income lte 100"]
