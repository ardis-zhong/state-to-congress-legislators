# Table 6 model comparison: RoBERTa vs ModernBERT

A = RoBERTa (512 tokens), the model behind Table 6 through Dataverse version 2.0. B = ModernBERT (whole bill): bills longer than 8,192 tokens are read in sections and the section probabilities averaged; it labels Table 6 from Dataverse version 3.0 (chosen 2026-12-21). Same training bills, split, labels and settings.

Bill-by-bill: bills only A gets right vs only B; p = exact two-sided McNemar test (the chance of a split at least this uneven if the models were equally accurate).

## 1. Federal test bills (n = 11,224; true Congress.gov labels)

| | Accuracy | Macro-F1 |
|---|---|---|
| RoBERTa (512 tokens) | 92.6% | 88.4% |
| ModernBERT (whole bill) | 93.5% | 89.2% |

Only A right: 184 bills; only B right: 283; p = 5.3e-06.

By bill length:

| Length | Bills | A accuracy | B accuracy | Only A right | Only B right | p |
|---|---|---|---|---|---|---|
| up to 512 tokens | 4,208 | 93.3% | 93.8% | 67 | 90 | 0.079 |
| 513–8,192 tokens | 6,455 | 92.2% | 93.4% | 98 | 173 | 6.1e-06 |
| over 8,192 tokens | 561 | 91.6% | 91.8% | 19 | 20 | 1 |

Topics with the largest F1 changes (B minus A; topics with at least 30 test bills):

| Topic | Test bills | A F1 | B F1 |
|---|---|---|---|
| Arts, Culture, Religion | 59 | 91.7% | 87.1% |
| Private Legislation | 121 | 95.9% | 94.6% |
| Sports and Recreation | 60 | 95.0% | 94.1% |
| Water Resources Development | 118 | 86.8% | 86.8% |
| Congress | 588 | 96.4% | 96.6% |
| Native Americans | 142 | 92.2% | 94.5% |
| Economics and Public Finance | 221 | 87.9% | 90.3% |
| Social Welfare | 158 | 87.6% | 90.4% |
| Emergency Management | 108 | 80.6% | 83.4% |
| Environmental Protection | 269 | 84.8% | 88.4% |

## 2. State bills (n = 85,069; no true labels)

Consistency = share of bills with evidence whose predicted topic is among the topics that evidence points to. Committees fit topics loosely in the states (the hand-coded labels themselves reach only the share given in section 3), so these are comparisons, not accuracy.

| | Committee consistency | Subject-term consistency |
|---|---|---|
| RoBERTa (512 tokens) | 68.2% (49,547 bills) | 75.9% (8,794 bills) |
| ModernBERT (whole bill) | 68.1% (49,547 bills) | 75.7% (8,794 bills) |

By bill length:

| Length | Bills | Models agree | A committee | B committee | A subject | B subject |
|---|---|---|---|---|---|---|
| up to 512 tokens | 29,959 | 81.3% | 68.6% | 68.3% | 78.7% | 77.3% |
| 513–8,192 tokens | 51,966 | 80.9% | 68.1% | 68.0% | 74.6% | 74.7% |
| over 8,192 tokens | 3,144 | 77.8% | 67.0% | 68.5% | 78.3% | 80.6% |

The two models give the same topic to 80.9% of state bills.

## 3. Gold sample (400 hand-coded state bills, 80 per era, weighted by era; ± = 95% margin)

Scored once for ModernBERT; nothing was tuned on these codes. Strict = the model's topic is the coded topic; lenient = it is the coded topic or the coder's second choice. The codes were made from each bill's title and first 2,500 characters, so they cannot fully show what reading the whole bill adds.

| Codes | Model | Strict | Lenient |
|---|---|---|---|
| Final codes | RoBERTa (512 tokens) | 73.9% ± 5.0 | 80.3% ± 4.5 |
| Final codes | ModernBERT (whole bill) | 74.3% ± 5.0 | 81.5% ± 4.4 |
| Codes as first entered | RoBERTa (512 tokens) | 56.4% ± 5.6 | 57.5% ± 5.6 |
| Codes as first entered | ModernBERT (whole bill) | 55.9% ± 5.6 | 56.8% ± 5.6 |

Strict, final codes: only A right 30, only B right 35 (unweighted), p = 0.62.

Strict, codes as first entered: only A right 27, only B right 24 (unweighted), p = 0.78.

By era (final codes, strict; unweighted within era):

| Era | Bills | A | B |
|---|---|---|---|
| 1969-1988 | 80 | 67.5% | 71.2% |
| 1989-1998 | 80 | 78.8% | 82.5% |
| 1999-2008 | 80 | 72.5% | 70.0% |
| 2009-2016 | 80 | 68.8% | 72.5% |
| 2017-2026 | 80 | 81.2% | 78.8% |

By bill length (final codes, strict; unweighted):

| Length | Bills | A | B | Only A right | Only B right |
|---|---|---|---|---|---|
| up to 512 tokens | 123 | 72.4% | 75.6% | 8 | 12 |
| 513–8,192 tokens | 259 | 73.7% | 73.7% | 22 | 22 |
| over 8,192 tokens | 18 | 83.3% | 88.9% | 0 | 1 |

## 4. Confidence (the model's probability for its topic)

| Model | State bills at prob ≥ 0.90 | Gold strict at ≥ 0.90 | Gold strict below 0.90 |
|---|---|---|---|
| RoBERTa (512 tokens) | 79.1% | 85.0% (307) | 34.8% (93) |
| ModernBERT (whole bill) | 72.7% | 85.0% (286) | 45.9% (114) |
