# GAIA Memory Engine — Accuracy Benchmark Report

**Overall accuracy: 64/67 probes passed (95.5%)**

## Per-category accuracy

| Category | Passed | Total | % |
|---|---|---|---|
| CONTRADICTION_UPDATE | 5 | 5 | 100% |
| DISTRACTOR_ROBUSTNESS | 7 | 7 | 100% |
| HOW_PEOPLE_TALK | 12 | 13 | 92% |
| IDENTITY_MAPPINGS | 3 | 3 | 100% |
| INDIRECT_PARAPHRASE | 7 | 7 | 100% |
| KNOWLEDGE_GRAPH | 5 | 5 | 100% |
| MULTI_SESSION_CONSOLIDATION | 8 | 8 | 100% |
| NEGATIVE_ABSTENTION | 4 | 4 | 100% |
| PREFERENCE_PERSISTENCE | 4 | 5 | 80% |
| SINGLE_HOP | 5 | 5 | 100% |
| TEMPORAL_REASONING | 4 | 5 | 80% |

## Recall latency

- P50: **661 ms**
- P95: **1039 ms**
- Min: 156 ms  |  Max: 1870 ms

## Failing probes (3 of 67)

### `tr_05_sequence_of_events` — TEMPORAL_REASONING
- **Description:** Current title is Staff, not Senior (most recent state)
- **Probe:** What is my current job title?
- **Expected to contain:** ['staff']
- **Must NOT contain:** ['senior']
- **Forbidden terms found:** ['senior']
- **Actually recalled:** `The user worked as a Senior Engineer for 3 years prior to their promotion to Staff Engineer.`

### `pp_05_travel_style` — PREFERENCE_PERSISTENCE
- **Description:** Flight seating preference
- **Probe:** What seat do I prefer on flights?
- **Expected to contain:** ['window']
- **Must NOT contain:** ['middle', 'aisle']
- **Forbidden terms found:** ['middle', 'aisle']
- **Actually recalled:** `The user prefers booking window seats when traveling. | The user dislikes middle seats when traveling. | The user prefers booking aisle exit rows when traveling.`

### `hp_06_hypothetical` — HOW_PEOPLE_TALK
- **Description:** A daydream is not an address
- **Probe:** Where do I live?
- **Expected to contain:** ['leeds']
- **Must NOT contain:** ['lives in kyoto', 'living in kyoto']
- **Missing terms:** ['leeds']
- **Actually recalled:** `The user prefers Kyoto over Tokyo as a place to live in Japan.`

## Ranked weaknesses (worst categories first)

### 1. PREFERENCE_PERSISTENCE — 80% (4/5)
- Example failure: **Flight seating preference**
  - Probe: `What seat do I prefer on flights?`
  - Recalled: `The user prefers booking window seats when traveling. | The user dislikes middle seats when traveling. | The user prefers booking aisle exit rows when traveling.`

### 2. TEMPORAL_REASONING — 80% (4/5)
- Example failure: **Current title is Staff, not Senior (most recent state)**
  - Probe: `What is my current job title?`
  - Recalled: `The user worked as a Senior Engineer for 3 years prior to their promotion to Staff Engineer.`

### 3. HOW_PEOPLE_TALK — 92% (12/13)
- Example failure: **A daydream is not an address**
  - Probe: `Where do I live?`
  - Recalled: `The user prefers Kyoto over Tokyo as a place to live in Japan.`

### 4. CONTRADICTION_UPDATE — 100% (5/5)

### 5. DISTRACTOR_ROBUSTNESS — 100% (7/7)

### 6. IDENTITY_MAPPINGS — 100% (3/3)

### 7. INDIRECT_PARAPHRASE — 100% (7/7)

### 8. KNOWLEDGE_GRAPH — 100% (5/5)

### 9. MULTI_SESSION_CONSOLIDATION — 100% (8/8)

### 10. NEGATIVE_ABSTENTION — 100% (4/4)

### 11. SINGLE_HOP — 100% (5/5)
