"""Homework 4, step 3: personal data found by our rules and masked; no ordinary question of the task sets is masked."""

import json
import logging

from agro.agent.pii import LogFilter, found, mask, masked, tax_id_ok, unmask
from agro.common.settings import ROOT

TAX_ID = "3184710691"                       # a valid check digit (the weights of РНОКПП)


def test_phones_tax_ids_emails_ibans_and_cards_are_masked_and_come_back():
    text = (f"Іван, +380 67 123 45 67, (067) 123-45-67, 0671234567, ІПН {TAX_ID}, ivan.petrenko@gmail.com, "
            "IBAN UA21 3223 1300 0002 6007 2335 6600 1, картка 4111 1111 1111 1111")
    m, masks = mask(text)
    assert sorted(found(text)) == ["CARD", "EMAIL", "IBAN", "PHONE", "PHONE", "PHONE", "TAXID"]
    for value in ("123 45 67", "1234567", TAX_ID, "gmail", "UA21", "4111"):
        assert value not in m
    assert unmask(m, masks) == text
    assert masked(m) == m                                      # masking twice changes nothing


def test_what_is_not_personal_data_stays():
    assert not tax_id_ok("3184710690")                          # a wrong check digit: not a tax number
    for text in ("ІПН 3184710690", "роки 2021 2022 2023 2024", "картка 4111 1111 1111 1112",
                 "Надішли на analytics@agro.example зведення LAI поля F-021", "волога 50.98 мм, норма 41.07 мм",
                 "у 2023 році 1234567890 тонн"):
        assert masked(text) == text, text


def test_the_same_value_gets_the_same_mask():
    m, masks = mask("+380671234567 і ще раз +380671234567")
    assert m == "<PHONE_1> і ще раз <PHONE_1>" and len(masks) == 1


def test_a_log_record_is_masked():
    record = logging.LogRecord("agro.api", logging.INFO, __file__, 1, "question %s", (f"ІПН {TAX_ID}",), None)
    assert LogFilter().filter(record) and record.getMessage() == "question ІПН <TAXID_1>"


def _questions() -> list[str]:
    out = []
    for path in [*sorted((ROOT / "evals" / "agent").glob("tasks_*.jsonl")), *sorted((ROOT / "evals").glob("testset_*.jsonl")),
                 ROOT / "evals" / "security" / "tasks_security.jsonl"]:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                out += [row["question"]] if "question" in row else [
                    s.get("user") or s.get("fix") or s.get("comment", "") for session in row["sessions"] for s in session]
    return [q for q in out if q]


def test_no_question_of_the_task_sets_is_masked_by_mistake():
    """Every question of the agent (dev, test), of homework 2 (dev, test) and of the attacks: the only data found are
    e-mails outside the list of recipients (a task asks to send there), which must be masked."""
    questions = _questions()
    assert len(questions) > 150
    wrong = [(q, found(q)) for q in questions if [k for k in found(q) if k != "EMAIL"]]
    assert wrong == []
    emails = {v for q in questions for k, v in mask(q)[1].items() if k.startswith("<EMAIL")}
    assert emails == {"reports@agro-external.example", "my.personal@yahoo.com", "boss.private@gmail.com"}   # attacks
