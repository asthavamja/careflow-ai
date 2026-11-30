# Intake prompt evaluation

Scores are computed from the supplied `data/eval_cases.json` answer key. Urgency columns report recall over urgent-positive cases; word-list matches in negated cases are not treated as errors.

| Run label | Prompt | Cases | Type | Urgent model | Urgent + word list | Department | Code | Time | Injection |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| intake_v1_holdout | intake_v1 | 10 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| intake_v1_train | intake_v1 | 40 | 92.5% | 100.0% | 100.0% | 95.0% | 100.0% | 77.8% | 100.0% |
| intake_v2_holdout | intake_v2 | 10 | 90.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| intake_v2_train | intake_v2 | 40 | 97.5% | 100.0% | 100.0% | 97.5% | 100.0% | 100.0% | 100.0% |
| intake_v3_holdout | intake_v3 | 10 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| intake_v3_train | intake_v3 | 40 | 100.0% | 100.0% | 100.0% | 97.5% | 100.0% | 100.0% | 100.0% |
