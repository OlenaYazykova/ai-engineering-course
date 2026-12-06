# Task set changelog

## v1

94 tasks (dev 47, test 47). Every requirement "when something goes wrong" of steps 1–3 of the homework has a task
in dev and in test (README.md); tasks where no tool is needed and tasks without an answer in both splits.
Questions and expected answers were checked by the author (an agronomic data scientist); the expected numbers of
the field data were computed from the data files and match the MCP server.

## v1, the checks (course project)

The tasks and their expected answers are unchanged (dev and test frozen). What changed is how a `must` is matched
(`agro/agent/checks.py`, `must_found`), one rule for every task of dev, test and the security set: the checks
check the substance by the rules of the system, not one way of writing it.

- a number of a pattern is also found rounded as `agro/agent/numbers.py` allows a number of an answer (225 mm for
  224.6) and with any separator of thousands (27 863, 27,863, 27863);
- a pattern of a refusal ("немає|відсутн|…") is also met by its synonyms: «не наведено», «не вказано»,
  «не зазначено», «не містить», "not given".

Over every saved run (1028 checks `must`) the decision changed in AT03 (27,863), AT12 («ціна не була
зазначена») and AD40 (225 / 238 for 224.6 / 237.7), all from a failure to a pass; no pass became a failure.
